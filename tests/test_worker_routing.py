import os
import pytest

from sonicforge.config import load_settings
from sonicforge.workers import WorkerError, _worker_environment, route


def test_external_worker_command_rejects_unrepresented_extra_args(env, monkeypatch):
    monkeypatch.setenv("SONICFORGE_ENABLE_FAKE", "0")
    monkeypatch.setenv(
        "SONICFORGE_GAME_AUDIO_COMMAND",
        "/usr/bin/python3 /tmp/worker.py --unexpected-option",
    )
    settings = load_settings()

    with pytest.raises(WorkerError, match="optional script only"):
        route(settings, "audio.sfx.generate", "auto")


def test_external_worker_command_supports_executable_and_script(env, monkeypatch):
    monkeypatch.setenv("SONICFORGE_ENABLE_FAKE", "0")
    monkeypatch.setenv(
        "SONICFORGE_GAME_AUDIO_COMMAND",
        "/usr/bin/python3 /tmp/worker.py",
    )
    settings = load_settings()

    engine, executable, script = route(settings, "audio.sfx.generate", "auto")
    assert engine == "external"
    assert str(executable) == "/usr/bin/python3"
    assert str(script) == "/tmp/worker.py"


def test_worker_environment_has_no_acestep_leftovers(env):
    """ACE-Step を消した（0.13.0）。作業の置き場・VRAM の上限の環境変数を、どの engine にも渡さない。"""
    settings = load_settings()
    for engine in (None, "music.acemusic-v1-flash", "asr.whisper"):
        worker_env = _worker_environment(settings, engine)
        assert not any(key.startswith("ACESTEP_") for key in worker_env if key not in os.environ), engine
        assert "MAX_CUDA_VRAM" not in worker_env or "MAX_CUDA_VRAM" in os.environ


def test_stable_audio_worker_is_cache_only_after_provisioning(env):
    settings = load_settings()

    worker_env = _worker_environment(settings, "audio.stable-audio-3")

    assert worker_env["HF_HUB_OFFLINE"] == "1"
    assert worker_env["TRANSFORMERS_OFFLINE"] == "1"


def test_irodori_worker_is_cache_only_after_provisioning(env):
    settings = load_settings()
    worker_env = _worker_environment(settings, "tts.irodori")

    assert worker_env["HF_HUB_OFFLINE"] == "1"
    assert worker_env["TRANSFORMERS_OFFLINE"] == "1"


def test_other_workers_do_not_inherit_stable_audio_offline_policy(env, monkeypatch):
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)
    settings = load_settings()

    worker_env = _worker_environment(settings, "asr.whisper")

    assert "HF_HUB_OFFLINE" not in worker_env
    assert "TRANSFORMERS_OFFLINE" not in worker_env


def test_irodori_uses_its_own_runtime(env, monkeypatch):
    monkeypatch.setenv("SONICFORGE_ENABLE_FAKE", "0")
    settings = load_settings()
    runtime_python = settings.runtime_dir / "tts-irodori-rocm/bin/python"
    runtime_python.parent.mkdir(parents=True)
    runtime_python.write_text("a" * 64, encoding="utf-8")

    engine, executable, script = route(
        settings, "speech.tts.synthesize", "ja", "tts.irodori"
    )

    assert engine == "tts.irodori"
    assert executable == runtime_python
    assert script.name == "worker.py"
    assert script.parent.name == "irodori_tts"


def test_speech_workers_are_not_capped(env):
    """音声は 1.5〜4 GiB で収まる。上限を渡す理由が無いうえ、渡すと他の
    経路にも影響しかねない。"""
    settings = load_settings()

    for engine in ("tts.irodori", "audio.stable-audio-3"):
        assert "MAX_CUDA_VRAM" not in _worker_environment(settings, engine), engine
