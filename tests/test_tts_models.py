from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sonicforge import tts_models
from sonicforge.config import ensure_directories, load_settings
from sonicforge.db import AppPreference, TtsModelPack, Voice, make_session_factory
from sonicforge.events import EventBus
from sonicforge.jobs import JobManager, SpeechUnavailable
from test_core import load_app


def test_retired_pack_routes_are_disabled_and_existing_files_preserved(env):
    m=load_app()
    settings=load_settings()
    pack_id="gpt-sovits:legacy"
    model=settings.models_dir / "gpt-sovits/custom/legacy/model.ckpt"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"isolated historical weights")
    with m.base.session_factory() as session:
        session.add(TtsModelPack(
            id=pack_id, engine_id="tts.gpt-sovits", name="old",
            relative_path=str(model.parent.relative_to(settings.data_dir)),
            manifest={"t2s_weights": model.name},
            archive_sha256="a"*64, size_bytes=model.stat().st_size,
        ))
        session.commit()
    with TestClient(m.app) as c:
        assert c.get("/addon/v1/tts/models").json()["models"] == []
        for verb, route in (
            ("post", "/addon/v1/tts/models/upload"),
            ("put", f"/addon/v1/tts/models/{pack_id}/activate"),
            ("delete", f"/addon/v1/tts/models/{pack_id}"),
        ):
            reply=c.request(verb, route)
            assert reply.status_code == 410 and reply.json()["detail"]["code"] == "retired_tts_engine"
        # Even a legacy archive with unsafe paths cannot reach an extractor.
        import io
        import zipfile
        payload=io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.writestr("../escape", b"must not extract")
        response=c.post("/addon/v1/tts/models/upload", files={
            "file": ("unsafe.zip",payload.getvalue(),"application/zip"),
        })
        assert response.status_code == 410
    assert model.read_bytes() == b"isolated historical weights"
    assert not list(settings.data_dir.rglob("escape"))
    with m.base.session_factory() as session:
        row=session.get(TtsModelPack,pack_id)
        assert row is not None and row.engine_id == "tts.gpt-sovits"
        assert row.manifest == {"t2s_weights": model.name}


def test_legacy_preference_exposes_irodori_without_rewriting_stored_defaults(env):
    settings=load_settings()
    ensure_directories(settings)
    factory=make_session_factory(settings)
    values={"tts.engine":"tts.gpt-sovits","tts.gpt_sovits.model":"gpt-sovits:old"}
    with factory() as session:
        session.add_all([AppPreference(key=k,value={"id":v}) for k,v in values.items()])
        session.commit()
        assert tts_models.preferences(session)["engine_id"] == "tts.irodori"
        assert tts_models.preferences(session)["gpt_sovits_model_id"] is None
        with pytest.raises(tts_models.ModelPackError, match="retired"):
            tts_models.set_preference(session, engine_id="tts.gpt-sovits")
        assert tts_models.set_preference(session, engine_id="tts.irodori")["engine_id"] == "tts.irodori"
        assert {key:session.get(AppPreference,key).value["id"] for key in values} == values


def test_legacy_voice_reference_reuse_requires_scope_rights_and_japanese(env,tmp_path):
    m=load_app()
    settings=replace(load_settings(), enable_fake_worker=False)
    local=settings.data_dir/"voices"
    local.mkdir(exist_ok=True)
    approved=local/"old.wav"
    approved.write_bytes(b"synthetic signal marker")
    outside=tmp_path/"outside.wav"
    outside.write_bytes(b"outside")
    (local/"outside.wav").symlink_to(outside)
    examples={
        "approved": ("clone",["ja","en"],True,"voices/old.wav"),
        "no_rights": ("clone",["ja"],False,"voices/old.wav"),
        "wrong_language": ("clone",["en"],True,"voices/old.wav"),
        "unknown_path": ("clone",["ja"],True,"voices/missing.wav"),
        "out_of_scope": ("clone",["ja"],True,"voices/outside.wav"),
        "legacy_preset": ("built-in",["ja"],False,None),
    }
    with m.base.session_factory() as session:
        for name,(kind,langs,rights,reference) in examples.items():
            session.add(Voice(id=f"voice:{name}",name=name,source_type=kind,languages=langs,
                              rights_confirmed=rights,engine_id="tts.qwen3",
                              recipe={"reference_audio": reference} if reference else {}))
        session.commit()
    with TestClient(m.app) as c:
        visible={entry["id"]:entry for entry in c.get("/addon/v1/voices").json()["voices"]}
    assert set(visible) == {f"voice:{name}" for name in examples}
    assert visible["voice:approved"]["tts_available"]
    assert visible["voice:approved"]["engine_id"] == "tts.qwen3"
    assert visible["voice:approved"]["playback_engine"] == "tts.irodori"
    manager=JobManager(settings,m.base.session_factory,EventBus())
    for name,example in examples.items():
        request={"task":"speech.tts.synthesize","input":{"text":"こんにちは","voice_id":f"voice:{name}"}}
        routed=manager._apply_tts_preferences(request)
        if name == "approved":
            reused=manager._resolve_voice(routed)
            assert reused["routing"]["engine"] == "tts.irodori"
            assert Path(reused["input"]["_internal_voice"]["recipe"]["reference_audio"]) == approved
        else:
            assert not visible[f"voice:{name}"]["tts_available"]
            assert visible[f"voice:{name}"]["playback_engine"] is None
            with pytest.raises(SpeechUnavailable) as exc:
                manager._resolve_voice(routed)
            assert exc.value.code == "voice_requires_irodori_reference"
        with m.base.session_factory() as session:
            original=session.get(Voice,f"voice:{name}")
            assert original.engine_id == "tts.qwen3" and original.recipe.get("reference_audio") == example[3]
    assert approved.read_bytes() == b"synthetic signal marker"
    assert outside.read_bytes() == b"outside"
