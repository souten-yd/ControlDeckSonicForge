"""同じ声の読み上げを束ねて 1 回で作る。

目的: 順番待ちの同じ声（Qwen3-TTS の声の複製）の行を、1 回の生成に束ねること。束ねた
結果が各 job に正しく渡ること。束が落ちたら各 job が 1 行ずつ作り直せること。既定では
束ねないこと（行/時間と声の同一性を測ってから既定を上げる）。

根拠: 2026-12-07 音の班の実測。SonicForge は重い仕事を 1 本ずつ流すので、2 本・3 本
同時に頼んでも約 315 行/時で変わらなかった。上流の generate_voice_clone は文のリストを取る。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from sonicforge import jobs as jobs_mod
from sonicforge.config import ensure_directories, load_settings
from sonicforge.workers import WorkerResult


def _manager():
    from sonicforge.db import make_session_factory
    from sonicforge.events import EventBus

    settings = load_settings()
    ensure_directories(settings)
    return jobs_mod.JobManager(settings, make_session_factory(settings), EventBus())


def _request(text: str, voice: str = "voice:a", source: str = "clone") -> dict:
    return {"task": "speech.tts.synthesize", "routing": {"engine": "tts.qwen3"},
            "input": {"text": text, "_internal_voice": {"id": voice, "source_type": source}}}


async def _progress(*_args):
    return None


def _result(work_dir: Path, tag: str) -> WorkerResult:
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "output.wav").write_bytes(b"RIFF")
    return WorkerResult("tts.qwen3", None, None, None, None, work_dir / "output.wav", {"tag": tag})


def test_off_by_default(env):
    manager = _manager()
    assert jobs_mod.tts_batch_max() == 1
    assert manager._speech_batch_key(_request("行くぞ")) is None


def test_waiting_lines_of_the_same_voice_are_made_together(env, monkeypatch, tmp_path):
    monkeypatch.setenv("SONICFORGE_TTS_BATCH_MAX", "3")
    manager = _manager()
    calls: list[list[str]] = []

    async def fake_many(_settings, items, _progress):
        calls.append([request["input"]["text"] for request, _ in items])
        return [_result(work_dir, request["input"]["text"]) for request, work_dir in items]

    async def single(_settings, request, work_dir, _progress):
        calls.append([request["input"]["text"]])
        return _result(work_dir, request["input"]["text"])

    monkeypatch.setattr(jobs_mod, "execute_many", fake_many)
    monkeypatch.setattr(jobs_mod, "execute", single)

    async def scenario():
        entries = [
            manager._register_speech(f"job:{i}", _request(text, voice), tmp_path / str(i))
            for i, (text, voice) in enumerate([("一", "voice:a"), ("二", "voice:a"), ("三", "voice:b"), ("四", "voice:a"), ("五", "voice:a")])
        ]
        results = []
        for entry in entries:  # 順番が来た順に（serialized の代わり）
            results.append(await manager._run_speech_batch(entry, _progress, None))
            manager._unregister_speech(entry)
        return results

    results = asyncio.run(scenario())
    # 声 a の 4 行は 3 行と 1 行に束ねられ、声 b は単独。束ねられた行は 2 度作らない。
    assert calls == [["一", "二", "四"], ["三"], ["五"]]
    assert [r.payload["tag"] for r in results] == ["一", "二", "三", "四", "五"]


def test_a_failed_batch_falls_back_to_one_line_each(env, monkeypatch, tmp_path):
    monkeypatch.setenv("SONICFORGE_TTS_BATCH_MAX", "4")
    manager = _manager()

    async def broken_many(*_args):
        raise RuntimeError("batch failed")

    made: list[str] = []

    async def single(_settings, request, work_dir, _progress):
        made.append(request["input"]["text"])
        return _result(work_dir, request["input"]["text"])

    monkeypatch.setattr(jobs_mod, "execute_many", broken_many)
    monkeypatch.setattr(jobs_mod, "execute", single)

    async def scenario():
        first = manager._register_speech("job:1", _request("一"), tmp_path / "1")
        second = manager._register_speech("job:2", _request("二"), tmp_path / "2")
        with pytest.raises(RuntimeError):
            await manager._run_speech_batch(first, _progress, None)
        manager._unregister_speech(first)
        return await manager._run_speech_batch(second, _progress, None)

    assert asyncio.run(scenario()).payload["tag"] == "二"
    assert made == ["二"]


def test_only_cloned_voices_are_batched(env, monkeypatch):
    monkeypatch.setenv("SONICFORGE_TTS_BATCH_MAX", "4")
    manager = _manager()
    assert manager._speech_batch_key(_request("x", source="design")) is None
    assert manager._speech_batch_key({**_request("x"), "routing": {"engine": "tts.irodori"}}) is None
    assert manager._speech_batch_key(_request("x")) is not None


def test_execute_many_reads_one_result_per_line(env, monkeypatch, tmp_path):
    """worker へは 1 行で束を渡し、行ごとの結果を順に受け取る（常駐でない worker でも）。"""
    import sys

    from sonicforge import workers

    script = tmp_path / "batch_worker.py"
    script.write_text(
        "import json, sys, pathlib\n"
        "payload = json.loads(sys.stdin.readline())\n"
        "for i, item in enumerate(payload['batch']):\n"
        "    out = pathlib.Path(item['work_dir']) / 'output.wav'\n"
        "    out.write_bytes(b'RIFF')\n"
        "    print(json.dumps({'type': 'result', 'index': i, 'output_path': str(out), 'payload': {'text': item['request']['input']['text']}}), flush=True)\n",
        encoding="utf-8",
    )
    # 常駐しない engine の名で走らせる（常駐の表に閉じた event loop の process を残さない）
    monkeypatch.setattr(workers, "route", lambda *_args: ("test.batch", Path(sys.executable), script))
    items = [(_request(text), tmp_path / f"w{i}") for i, text in enumerate(["一", "二"])]
    results = asyncio.run(workers.execute_many(load_settings(), items, _progress))
    assert [r.payload["text"] for r in results] == ["一", "二"]
    assert results[1].output_path == (tmp_path / "w1" / "output.wav").resolve()
