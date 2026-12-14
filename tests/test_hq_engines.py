"""高品質の追加の engine（MOSS-SoundEffect v2.0・Irodori-TTS v4.1）の配線。

目的: 選んだときだけ新しい engine が使われ、既定の道（Stable Audio・Qwen3-TTS）が
変わらないこと。取得する重みの版が固定され、違う版が来たら使わないこと。
engine ごとの長さの範囲（MOSS は 30 秒まで）を受付で断ること。

根拠: 2026-12-07 に利用者が「高品質な音を作りたい」と依頼し、MOSS と Irodori を
選んで使える部品として足した（docs/19-hq-audio-models.md）。GPU で生成する試験は
ここでは行わない（testharness.toml の決まり）。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from sonicforge import setup as setup_mod
from sonicforge.config import ensure_directories, load_settings
from sonicforge.db import SetupComponent, make_session_factory
from sonicforge.schemas import TaskRequest
from sonicforge.workers import IRODORI_ENGINE, MOSS_SFX_ENGINE, WorkerError, route

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_runtime(settings, runtime_id: str) -> None:
    python = settings.runtime_dir / runtime_id / "bin/python"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text("#!/bin/sh\n" * 8, encoding="utf-8")


def test_hq_profile_pins_revisions_and_checks_imports(env, monkeypatch):
    monkeypatch.setattr(setup_mod, "detect_backend", lambda: "rocm")
    specs = {spec.component: spec for spec in setup_mod.runtime_specs(load_settings(), "hq-audio")}
    assert set(specs) == {"sfx-moss", "tts-irodori", "speech-check"}
    assert specs["sfx-moss"].runtime_id == "sfx-moss-rocm"
    assert "moss_soundeffect_v2" in specs["sfx-moss"].smoke_imports
    assert "irodori_tts.inference_runtime" in specs["tts-irodori"].smoke_imports
    for spec in specs.values():
        assert spec.requirements.is_file()
        for repo in spec.prefetch_models:
            assert len(setup_mod.MODEL_REVISIONS[repo]) == 40
            assert setup_mod.MODEL_LICENSES[repo] in {"apache-2.0", "mit"}
        # 上流のコードも版を固定する（git の commit か == の版）
        for source in spec.extra_install:
            assert "@" in source or "==" in source


def test_hq_components_need_rocm(env, monkeypatch):
    monkeypatch.setattr(setup_mod, "detect_backend", lambda: "cpu")
    specs = [spec for spec in setup_mod.runtime_specs(load_settings(), "hq-audio") if spec.component != "speech-check"]
    blockers = setup_mod._blockers(specs)
    assert any("sfx-moss" in item for item in blockers)
    assert any("tts-irodori" in item for item in blockers)


def test_status_lists_the_new_components(env):
    settings = load_settings()
    ensure_directories(settings)
    factory = make_session_factory(settings)
    with factory() as session:
        ids = [item["id"] for item in setup_mod.status(session)["components"]]
    assert "sfx-moss" in ids and "tts-irodori" in ids


def test_prefetch_refuses_an_unpinned_snapshot(env, monkeypatch, tmp_path):
    settings = load_settings()
    spec = setup_mod.runtime_specs(settings, "sfx-moss")[0]
    wrong = [{"repo": setup_mod.MOSS_SFX, "snapshot": "/x", "revision": "0" * 40}]

    async def fake_run(argv, *, env, cwd=None, capture=False):
        pins = json.loads(argv[-1])
        assert pins[setup_mod.MOSS_SFX] == setup_mod.MODEL_REVISIONS[setup_mod.MOSS_SFX]
        return json.dumps(wrong)

    monkeypatch.setattr(setup_mod, "_run_process", fake_run)
    monkeypatch.delenv("SONICFORGE_SETUP_SKIP_MODEL_PREFETCH", raising=False)
    with pytest.raises(setup_mod.SetupError, match="expected"):
        asyncio.run(setup_mod._prefetch_models(settings, tmp_path / "python", spec, {}))

    right = [{"repo": setup_mod.MOSS_SFX, "snapshot": "/x",
              "revision": setup_mod.MODEL_REVISIONS[setup_mod.MOSS_SFX]}]

    async def fake_ok(argv, *, env, cwd=None, capture=False):
        return json.dumps(right)

    monkeypatch.setattr(setup_mod, "_run_process", fake_ok)
    value = asyncio.run(setup_mod._prefetch_models(settings, tmp_path / "python", spec, {}))
    assert value[0]["license"] == "apache-2.0"
    assert value[0]["source"].endswith(setup_mod.MOSS_SFX)


def test_sfx_keeps_its_default_and_tts_requires_irodori(env, monkeypatch):
    monkeypatch.setenv("SONICFORGE_ENABLE_FAKE", "0")
    settings = load_settings()
    for runtime_id in ("game-audio-cpu", "speech-rocm"):
        _fake_runtime(settings, runtime_id)
    assert route(settings, "audio.sfx.generate", "auto")[0] == "audio.stable-audio-3"
    assert route(settings, "speech.asr.transcribe", "en")[0] == "asr.whisper"
    with pytest.raises(WorkerError, match="setup: sfx-moss"):
        route(settings, "audio.sfx.generate", "auto", MOSS_SFX_ENGINE)
    with pytest.raises(WorkerError, match="setup: tts-irodori"):
        route(settings, "speech.tts.synthesize", "ja")

    _fake_runtime(settings, "sfx-moss-rocm")
    _fake_runtime(settings, "tts-irodori-rocm")
    engine, _python, script = route(settings, "audio.ambience.generate", "auto", MOSS_SFX_ENGINE)
    assert engine == MOSS_SFX_ENGINE and script.name == "worker.py" and script.parent.name == "moss_sfx"
    engine, _python, script = route(settings, "speech.tts.synthesize", "ja")
    assert engine == IRODORI_ENGINE and script.parent.name == "irodori_tts"
    # 選ばなければ既定のまま
    assert route(settings, "audio.sfx.generate", "auto")[0] == "audio.stable-audio-3"


def test_moss_duration_is_limited_to_its_training_range():
    base = {"task": "audio.sfx.generate", "input": {"prompt": "door slam"}}
    TaskRequest(**{**base, "input": {"prompt": "x", "duration_sec": 30}, "routing": {"engine": MOSS_SFX_ENGINE}})
    with pytest.raises(ValidationError, match="duration_out_of_range"):
        TaskRequest(**{**base, "input": {"prompt": "x", "duration_sec": 31}, "routing": {"engine": MOSS_SFX_ENGINE}})
    # Stable Audio（既定）は従来どおり 120 秒まで
    TaskRequest(**{**base, "input": {"prompt": "x", "duration_sec": 60}})
    # MOSS は 2 秒未満も作れる（Stable Audio の下限 2 秒はその模型の事情）
    TaskRequest(**{**base, "input": {"prompt": "x", "duration_sec": 0.5}, "routing": {"engine": MOSS_SFX_ENGINE}})


def test_resource_estimates_for_new_engines(env):
    from sonicforge.events import EventBus
    from sonicforge.jobs import IRODORI_PEAK_BYTES, MOSS_SFX_PEAK_BYTES, JobManager

    settings = load_settings()
    ensure_directories(settings)
    manager = JobManager(settings, make_session_factory(settings), EventBus())
    moss = manager._resource_estimate(
        {"task": "audio.sfx.generate", "routing": {"engine": MOSS_SFX_ENGINE}}, "j"
    )
    assert moss["vram"]["execution_peak_bytes"] == MOSS_SFX_PEAK_BYTES
    assert moss["compute_mode"] == "shared-safe"
    tts = manager._resource_estimate(
        {"task": "speech.tts.synthesize", "routing": {"engine": IRODORI_ENGINE}}, "j"
    )
    assert tts["vram"]["execution_peak_bytes"] == IRODORI_PEAK_BYTES
    assert tts["residency_key"] == "sonicforge:irodori-tts"


def test_model_catalog_offers_the_new_engines(env):
    from sonicforge.models_catalog import model_document

    settings = load_settings()
    ensure_directories(settings)
    factory = make_session_factory(settings)
    with factory() as session:
        session.add(SetupComponent(id="sfx-moss", state="available", detail={}))
        session.commit()
        doc = model_document(session, settings=settings)
    tasks = {item["task"]: item for item in doc["tasks"]}
    sfx_engines = {item["id"]: item for item in tasks["audio.sfx.generate"]["engines"]}
    assert sfx_engines[MOSS_SFX_ENGINE]["installed"] is True
    assert sfx_engines["audio.stable-audio-3"]["installed"] is False
    assert tasks["audio.sfx.generate"]["engine"] == "audio.stable-audio-3"
    tts = tasks["speech.tts.synthesize"]
    assert tts["engine"] == IRODORI_ENGINE and tts["installed"] is False
    assert {x["id"]: x["languages"] for x in tts["engines"]} == {IRODORI_ENGINE: ["ja"], "tts.supertonic": ["en"]}


def test_irodori_uses_the_saved_voice_sample_and_japanese_captions_only():
    worker = _load("irodori_worker", "worker_packs/irodori_tts/worker.py")
    voice = {"recipe": {
        "reference_audio": "/v/base.wav",
        "references": {"neutral": {"audio": "/v/n.wav"}, "anger": {"audio": "/v/a.wav"}},
    }}
    assert worker.reference_for(voice, "anger") == "/v/a.wav"
    assert worker.reference_for(voice, "joy") == "/v/n.wav"
    assert worker.reference_for({"recipe": {"reference_audio": "/v/base.wav"}}, None) == "/v/base.wav"
    assert worker.reference_for(None, None) is None
    # 英語の注文文（Qwen3 の preset）は渡さない。日本語の自然文は渡す。
    assert worker.caption_for({"style": {"preset": "calm", "instruction": "Speak calmly."}}, False) is None
    assert worker.caption_for({"emotion": "落ち着いた低い声で"}, False) == "落ち着いた低い声で"
    assert worker.caption_for({"emotion": "anger"}, True) is None


def test_moss_trims_only_the_silent_tail():
    np = pytest.importorskip("numpy")  # 核の venv には numpy が無い（worker の runtime にはある）
    worker = _load("moss_worker", "worker_packs/moss_sfx/worker.py")
    rate = 48000
    audio = np.concatenate([np.full(rate, 0.5, dtype="float32"), np.zeros(rate, dtype="float32")])
    trimmed, seconds = worker.trim_trailing_silence(audio, rate)
    assert 0.9 < seconds < 1.0
    assert len(trimmed) >= rate


def test_moss_lowers_only_overs():
    np = pytest.importorskip("numpy")
    worker = _load("moss_worker_peak", "worker_packs/moss_sfx/worker.py")
    quiet = np.full(10, 0.5, dtype="float32")
    same, gain = worker.limit_peak(quiet)
    assert gain == 0.0 and float(same.max()) == 0.5
    loud = np.array([1.3, -0.2], dtype="float32")
    lowered, gain = worker.limit_peak(loud)
    assert gain < 0 and abs(float(np.abs(lowered).max()) - worker.PEAK_CEILING) < 1e-6


def test_stable_audio_lowers_only_overs():
    """既定の効果音でも満値に張り付いて歪んでいた（2026-12-07 の測定）。"""
    np = pytest.importorskip("numpy")
    worker = _load("stable_worker_peak", "worker_packs/stable_audio3/worker.py")
    loud = np.array([[1.2, -1.1], [0.1, 0.0]], dtype="float32")
    lowered, gain = worker._limit_peak(loud)
    assert gain < 0 and abs(float(np.abs(lowered).max()) - worker.PEAK_CEILING) < 1e-6
    quiet = np.array([[0.5, -0.5]], dtype="float32")
    assert worker._limit_peak(quiet)[1] == 0.0


def test_stable_audio_keeps_overs_only_inside_the_context():
    """上流の最後の clamp(-1, 1) だけを外し、抜けたら元へ戻す。"""
    torch = pytest.importorskip("torch")
    worker = _load("stable_worker_clamp", "worker_packs/stable_audio3/worker.py")
    wave = torch.tensor([[[1.5, -2.0]]], dtype=torch.float32)
    with worker._KeepOvers():
        assert float(wave.clamp(-1, 1).abs().max()) == 2.0
        assert float(wave.clamp(0, 1).max()) == 1.0  # 他の clamp は効く
    assert float(wave.clamp(-1, 1).abs().max()) == 1.0
