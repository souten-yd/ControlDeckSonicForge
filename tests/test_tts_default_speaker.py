"""Language routing keeps an English stock voice without substituting a saved voice."""
from dataclasses import replace

import pytest

from sonicforge.config import ensure_directories, load_settings
from sonicforge.db import make_session_factory
from sonicforge.events import EventBus
from sonicforge.jobs import JobManager, SpeechUnavailable
from sonicforge.speech_policy import japanese_text, synthesis_language


def test_auto_language_prefers_japanese_in_mixed_text():
    for text in ("こんにちは", "漢字だけの文", "OpenCodeで読んで。"):
        assert japanese_text(text)
        assert synthesis_language(text) == "ja"
    for text in ("", "Hello", "12345"):
        assert not japanese_text(text)
    assert synthesis_language("Good morning.") == "en"
    assert synthesis_language("2026", "en") == "en"


def test_english_routes_cpu_and_requires_own_setup_for_stock_voice(env):
    settings = replace(load_settings(), enable_fake_worker=False)
    ensure_directories(settings)
    manager = JobManager(settings, make_session_factory(settings), EventBus())
    for language in ("en", "auto"):
        request = manager._apply_tts_preferences({
            "task": "speech.tts.synthesize", "content_language": language,
            "input": {"text": "Hello"}, "routing": {"engine": "tts.qwen3", "model": "obsolete"},
        })
        assert request["content_language"] == "en"
        assert request["routing"] == {"engine": "tts.supertonic", "device": "cpu"}
        assert not manager._gpu_required(request)
        with pytest.raises(SpeechUnavailable) as exc:
            manager._require_synthesis_route(request)
        assert exc.value.code == "english_tts_setup_required"
        request["input"]["voice_id"] = "voice:missing"
        with pytest.raises(SpeechUnavailable) as exc:
            manager._require_synthesis_route(request)
        assert exc.value.code == "english_voice_not_supported"
    japanese = manager._apply_tts_preferences({
        "task": "speech.tts.synthesize", "input": {"text": "OpenCode の確認です。"},
    })
    assert japanese["routing"]["engine"] == "tts.irodori"
    manager._require_synthesis_route(japanese)


def test_english_public_job_cannot_silently_synthesize_selected_voice(env, monkeypatch):
    from fastapi.testclient import TestClient
    from test_core import load_app

    monkeypatch.setenv("SONICFORGE_ENABLE_FAKE", "0")
    m = load_app()
    with TestClient(m.app) as c:
        response = c.post("/addon/v1/agent/generate", json={
            "task": "speech.tts.synthesize", "content_language": "en",
            "input": {"text": "Do not replace my voice.", "voice_id": "voice:4aa54bbe-ef45-40dc-9ae3-e89a55017bca"},
        })
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["state"] == "failed" and body["error"]["code"] == "english_voice_not_supported"
        assert c.get(f"/addon/v1/jobs/{body['job_id']}").json()["error_code"] == "english_voice_not_supported"
        assert c.get("/addon/v1/assets").json()["assets"] == []
