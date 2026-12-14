"""Supertonic worker protocol and safe stock-only behavior (no model download)."""

import importlib.util
import json
import wave
from pathlib import Path

import pytest

WORKER_PATH = Path(__file__).resolve().parents[1] / "worker_packs/supertonic_tts/worker.py"
spec = importlib.util.spec_from_file_location("sonicforge_supertonic_worker", WORKER_PATH)
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


def request(work_dir, **inp):
    return {
        "request": {"task": "speech.tts.synthesize", "content_language": "en",
                    "input": {"text": "Hello from SonicForge.", **inp}},
        "work_dir": str(work_dir),
    }


@pytest.mark.parametrize("field", [
    "voice_id", "speaker", "_internal_voice", "reference_grant", "upload_id",
    "reference_audio", "_internal_staged_input", "_internal_reference_audio",
])
def test_an_explicit_voice_or_reference_is_not_ignored(tmp_path, field):
    with pytest.raises(ValueError, match="stock voice only"):
        worker.handle(request(tmp_path / "output", **{field: "present"}))
    assert not (tmp_path / "output").exists()


def test_persistent_protocol_recovers_and_writes_pcm(monkeypatch, tmp_path, capsys):
    import io
    import sys

    model = tmp_path / "model"
    model.mkdir()
    monkeypatch.setenv(worker.MODEL_DIR_ENV, str(model))
    seen = []

    def render(model_dir, text):
        seen.append((model_dir, text))
        return b"\x01\x00" * 4410, 44100

    monkeypatch.setattr(worker, "_render", render)
    records = [
        dict(request(tmp_path / "reject", voice_id="voice:example"), request_id="reject"),
        dict(request(tmp_path / "first"), request_id="first"),
        request(tmp_path / "second"),
        {"type": "shutdown"},
        request(tmp_path / "never"),
    ]
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(map(json.dumps, records))))
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    worker.main()
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(event["type"], event.get("request_id")) for event in events] == [
        ("error", "reject"), ("progress", "first"), ("result", "first"),
        ("progress", None), ("result", None),
    ]
    for result in (events[2], events[4]):
        assert result["engine_id"] == "tts.supertonic"
        assert result["model_license_id"] == "OpenRAIL-M"
        assert result["model_revision"] == worker.MODEL_REVISION
        assert result["payload"]["voice"] == "F1"
        with wave.open(result["output_path"], "rb") as f:
            assert (f.getframerate(), f.getnchannels(), f.getsampwidth(), f.getnframes()) == (44100, 1, 2, 4410)
    assert seen == [(model, "Hello from SonicForge.")] * 2
    assert not (tmp_path / "never").exists()


def test_rejects_missing_assets_and_japanese(tmp_path, monkeypatch):
    monkeypatch.delenv(worker.MODEL_DIR_ENV, raising=False)
    payload = request(tmp_path / "result")
    with pytest.raises(ValueError, match="not installed"):
        worker.handle(payload)
    payload["request"]["content_language"] = "ja"
    with pytest.raises(ValueError, match="English text only"):
        worker.handle(payload)


def test_unsupported_unicode_is_filtered_without_removing_words(tmp_path):
    folder = tmp_path / "onnx"
    folder.mkdir()
    cmap = list(range(128))
    (folder / "unicode_indexer.json").write_text(json.dumps(cmap), encoding="utf-8")
    assert worker._supported_only("Hello ☀️ world!", tmp_path) == "Hello  world!"
    with pytest.raises(ValueError, match="no supported characters"):
        worker._supported_only("☀️", tmp_path)
