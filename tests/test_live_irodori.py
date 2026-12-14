import json
from pathlib import Path
import struct
import subprocess
import sys
import wave

from sonicforge.live_api import wav_mono_pcm
from sonicforge.live_v2 import LiveV2Hello, _stages
from sonicforge.live_workers import can_speak_japanese


def test_irodori_correlates_error_events_without_gpu(tmp_path):
    worker = Path(__file__).resolve().parents[1] / "worker_packs/irodori_tts/worker.py"
    requests = [
        {"request_id": "live:en", "request": {"content_language": "en", "input": {"text": "english"}}, "work_dir": str(tmp_path / "en")},
        {"request_id": "live:ja", "request": {"content_language": "ja", "input": {"text": "日本語"}, "routing": {"model": "missing-for-test"}}, "work_dir": str(tmp_path / "ja")},
        {"request": {"input": {}}, "work_dir": str(tmp_path / "legacy")},
    ]
    result = subprocess.run(
        [sys.executable, str(worker)],
        input="".join(json.dumps(item) + "\n" for item in requests),
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    events = [json.loads(line) for line in result.stdout.splitlines()]
    assert [event.get("request_id") for event in events] == ["live:en", "live:ja", None]
    assert all(event["type"] == "error" for event in events)
    assert "Japanese only" in events[0]["message"]
    assert "unknown Irodori model" in events[1]["message"]


def test_live_en_translation_keeps_asr_and_host_text_without_leasing_tts():
    en = LiveV2Hello(preset="translate", target_language="en", source_language="ja")
    ja = LiveV2Hello(preset="translate", target_language="ja", source_language="en")
    assert [stage.kind for stage in _stages(en)] == ["speech.asr", "host.ai.text"]
    assert [stage.kind for stage in _stages(ja)] == ["speech.asr", "host.ai.text", "speech.tts"]
    assert can_speak_japanese("日本語の返事", "auto")
    assert not can_speak_japanese("English response", "auto")
    assert not can_speak_japanese("日本語でもen指定", "en")


def test_irodori_pcm24_to_live_pcm16(tmp_path):
    file = tmp_path / "irodori.wav"
    values = [-8388608, -32768 * 64, -1, 0, 256, 8388607]
    with wave.open(str(file), "wb") as stream:
        stream.setparams((1, 3, 48000, len(values), "NONE", ""))
        stream.writeframes(b"".join(sample.to_bytes(3, "little", signed=True) for sample in values))
    assert struct.unpack("<6h", wav_mono_pcm(file, 48000)) == tuple(value >> 8 for value in values)
