import asyncio
import hashlib

import httpx
import pytest

from sonicforge import setup
from sonicforge.config import ensure_directories, load_settings
from sonicforge.db import make_session_factory


def test_english_tts_is_separately_opt_in_and_ready_only_after_terms(env, monkeypatch):
    monkeypatch.setattr(setup, "detect_backend", lambda: "cpu")
    settings = load_settings()
    ensure_directories(settings)
    assert "tts-supertonic" not in {
        part["id"] for part in setup.plan(settings, "speech-essentials")["components"]
    }
    plan = setup.plan(settings, "tts-supertonic")
    assert [] == plan["blockers"]
    assert plan["terms"] == [setup.SUPERTONIC_TERMS]
    assert setup.SUPERTONIC_LICENSE_URL in plan["warnings"][0]
    assert plan["components"][0]["models"] == [setup.SUPERTONIC_MODEL]
    assert plan["components"][0]["runtime_id"] == "tts-supertonic-cpu"
    factory = make_session_factory(settings)
    with factory() as session:
        with pytest.raises(setup.SetupError, match="terms_required:supertonic-3-openrail-m"):
            asyncio.run(setup.apply(settings, session, "tts-supertonic"))
        assert not (settings.runtime_dir / "tts-supertonic-cpu").exists()
        result = asyncio.run(setup.apply(
            settings, session, "tts-supertonic", accepted_terms=[setup.SUPERTONIC_TERMS]
        ))
        assert result["components"][0]["installed"]
        assert next(x for x in setup.status(session)["components"] if x["id"] == "tts-supertonic")["state"] == "available"


def test_only_pinned_files_are_staged_verified_and_reused(env, monkeypatch):
    settings = load_settings()
    ensure_directories(settings)
    payloads = {"LICENSE": b"fixture terms", "voice_styles/F1.json": b"{}"}
    manifest = {name: (len(payload), hashlib.sha256(payload).hexdigest()) for name, payload in payloads.items()}
    monkeypatch.setattr(setup, "SUPERTONIC_FILES", manifest)
    remote_calls = []

    def response(request):
        prefix = f"/{setup.SUPERTONIC_MODEL}/resolve/{setup.SUPERTONIC_REVISION}/"
        assert request.url.host == "huggingface.co"
        assert request.url.path.startswith(prefix)
        name = request.url.path.removeprefix(prefix)
        remote_calls.append(name)
        return httpx.Response(200, content=payloads[name])

    original_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **opts: original_client(transport=httpx.MockTransport(response), **opts))
    result = asyncio.run(setup._install_supertonic_models(settings))
    assert result[0]["license"] == "openrail-m"
    assert result[0]["revision"] == setup.SUPERTONIC_REVISION
    target = settings.models_dir / "supertonic-3"
    assert (target / "LICENSE").read_bytes() == payloads["LICENSE"]
    assert (target / "voice_styles/F1.json").read_bytes() == b"{}"
    assert asyncio.run(setup._install_supertonic_models(settings)) == result
    assert remote_calls == list(payloads)
    invalid = target / "LICENSE"
    invalid.write_bytes(b"local data to preserve")
    with pytest.raises(setup.SetupError, match="nothing was overwritten"):
        asyncio.run(setup._install_supertonic_models(settings))
    assert invalid.read_bytes() == b"local data to preserve"
    assert remote_calls == list(payloads)


@pytest.mark.parametrize("response_bytes,expected_error", [
    (b"oversized", "exceeds expected size"),
    (b"bad", "does not match the pinned digest"),
])
def test_download_failure_leaves_no_active_model(env, monkeypatch, response_bytes, expected_error):
    settings = load_settings()
    ensure_directories(settings)
    monkeypatch.setattr(setup, "SUPERTONIC_FILES", {"LICENSE": (3, hashlib.sha256(b"yes").hexdigest())})
    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient",
        lambda **opts: original_client(transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=response_bytes)), **opts),
    )
    with pytest.raises(setup.SetupError, match=expected_error):
        asyncio.run(setup._install_supertonic_models(settings))
    assert list(settings.models_dir.iterdir()) == []


def test_supertonic_refuses_model_directory_symlink_escape(env, tmp_path):
    settings = load_settings()
    ensure_directories(settings)
    target = tmp_path / "unrelated-model-dir"
    target.mkdir()
    anchor = target / "shared"
    anchor.write_text("not owned by SonicForge", encoding="utf-8")
    (settings.models_dir / "supertonic-3").symlink_to(target, target_is_directory=True)
    with pytest.raises(setup.SetupError, match="inside SonicForge storage"):
        asyncio.run(setup._install_supertonic_models(settings))
    assert anchor.read_text(encoding="utf-8") == "not owned by SonicForge"
