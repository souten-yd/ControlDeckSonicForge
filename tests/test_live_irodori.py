import json
from pathlib import Path
import struct
import subprocess
import sys
import wave

import pytest

from sonicforge.live_api import wav_mono_pcm
from sonicforge.live_v2 import LiveV2Hello, _stages
from sonicforge.live_runtime import _concat_wavs
from sonicforge.live_workers import LiveTtsUnavailable, prepare_live_tts_request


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


def test_live_translation_uses_english_without_substituting_saved_voices():
    en = LiveV2Hello(preset="translate", target_language="en", source_language="ja")
    ja = LiveV2Hello(preset="translate", target_language="ja", source_language="en")
    for hello in (en, ja):
        assert [stage.kind for stage in _stages(hello)] == ["speech.asr", "host.ai.text", "speech.tts"]
        assert _stages(hello)[-1].language == hello.target_language

    assert prepare_live_tts_request({"input": {"text": "日本語の返事"}})["content_language"] == "ja"
    for language in ("en", "auto"):
        english = prepare_live_tts_request({"input": {"text": "English response"}}, language=language)
        assert english["routing"] == {"engine": "tts.supertonic", "model": None, "device": "cpu"}
    with pytest.raises(LiveTtsUnavailable, match="tts_language_unsupported"):
        prepare_live_tts_request({"input": {"text": "日本語でもen指定"}}, language="en")
    with pytest.raises(LiveTtsUnavailable, match="english_saved_voice_unavailable"):
        prepare_live_tts_request({"input": {"text": "English response", "voice_id": "voice:chosen"}})


def test_irodori_pcm24_to_live_pcm16(tmp_path):
    file = tmp_path / "irodori.wav"
    values = [-8388608, -32768 * 64, -1, 0, 256, 8388607]
    with wave.open(str(file), "wb") as stream:
        stream.setparams((1, 3, 48000, len(values), "NONE", ""))
        stream.writeframes(b"".join(sample.to_bytes(3, "little", signed=True) for sample in values))
    assert struct.unpack("<6h", wav_mono_pcm(file, 48000)) == tuple(value >> 8 for value in values)


def test_persisted_mixed_language_audio_uses_one_pcm_format(tmp_path):
    files = [tmp_path / "ja.wav", tmp_path / "en.wav"]
    for f, width, rate in zip(files, (3, 2), (48000, 24000)):
        with wave.open(str(f), "wb") as stream:
            stream.setparams((1, width, rate, 4, "NONE", ""))
            stream.writeframes(bytes(width * 4))
    target = tmp_path / "combined.wav"
    _concat_wavs(files, target)
    with wave.open(str(target), "rb") as stream:
        assert (stream.getnchannels(), stream.getsampwidth(), stream.getframerate(), stream.getnframes()) == (1, 2, 48000, 12)


def test_live_v2_english_is_lazy_and_never_requests_a_gpu(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from sonicforge import live_session_resources
    from sonicforge.live_session_resources import LiveSessionResources
    from sonicforge.pipeline_schema import PipelineStage
    from sonicforge.workers import WorkerError

    class MissingRuntime:
        def __init__(self, _settings, **kwargs):
            assert kwargs["routing_engine"] == "tts.supertonic"
            assert kwargs["device_id"] is None

        async def execute(self, request, *_args):
            assert request["routing"]["device"] == "cpu"
            raise WorkerError("optional English runtime unavailable")

    async def fail_gpu(*_args):
        raise AssertionError("English live TTS must never request a GPU lease")

    async def run():
        monkeypatch.setattr(live_session_resources, "PersistentWorker", MissingRuntime)
        resources = LiveSessionResources(
            jobs=SimpleNamespace(
                settings=SimpleNamespace(enable_fake_worker=False),
                _apply_tts_preferences=lambda request: request,
                _resolve_voice=lambda request: request,
            ),
            host_client=None,
            identity=object(),
            stages=[PipelineStage(id="tts", kind="speech.tts", language="auto")],
            label="test",
        )
        resources.workers = object()
        monkeypatch.setattr(resources, "_acquire_speech_lease", fail_gpu)
        with pytest.raises(LiveTtsUnavailable, match="supertonic_unavailable"):
            await resources.execute_tts(
                {"task": "speech.tts.synthesize", "content_language": "auto", "input": {"text": "English"}},
                tmp_path, lambda *_: None,
            )

    asyncio.run(run())
