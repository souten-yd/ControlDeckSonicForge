import asyncio
import os

import pytest

from sonicforge import setup
from sonicforge.config import ensure_directories, load_settings
from sonicforge.db import make_session_factory


def test_runtime_bootstrap_uses_host_python_in_frozen_bundle(monkeypatch):
    monkeypatch.setattr(setup.shutil, "which", lambda name: "/usr/bin/python3" if name == "python3" else None)
    monkeypatch.setattr(setup.sys, "executable", "/tmp/sonicforge-core")

    assert setup._runtime_bootstrap_python() == "/usr/bin/python3"


def test_runtime_bootstrap_requires_host_python(monkeypatch):
    monkeypatch.setattr(setup.shutil, "which", lambda _name: None)

    with pytest.raises(setup.SetupError, match="python3 is required"):
        setup._runtime_bootstrap_python()


def test_setup_plan_and_idempotent_apply(env, monkeypatch):
    monkeypatch.setattr(setup, "detect_backend", lambda: "rocm")
    settings = load_settings()
    ensure_directories(settings)
    factory = make_session_factory(settings)
    plan = setup.plan(settings, "speech-essentials")
    assert plan["components"][0]["id"] == "speech-essentials"
    assert plan["components"][0]["models"] == [
        setup.QWEN_CUSTOM_VOICE,
        setup.QWEN_CLONE_BASE,
        setup.QWEN_VOICE_DESIGN,
        setup.KOTOBA_WHISPER,
        setup.WHISPER_TURBO,
    ]
    assert setup.QWEN_VOICE_DESIGN == "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
    assert plan["components"][0]["runtime_ids"] == ["speech-rocm"]

    with factory() as session:
        first = asyncio.run(setup.apply(settings, session, "speech-essentials"))
    with factory() as session:
        second = asyncio.run(setup.apply(settings, session, "speech-essentials"))
        state = setup.status(session)

    assert state["state"] == "available"
    assert first["components"][0]["installed"]
    assert second["components"][0]["installed"]


def test_gpt_sovits_has_a_separate_setup_profile(env, monkeypatch):
    settings = load_settings()
    ensure_directories(settings)
    monkeypatch.setattr(setup, "detect_backend", lambda: "rocm")

    plan = setup.plan(settings, "gpt-sovits")

    assert plan["components"][0]["id"] == "gpt-sovits"
    assert plan["components"][0]["runtime_ids"] == ["speech-gpt-sovits-rocm"]
    assert plan["components"][0]["models"] == [setup.GPT_SOVITS_MODEL]


def test_game_audio_plan_prefetches_gated_small_sfx_after_terms(env):
    settings = load_settings()
    ensure_directories(settings)
    plan = setup.plan(settings, "game-audio")

    component = plan["components"][0]
    assert component["id"] == "game-audio"
    assert component["runtime_id"] == "game-audio-cpu"
    assert component["models"] == [setup.STABLE_AUDIO_SMALL_SFX]
    assert component["terms"] == [setup.STABILITY_TERMS]
    assert setup.STABLE_AUDIO_SMALL_SFX == "stabilityai/stable-audio-3-small-sfx"


def test_music_plan_is_acemusic_only(env, monkeypatch):
    """音楽の部品は ACE Music v1 Flash だけ（0.13.0 で ACE-Step を消した）。重みは音楽の runtime が
    `acemusic download` で取るので、plan の models は取得済みの記録としては空で、同意が要る。"""
    settings = load_settings()
    ensure_directories(settings)
    monkeypatch.setattr(setup, "detect_backend", lambda: "rocm")

    plan = setup.plan(settings, "music")
    component = plan["components"][0]
    assert component["id"] == "music"
    assert component["runtime_id"] == "music-acemusic-rocm"
    assert component["terms"] == [setup.ACEMUSIC_LICENSE_ID]


def test_atomic_runtime_activation_relocates_console_scripts(tmp_path):
    staging = tmp_path / "runtime-state" / ".staging" / "speech-rocm-test"
    active = tmp_path / "runtime-state" / "speech-rocm"
    bin_dir = staging / "bin"
    bin_dir.mkdir(parents=True)
    console = bin_dir / "hf"
    console.write_text(
        f"#!{staging}/bin/python3.12\nprint('ok')\n",
        encoding="utf-8",
    )
    console.chmod(0o755)
    activate = bin_dir / "activate"
    activate.write_text(f'VIRTUAL_ENV="{staging}"\n', encoding="utf-8")
    external = bin_dir / "external"
    external.write_text("#!/usr/bin/python3\nprint('ok')\n", encoding="utf-8")

    changed = setup._relocate_virtualenv(staging, active)

    assert changed == 2
    assert console.read_text(encoding="utf-8").startswith(
        f"#!{active}/bin/python3.12\n"
    )
    assert str(active) in activate.read_text(encoding="utf-8")
    assert external.read_text(encoding="utf-8").startswith("#!/usr/bin/python3\n")
    assert os.access(console, os.X_OK)

    stale = tmp_path / "runtime-state" / ".staging" / "speech-rocm-old"
    console.write_text(
        f"#!{stale}/bin/python3.12\nprint('ok')\n",
        encoding="utf-8",
    )
    activate.write_text(f'VIRTUAL_ENV="{stale}"\n', encoding="utf-8")
    staging.rename(active)
    console = active / "bin" / "hf"
    activate = active / "bin" / "activate"

    assert setup._relocate_virtualenv(active, active) == 2
    assert console.read_text(encoding="utf-8").startswith(
        f"#!{active}/bin/python3.12\n"
    )
    assert str(active) in activate.read_text(encoding="utf-8")


def test_reapply_needs_no_disk_space_for_installed_runtimes(env, monkeypatch):
    """更新（provision）のたびに、入っている runtime の見積りまで空きを求めないこと（0.11.0 で空き 7.7GB の機械が更新できなかった）。"""
    monkeypatch.setattr(setup, "detect_backend", lambda: "rocm")
    settings = load_settings()
    ensure_directories(settings)
    factory = make_session_factory(settings)
    with factory() as session:
        asyncio.run(setup.apply(settings, session, "speech-essentials"))

    class Usage:
        free = 1024

    monkeypatch.setattr(setup.shutil, "disk_usage", lambda _path: Usage())
    with factory() as session:
        again = asyncio.run(setup.apply(settings, session, "speech-essentials"))
    assert again["components"][0]["installed"]

    # まだ入っていない部品は、これまでどおり空きを確かめて断る。
    with factory() as session, pytest.raises(setup.SetupError, match="insufficient_disk_space"):
        asyncio.run(setup.apply(settings, session, "game-audio", accepted_terms=[setup.STABILITY_TERMS]))
