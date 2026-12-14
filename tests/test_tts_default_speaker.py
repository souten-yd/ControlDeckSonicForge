"""Irodori speaks Japanese without pretending to support English voice output."""
from dataclasses import replace

import pytest

from sonicforge.config import ensure_directories, load_settings
from sonicforge.db import make_session_factory
from sonicforge.events import EventBus
from sonicforge.jobs import JobManager, SpeechUnavailable
from sonicforge.speech_policy import japanese_text


def test_auto_language_accepts_japanese_text():
    for text in ("こんにちは", "漢字だけの文", "OpenCodeで読んで。"):
        assert japanese_text(text)
    for text in ("", "Hello", "12345"):
        assert not japanese_text(text)


def test_english_tts_is_refused_before_worker_execution(env):
    settings=replace(load_settings(), enable_fake_worker=False)
    ensure_directories(settings)
    manager=JobManager(settings, make_session_factory(settings), EventBus())
    for language, text in (("en","Hello"),("auto","Hello"),("en","こんにちは")):
        request={"task":"speech.tts.synthesize","content_language":language,"input":{"text":text}}
        with pytest.raises(SpeechUnavailable) as exc:
            manager._require_japanese_tts(request)
        assert exc.value.code == "unsupported_tts_language"
    manager._require_japanese_tts({"content_language":"auto","input":{"text":"こんにちは"}})


def test_english_public_job_finishes_with_a_language_error(env,monkeypatch):
    from fastapi.testclient import TestClient
    from test_core import load_app

    monkeypatch.setenv("SONICFORGE_ENABLE_FAKE","0")
    m=load_app()
    with TestClient(m.app) as c:
        response=c.post("/addon/v1/agent/generate",json={
            "task":"speech.tts.synthesize",
            "content_language":"en",
            "input":{"text":"Do not play this as Japanese."},
        })
        assert response.status_code == 200,response.text
        body=response.json()
        assert body["state"] == "failed" and body["error"]["code"] == "unsupported_tts_language"
        assert c.get(f"/addon/v1/jobs/{body['job_id']}").json()["error_code"] == "unsupported_tts_language"
        assert c.get("/addon/v1/assets").json()["assets"] == []
