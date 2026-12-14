"""Irodori の使い方 2 つ（説明文で読む・見本の声で読む）と、声づくりの配線。

目的:
- voice/create が engine=tts.irodori を受け、design（日本語の説明文から見本を作って保存）と
  clone（見本の音。書き起こしは要らない）の声を Irodori の声として保存すること。
  従来の Qwen3-TTS の声づくり（既定）が変わらないこと。
- Irodori に使えない組み合わせ（内蔵話者・日本語以外・知らない engine）を入口で断ること。
- worker が説明文（caption）・見本の音の優先順・下書き（声づくりの途中）の判定を決めどおりに
  行うこと。型（routing.model）の選択と未取得のときの案内。
- 既定の型・版・ライセンスの固定と、取得の対象（部品 tts-irodori）。

根拠: 2026-12-08 の依頼「説明文、または見本の声で Irodori を使えるように。従来と同じ経路で」。
型は同じ 9 行・同じ条件で測って選んだ（docs/19 の 2.2）。GPU の生成はここでは行わない
（実機の確認は docs/19 に手順と結果を書いた）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sonicforge import setup as setup_mod

ROOT = Path(__file__).resolve().parents[1]


def _worker():
    spec = importlib.util.spec_from_file_location("irodori_worker_v", ROOT / "worker_packs/irodori_tts/worker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _app():
    import importlib

    import sonicforge.app as module

    return importlib.reload(module)


def test_default_model_is_the_measured_better_one_and_pinned():
    worker = _worker()
    assert worker.DEFAULT_MODEL == "voicedesign-v3"
    default = worker.MODELS[worker.DEFAULT_MODEL]
    # 部品が取る重み（setup）と worker が読む重みが同じ版であること。ずれると「取ったのに読めない」。
    assert default["repo"] == setup_mod.IRODORI_TTS
    assert default["revision"] == setup_mod.MODEL_REVISIONS[setup_mod.IRODORI_TTS]
    small = worker.MODELS["v4.1-small"]
    assert small["repo"] == setup_mod.IRODORI_SMALL
    assert small["revision"] == setup_mod.MODEL_REVISIONS[setup_mod.IRODORI_SMALL]
    assert setup_mod.MODEL_LICENSES[setup_mod.IRODORI_TTS] == "mit"
    assert setup_mod.MODEL_LICENSES[setup_mod.IRODORI_SMALL] == "mit"


def test_pick_model_accepts_key_or_repo_and_rejects_unknown():
    worker = _worker()
    assert worker.pick_model(None) == "voicedesign-v3"
    assert worker.pick_model("v4.1-small") == "v4.1-small"
    assert worker.pick_model("Aratako/Irodori-TTS-v4.1-Small") == "v4.1-small"
    with pytest.raises(ValueError, match="unknown Irodori model"):
        worker.pick_model("someone/else")


def test_caption_joins_voice_description_and_delivery_but_only_in_japanese():
    worker = _worker()
    voice = {"recipe": {"design_instruction": "落ち着いた低い女性の声"}}
    # 説明文だけ（見本なし）
    assert worker.caption_for({}, False, voice) == "落ち着いた低い女性の声"
    # 説明文＋言い方（実測で最良の「説明文＋見本」でも説明文を外さない）
    assert worker.caption_for({"emotion": "悲しげに"}, True, voice) == "落ち着いた低い女性の声。悲しげに。"
    # Qwen3 で作った声の英語の説明は渡さない（効かず、見本と食い違うと崩れる）
    english = {"recipe": {"design_instruction": "A calm low female voice"}}
    assert worker.caption_for({}, True, english) is None


def test_design_draft_is_only_a_voice_without_sample_audio():
    worker = _worker()
    draft = {"recipe": {"method": "design", "design_instruction": "若い男性の声"}}
    assert worker.is_design_draft(draft)
    saved = {"recipe": {"method": "design", "design_instruction": "若い男性の声", "reference_audio": "voices/a.wav"}}
    assert not worker.is_design_draft(saved)
    assert not worker.is_design_draft({"recipe": {"method": "clone", "reference_audio": "x"}})
    assert not worker.is_design_draft(None)


def test_missing_weights_say_how_to_fix(tmp_path, monkeypatch):
    """取得前・版違いで読めないとき、設定の「更新」へ導く（0.8.0 の入れ方から上げた人が迷わない）。"""
    pytest.importorskip("huggingface_hub")
    worker = _worker()
    monkeypatch.setenv("HF_HOME", str(tmp_path / "empty"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "empty" / "hub"))
    with pytest.raises(ValueError, match="model_not_downloaded"):
        worker._snapshot("Aratako/Irodori-TTS-600M-v3-VoiceDesign", "e863a3a93e652e09afeff3e84823a206a0a60314")


def test_component_downloads_default_model_and_codec_only(env, monkeypatch):
    monkeypatch.setattr(setup_mod, "detect_backend", lambda: "rocm")
    from sonicforge.config import load_settings

    specs = {s.component: s for s in setup_mod.runtime_specs(load_settings(), "tts-irodori")}
    assert specs["tts-irodori"].prefetch_models == (
        setup_mod.IRODORI_TTS, setup_mod.IRODORI_CODEC, setup_mod.IRODORI_TOKENIZER,
    )
    # VoiceDesign が使う tokenizer は版固定で、ファイルだけを取る（重みは取らない）。
    assert setup_mod.MODEL_REVISIONS[setup_mod.IRODORI_TOKENIZER] == _worker().TOKENIZER_REVISION
    assert setup_mod.MODEL_ALLOW_PATTERNS[setup_mod.IRODORI_TOKENIZER] == _worker().TOKENIZER_FILES
    assert "model.safetensors" not in setup_mod.MODEL_ALLOW_PATTERNS[setup_mod.IRODORI_TOKENIZER]
    assert setup_mod.MODEL_LICENSES[setup_mod.IRODORI_TOKENIZER] == "apache-2.0"


def _create(client, **body):
    return client.post("/addon/v1/agent/voice/create", json=body)


def test_voice_create_design_with_irodori_saves_an_irodori_voice(env):
    module = _app()
    with TestClient(module.app) as c:
        made = _create(c, name="レオン", method="design", languages=["ja"], engine="tts.irodori",
                       description="43歳の男性。低くかすれ気味のバリトン。", emotions=["neutral", "anger"])
        assert made.status_code == 200, made.text
        body = made.json()
        assert body["engine"] == "tts.irodori" and body["anchored"] is True
        assert sorted(body["emotion_choices"]) == ["anger", "neutral"]
        # 一覧にも engine が出る
        listed = c.post("/addon/v1/agent/voice/list", json={}).json()["voices"]
        assert [v["engine"] for v in listed if v["voice_id"] == body["voice_id"]] == ["tts.irodori"]


def test_voice_create_defaults_to_irodori(env):
    """engine を指定しなくても Irodori を使用する。"""
    module = _app()
    with TestClient(module.app) as c:
        body = _create(c, name="従来", method="design", languages=["ja"], description="落ち着いた女性").json()
        assert body["engine"] == "tts.irodori"


def test_irodori_voice_rejects_unsupported_combinations(env):
    module = _app()
    with TestClient(module.app) as c:
        preset = _create(c, name="x", method="preset", speaker="Ono_Anna", languages=["ja"], engine="tts.irodori")
        assert preset.status_code == 410 and preset.json()["detail"]["code"] == "retired_tts_engine"
        english = _create(c, name="x", method="design", languages=["en"], engine="tts.irodori", description="a voice")
        assert english.status_code == 422 and english.json()["detail"]["code"] == "unsupported_language"
        both = _create(c, name="x", method="design", languages=["ja", "en"], engine="tts.irodori", description="声")
        assert both.status_code == 422
        unknown = _create(c, name="x", method="design", languages=["ja"], engine="tts.nope", description="声")
        assert unknown.status_code == 422 and unknown.json()["detail"]["code"] == "invalid_voice_engine"


def test_irodori_clone_needs_audio_and_rights_but_not_a_transcript(env):
    module = _app()
    with TestClient(module.app) as c:
        no_rights = _create(c, name="x", method="clone", languages=["ja"], engine="tts.irodori")
        assert no_rights.json()["detail"]["code"] == "voice_rights_confirmation_required"
        # 書き起こし無しでも「書き起こしが要る」とは断られない（次の関門＝見本の音の無さで断られる）
        no_audio = _create(c, name="x", method="clone", languages=["ja"], engine="tts.irodori", rights_confirmed=True)
        assert no_audio.json()["detail"]["code"] == "reference_audio_required"
        retired = _create(c, name="x", method="clone", languages=["ja"],
                          engine="tts.qwen3", rights_confirmed=True)
        assert retired.status_code == 410
        assert retired.json()["detail"]["code"] == "retired_tts_engine"


def test_irodori_model_of_a_voice_follows_it_into_generation(env):
    """Irodori で作った声は、作った型で読む（型が変わると声が変わる）。呼び出しの指定が優先。"""
    from sonicforge.config import ensure_directories, load_settings
    from sonicforge.db import Voice, make_session_factory
    from sonicforge.events import EventBus
    from sonicforge.jobs import JobManager

    settings = load_settings()
    ensure_directories(settings)
    factory = make_session_factory(settings)
    with factory() as session:
        session.add(Voice(id="voice:00000000-0000-0000-0000-000000000001", name="v", source_type="clone",
                          languages=["ja"], engine_id="tts.irodori",
                          recipe={"irodori_model": "v4.1-small"}, rights_confirmed=True))
        session.commit()
    manager = JobManager(settings, factory, EventBus())
    voice_id = "voice:00000000-0000-0000-0000-000000000001"
    request = {"task": "speech.tts.synthesize", "input": {"text": "あ", "voice_id": voice_id}, "routing": {}}
    assert manager._apply_tts_preferences(request)["routing"] == {"engine": "tts.irodori", "model": "v4.1-small"}
    request["routing"] = {"model": "voicedesign-v3"}
    assert manager._apply_tts_preferences(request)["routing"]["model"] == "voicedesign-v3"


def test_generate_accepts_uploaded_reference_for_irodori(env):
    """見本の音を渡す入口（upload_id）は speech.tts.synthesize の入力に通る。"""
    from sonicforge.schemas import TaskRequest

    TaskRequest(task="speech.tts.synthesize", input={"text": "こんにちは", "upload_id": "upload:" + "a" * 32},
                routing={"engine": "tts.irodori"}, content_language="ja")
