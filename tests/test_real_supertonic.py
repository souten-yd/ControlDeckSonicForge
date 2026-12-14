"""Opt-in real HTTP smoke: point to an isolated, authorized Supertonic 3 venv and bundle."""

import io
import os
from pathlib import Path
from time import perf_counter
import wave

import pytest
from fastapi.testclient import TestClient

from test_core import load_app


def test_real_offline_english_through_agent_and_library(env, monkeypatch):
    runtime_value = os.environ.get("SONICFORGE_TEST_SUPERTONIC_RUNTIME")
    model_value = os.environ.get("SONICFORGE_TEST_SUPERTONIC_MODEL")
    if not (runtime_value and model_value):
        pytest.skip("isolated licensed Supertonic runtime/model not provided")
    runtime, model = Path(runtime_value).resolve(), Path(model_value).resolve()
    assert (runtime / "bin/python").is_file() and (model / "LICENSE").is_file()
    assert model.joinpath("voice_styles/F1.json").is_file()
    monkeypatch.setenv("SONICFORGE_ENABLE_FAKE", "0")
    monkeypatch.setenv("SONICFORGE_SETUP_TEST_MODE", "0")
    monkeypatch.setenv("SONICFORGE_CONTROLDECK_URL", "http://127.0.0.1:1")
    for name in ("CONTROL_DECK_FEATURE_DATA_DIR", "CONTROL_DECK_SHARED_CACHE_DIR", "SONICFORGE_LEGACY_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    data = env / "data"
    (data / "runtime-state").mkdir(parents=True)
    (data / "models").mkdir()
    (data / "runtime-state/tts-supertonic-cpu").symlink_to(runtime, target_is_directory=True)
    (data / "models/supertonic-3").symlink_to(model, target_is_directory=True)
    app = load_app().app
    with TestClient(app) as client:
        text = "The train delay was announced at four forty-five in the afternoon due to scheduled track maintenance."
        for lang in ("auto", "en"):
            started = perf_counter()
            generated = client.post("/addon/v1/agent/generate", json={
                "task": "speech.tts.synthesize", "content_language": lang,
                "input": {"text": text},
            })
            elapsed = perf_counter() - started
            assert generated.status_code == 200, generated.text
            result = generated.json()
            assert result["state"] == "succeeded", result
            audio = client.get(f"/addon/v1/assets/{result['asset_id']}/content")
            assert audio.status_code == 200
            with wave.open(io.BytesIO(audio.content)) as wav:
                assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (44100, 1, 2)
                assert wav.getnframes() > 44100
                assert any(wav.readframes(wav.getnframes()))
                print(f"Supertonic {lang}: {wav.getnframes()/wav.getframerate():.3f}s audio, HTTP generation {elapsed:.3f}s")
