"""Qwen3-TTS の読み上げの長さの上限（0.7.1）。

目的: 止まらなくなった読み上げを上流の既定の上限まで喋らせない。
根拠: 2026-12-07 の実測で 24 字の台詞が 423 秒・23 字が 655 秒になり、1 行に 14 分かかった例もあった。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_qwen_generation_is_capped_by_text_length():
    spec = importlib.util.spec_from_file_location("qwen_worker", ROOT / "worker_packs/qwen_tts/worker.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    assert worker.max_new_tokens_for("読め。") == 15 * 12
    assert worker.max_new_tokens_for("あ" * 60) == 60 * 12
    source = (ROOT / "worker_packs/qwen_tts/worker.py").read_text(encoding="utf-8")
    assert source.count("max_new_tokens_for(text)") == 2  # 声の複製と既定の声の両方
