"""音楽の小さい枠の道（int8 + 送り出し）に要る optimum-quanto。

目的: GPU が混んでいるときの「遅くても作れる道」が、部品の欠けで必ず落ちることを
二度と起こさない。

根拠: 0.7.0 の music runtime には optimum-quanto が入っておらず、枠が 20GiB に
届かないと「No module named 'optimum'」で job が落ちた（2026-12-07、ChaosHead の
音の班。ControlDeck の docs/ISSUES.md に記録）。GPU が空いている間は全部載せの道を
通るので、既存の試験では気づけなかった。
"""

from __future__ import annotations

import builtins
import importlib.util
from pathlib import Path

import pytest

from sonicforge.config import load_settings
from sonicforge.setup import runtime_specs

ROOT = Path(__file__).resolve().parents[1]


def load_worker():
    spec = importlib.util.spec_from_file_location(
        "acestep_worker_quanto", ROOT / "worker_packs/acestep/worker.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_music_requirements_carry_optimum_quanto():
    text = (ROOT / "runtimes/music-rocm/requirements.txt").read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines() if not line.startswith("#")]
    assert any(line.startswith("optimum-quanto") for line in lines)


def test_setup_smoke_imports_check_quanto(env, monkeypatch):
    monkeypatch.setattr("sonicforge.setup.detect_backend", lambda: "rocm")
    specs = runtime_specs(load_settings(), "music")
    music = next(spec for spec in specs if spec.component == "music")
    assert "optimum.quanto" in music.smoke_imports


def test_missing_quanto_is_refused_with_a_way_out(monkeypatch):
    worker = load_worker()
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("optimum"):
            raise ModuleNotFoundError("No module named 'optimum'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(worker.QuantoMissingError, match="Re-run SonicForge setup"):
        worker._require_quanto()
