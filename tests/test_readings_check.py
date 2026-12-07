"""読みの変換辞書と、読み上げの後の検査。

目的: 表記→読みが長い語から先に 1 回だけ当たること・共通の辞書がいつもかかり
プロジェクトの辞書が後から勝つこと・ChaosHead の tts_readings.json をそのまま取り込めること。
検査で混入・暴走・読み落としと判じたものだけを seed を変えて作り直し、回数の上限を守り、
いちばん良かったものを返すこと。読み違いの語を辞書の候補として返すこと。

根拠: 2026-12-07 利用者「読みの辞書とチェック機能を SonicForge に導入すること」。ChaosHead の
台詞で、Qwen3-TTS の見本の文の混入（デモ 37 行中 7 行）・同じ語の繰り返しの暴走・漢字の読み違い
（「灰の傭兵団」→「ハイノラック兵団」）が多かった（docs/20-readings-and-speech-check.md）。
ASR とかなの変換は speech-check の runtime の中で動くので、ここでは worker の比べ方だけを、
fugashi があるときに確かめる。
"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest

from sonicforge import readings, speech_check
from sonicforge.config import ensure_directories, load_settings
from sonicforge.schemas import TaskRequest
from sonicforge.workers import WorkerResult

ROOT = Path(__file__).resolve().parents[1]

CHAOSHEAD_STYLE = {
    "author": "claude-rewrite",
    "symbols": {"……": "短い間"},
    "readings": [
        {"term": "灰の傭兵団", "reading": "はいのようへいだん"},
        {"term": "灰梟", "reading": "はいふくろう", "note": "移動要塞"},
        {"term": "CH-00", "reading": "シーエイチ・ゼロゼロ"},
    ],
}


def test_longest_term_first_and_only_once():
    mapping = {
        "傭兵": ("ようへい", "common"),
        "灰の傭兵団": ("はいのようへいだん", "p"),
        "灰": ("はい", "common"),
    }
    text, hits = readings.apply_mapping("灰の傭兵団の傭兵が灰を見た", mapping)
    assert text == "はいのようへいだんのようへいがはいを見た"
    assert {hit["term"] for hit in hits} == {"灰の傭兵団", "傭兵", "灰"}


def test_common_always_applies_and_project_wins(env):
    settings = load_settings()
    ensure_directories(settings)
    readings.upsert_entries(settings.data_dir, "common", [{"term": "灰梟", "reading": "はいきょう"}])
    readings.create(settings.data_dir, "chaoshead", "ChaosHead")
    readings.upsert_entries(settings.data_dir, "chaoshead", [{"term": "灰梟", "reading": "はいふくろう"}])
    assert readings.resolve_ids(None) == ["common"]
    assert readings.resolve_ids(["chaoshead"]) == ["common", "chaoshead"]
    assert readings.resolve_ids(["none"]) == []
    assert readings.apply(settings.data_dir, "灰梟へ", ["common"])[0] == "はいきょうへ"
    assert readings.apply(settings.data_dir, "灰梟へ", ["common", "chaoshead"])[0] == "はいふくろうへ"
    # 無い辞書は飛ばす（消した辞書を名指しした古い要求でも読み上げは止めない）
    assert readings.apply(settings.data_dir, "灰梟へ", ["common", "gone"])[0] == "はいきょうへ"


def test_imports_the_chaoshead_file_and_plain_maps(env):
    settings = load_settings()
    ensure_directories(settings)
    readings.create(settings.data_dir, "chaoshead")
    result = readings.import_entries(settings.data_dir, "chaoshead", CHAOSHEAD_STYLE)
    assert result == {"id": "chaoshead", "imported": 3, "count": 3}
    terms = {e["term"]: e for e in readings.get(settings.data_dir, "chaoshead")["entries"]}
    assert terms["灰梟"]["note"] == "移動要塞"
    assert "……" not in terms  # symbols は読みの置き換えではない
    readings.import_entries(settings.data_dir, "chaoshead", {"アステリア": "アステリア"})
    assert readings.get(settings.data_dir, "chaoshead")["entries"][0]["term"]
    replaced = readings.import_entries(settings.data_dir, "chaoshead", {"X": "えっくす"}, replace=True)
    assert replaced["count"] == 1
    with pytest.raises(readings.ReadingsError):
        readings.delete(settings.data_dir, "common")
    with pytest.raises(readings.ReadingsError):
        readings.create(settings.data_dir, "Bad Id")


def test_request_validation_rejects_bad_options():
    base = {"task": "speech.tts.synthesize", "input": {"text": "こんにちは"}}
    TaskRequest(**{**base, "input": {"text": "x", "reading_dictionaries": ["chaoshead"], "speech_check": {"max_retries": 3}}})
    TaskRequest(**{**base, "input": {"text": "x", "speech_check": "off"}})
    with pytest.raises(ValueError):
        TaskRequest(**{**base, "input": {"text": "x", "reading_dictionaries": "chaoshead"}})
    with pytest.raises(ValueError):
        TaskRequest(**{**base, "input": {"text": "x", "speech_check": {"max_retries": 9}}})


def _result(path: Path, seed: int) -> WorkerResult:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF")
    return WorkerResult("tts.qwen3", None, None, None, None, path, {"seed": seed})


def _manager(settings):
    from sonicforge.events import EventBus
    from sonicforge.db import make_session_factory
    from sonicforge.jobs import JobManager

    return JobManager(settings, make_session_factory(settings), EventBus())


def test_contaminated_speech_is_regenerated_and_the_best_kept(env, monkeypatch, tmp_path):
    settings = load_settings()
    ensure_directories(settings)
    manager = _manager(settings)
    verdicts = iter([
        {"verdict": "contaminated", "similarity": 0.5, "length_ratio": 1.8, "asr_text": "ゆっくり休んでください。行くぞ"},
        {"verdict": "misread", "similarity": 0.85, "length_ratio": 1.0, "asr_text": "いくぞ",
         "mismatches": [{"term": "灰梟", "expected": "はいふくろう", "heard": "はいきょ"}]},
    ])
    checked: list[str] = []

    async def fake_check(_settings, audio, expected, references=None, trim_to=None):
        checked.append(audio.name)
        return dict(next(verdicts))

    executed: list[int] = []

    async def fake_execute(_settings, request, work_dir, _progress):
        # Qwen3 の声の複製は声に固定した seed を使うので、内部の項目でも替える
        # （替えないと同じバイト列が返る。2026-12-07 デモ班の実測）。
        assert request["input"]["_internal_retry_seed"] == request["seed"]
        executed.append(request["seed"])
        return _result(work_dir / "output.wav", request["seed"])

    async def progress(*_args):
        return None

    monkeypatch.setattr(speech_check, "runtime_python", lambda _s: Path("/bin/sh"))
    monkeypatch.setattr(speech_check, "check", fake_check)
    monkeypatch.setattr("sonicforge.jobs.execute", fake_execute)
    request = {"task": "speech.tts.synthesize", "seed": 1, "input": {"text": "灰梟へ行くぞ"}}
    first = _result(tmp_path / "w" / "output.wav", 1)
    chosen = asyncio.run(manager._check_speech(request, first, tmp_path / "w", progress, None))
    assert len(executed) == 1  # 混入は作り直し、読み違いは作り直さない（辞書で直す）
    report = chosen.payload["speech_check"]
    assert report["verdict"] == "misread"
    assert [a["verdict"] for a in report["attempts"]] == ["contaminated", "misread"]
    assert report["dictionary_candidates"] == [{"term": "灰梟", "reading": "はいふくろう", "heard": "はいきょ"}]


def test_retries_stop_at_the_limit(env, monkeypatch, tmp_path):
    settings = load_settings()
    ensure_directories(settings)
    manager = _manager(settings)

    async def always_bad(_settings, audio, expected, references=None, trim_to=None):
        return {"verdict": "truncated", "similarity": 0.4, "length_ratio": 0.3}

    count = {"n": 0}

    async def fake_execute(_settings, request, work_dir, _progress):
        count["n"] += 1
        return _result(work_dir / "output.wav", request["seed"])

    async def progress(*_args):
        return None

    monkeypatch.setattr(speech_check, "runtime_python", lambda _s: Path("/bin/sh"))
    monkeypatch.setattr(speech_check, "check", always_bad)
    monkeypatch.setattr("sonicforge.jobs.execute", fake_execute)
    request = {"task": "speech.tts.synthesize", "input": {"text": "行くぞ", "speech_check": {"max_retries": 1}}}
    chosen = asyncio.run(manager._check_speech(request, _result(tmp_path / "o.wav", 1), tmp_path, progress, None))
    assert count["n"] == 1
    assert len(chosen.payload["speech_check"]["attempts"]) == 2


def test_check_is_skipped_for_english_or_off(env, monkeypatch, tmp_path):
    settings = load_settings()
    ensure_directories(settings)
    manager = _manager(settings)

    async def must_not_run(*_args):
        raise AssertionError("checked")

    async def progress(*_args):
        return None

    monkeypatch.setattr(speech_check, "runtime_python", lambda _s: Path("/bin/sh"))
    monkeypatch.setattr(speech_check, "check", must_not_run)
    for inp in ({"text": "Hello there"}, {"text": "行くぞ", "speech_check": "off"}):
        result = asyncio.run(manager._check_speech(
            {"task": "speech.tts.synthesize", "input": inp}, _result(tmp_path / "o.wav", 1), tmp_path, progress, None
        ))
        assert "speech_check" not in result.payload


def test_readings_are_applied_and_the_original_kept(env):
    settings = load_settings()
    ensure_directories(settings)
    readings.upsert_entries(settings.data_dir, "common", [{"term": "灰梟", "reading": "はいふくろう"}])
    manager = _manager(settings)
    request, hits = manager._apply_readings({"task": "speech.tts.synthesize", "input": {"text": "灰梟へ"}})
    assert request["input"]["text"] == "はいふくろうへ"
    assert request["input"]["_internal_original_text"] == "灰梟へ"
    assert hits[0]["dictionary"] == "common"


def test_worker_compares_by_reading():
    pytest.importorskip("fugashi")
    pytest.importorskip("unidic_lite")
    spec = importlib.util.spec_from_file_location("check_worker", ROOT / "worker_packs/speech_check/worker.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    same = worker.compare("灰の傭兵団です。", "肺の傭兵団です")  # 表記が違っても読みが同じなら一致
    assert same["verdict"] == "ok" and same["similarity"] == 1.0
    wrong = worker.compare("灰の傭兵団です。", "ハイノラック兵団です")
    assert wrong["verdict"] == "misread" and wrong["mismatches"][0]["term"] == "傭兵"
    mixed = worker.compare("行くぞ。", "今日はここまでにしましょう。ゆっくり休んでください。行くぞ")
    assert mixed["verdict"] == "contaminated"
    assert worker.normalize_text("46人") == "四十六人"


def test_localization_batch_validates_dictionaries():
    TaskRequest(task="speech.localization.batch", input={"batch_id": "loc:x", "reading_dictionaries": ["chaoshead"]})
    with pytest.raises(ValueError):
        TaskRequest(task="speech.localization.batch", input={"batch_id": "loc:x", "reading_dictionaries": "chaoshead"})


def test_dropped_words_are_not_dictionary_candidates():
    pytest.importorskip("fugashi")
    pytest.importorskip("unidic_lite")
    spec = importlib.util.spec_from_file_location("check_worker", ROOT / "worker_packs/speech_check/worker.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    # 終わりの「ゆっくり休んでください」が抜けた（2026-12-07 の実測）。読み落としで、辞書の候補ではない。
    dropped = worker.compare("これで先へ進めます。ゆっくり休んでください。", "これで先へ進めます")
    assert dropped["mismatches"] == []


def test_later_retries_vary_punctuation_only():
    from sonicforge.jobs import _vary_punctuation

    assert _vary_punctuation("待って……行くぞ") == "待って、行くぞ"
    assert _vary_punctuation("はい、行くぞ") == "はい。行くぞ"
    assert _vary_punctuation("行くぞ") == "行くぞ。"


def test_leaked_reference_and_runaway_are_contamination():
    pytest.importorskip("fugashi")
    pytest.importorskip("unidic_lite")
    spec = importlib.util.spec_from_file_location("check_worker", ROOT / "worker_packs/speech_check/worker.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    reference = "今日はここまでにしましょう。ゆっくり休んでください。"
    expected = worker.kana_of("こちら残存周波数七、灰の傭兵団。")
    # 長い台詞では長さの比に出ない混入（2026-12-07 の実測: 比 1.13）
    leaked = worker.kana_of("ゆっくり休んでください。こちら残存周波数七、灰の傭兵団")
    assert worker.leaked_head(expected, leaked, [reference]) == "ゆっくりやすんでください"
    assert worker.leaked_head(expected, expected, [reference]) is None
    # 24 字の台詞が 423 秒になった暴走は、書き起こさずに見分ける
    assert worker.runaway_limit_sec(worker.kana_of("読め。灰梟へ向かう。")) < 423


def test_reference_texts_come_from_the_voice():
    request = {"input": {"_internal_voice": {"recipe": {
        "anchor_text": "見本", "references": {"joy": {"text": "やった"}, "neutral": {"text": "見本"}}}}}}
    assert speech_check.reference_texts(request) == ["見本", "やった"]


def test_qwen_generation_is_capped_by_text_length():
    """止まらない読み上げを上流の既定（8192 token・約 680 秒）まで喋らせない。

    根拠: 2026-12-07 の実測で 24 字の台詞が 423 秒・23 字が 655 秒になり、1 行 800〜1100 秒かかった。
    """
    spec = importlib.util.spec_from_file_location("qwen_worker", ROOT / "worker_packs/qwen_tts/worker.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    assert worker.max_new_tokens_for("読め。") == 15 * 12
    assert worker.max_new_tokens_for("あ" * 60) == 60 * 12
    source = (ROOT / "worker_packs/qwen_tts/worker.py").read_text(encoding="utf-8")
    assert source.count("max_new_tokens_for(text)") >= 3  # 声の複製・既定の声・束ねた生成


def test_leaked_head_is_trimmed_instead_of_regenerated(env, monkeypatch, tmp_path):
    """焼き付いた声は seed を替えても見本の文が混ざる（2026-12-07: 作り直し 2 回で 28 行中 4 行が残った）。
    検査が頭を切った音を返したら、それに差し替えて作り直さない。"""
    settings = load_settings()
    ensure_directories(settings)
    manager = _manager(settings)

    async def trims(_settings, audio, expected, references=None, trim_to=None):
        assert references == ["見本の文"]
        trim_to.write_bytes(b"RIFF")
        return {"verdict": "ok", "similarity": 0.98, "length_ratio": 1.0, "asr_text": "行くぞ",
                "trimmed_path": str(trim_to), "trimmed_head_sec": 1.65, "leaked_head": "みほんのぶん"}

    async def must_not_regenerate(*_args):
        raise AssertionError("regenerated")

    async def progress(*_args):
        return None

    monkeypatch.setattr(speech_check, "runtime_python", lambda _s: Path("/bin/sh"))
    monkeypatch.setattr(speech_check, "check", trims)
    monkeypatch.setattr("sonicforge.jobs.execute", must_not_regenerate)
    request = {"task": "speech.tts.synthesize", "input": {
        "text": "行くぞ", "_internal_voice": {"recipe": {"anchor_text": "見本の文"}}}}
    chosen = asyncio.run(manager._check_speech(request, _result(tmp_path / "output.wav", 1), tmp_path, progress, None))
    assert chosen.output_path.name == "output.trimmed.wav"
    assert chosen.payload["speech_check"]["trimmed_head_sec"] == 1.65
