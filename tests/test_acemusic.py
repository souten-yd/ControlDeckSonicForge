"""ACE Music v1 Flash（音楽の生成の選べる engine）の配線。

目的:
  - 実行環境の定義（別の venv・版の固定・同意）が崩れないこと。ACE-Step の music-rocm と混ざらないこと。
  - 音楽の依頼がすべて ACE Music へ行き、ACE-Step の指定（保存済みの依頼・古い呼び出し側）が落ちずに寄ること。
  - ACE-Step を機能ごと消した移行（定義・実行環境・古い状態の読み替え・片付け）。
  - 担い手が、歌詞・楽器だけ・長さ・seed・bpm を service へ渡すこと（歌入りで歌詞を落とさない）。
  - 使わない時間が続いたら service を止めて GPU を返すこと。EOF・場所を空ける頼みでも止まること。
  - GPU の貸し借り（broker への申告・常駐の申告・退いてくれの頼み）に乗ること。
  - 出所のリンク（"ACE Music" → https://acemusic.ai）が画面・help・version に出ること。

根拠: 2026-12-12 の利用者の依頼「ACE-Music V1 Flash を導入して」と、同日の決定「ACE-Music を新しいメインとし、
ACE Step は機能ごと消す」（docs/21-ace-music.md）。重みのライセンス
（ACE Music v1 Flash Community License）の第 3 節が、使う画面・help/version・文書に出所のリンクを求める。

GPU を使う試験は最後の 1 本だけで、SONICFORGE_ACEMUSIC_REAL=1 のときしか走らない（testharness.toml の決まり）。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import signal
import socket
import subprocess
import sys
import textwrap
import time
import wave
from pathlib import Path

import pytest
from pydantic import ValidationError

from sonicforge import setup as setup_mod
from sonicforge import workers
from sonicforge.config import ensure_directories, load_settings
from sonicforge.db import SetupComponent, make_session_factory
from sonicforge.schemas import SetupApplyRequest, TaskRequest
from sonicforge.workers import ACEMUSIC_ENGINE, WorkerError, route

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "worker_packs/acemusic/worker.py"


def _load_worker():
    spec = importlib.util.spec_from_file_location("acemusic_worker", WORKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_runtime(settings, runtime_id: str) -> None:
    python = settings.runtime_dir / runtime_id / "bin/python"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text("#!/bin/sh\n" * 8, encoding="utf-8")


# ---------------------------------------------------------------- 実行環境の定義


def test_runtime_is_a_separate_pinned_uv_environment(env, monkeypatch):
    """ACE-Step の music-rocm（torch 2.10）と混ぜない。版・commit・実行ファイルの SHA-256 を固定する。"""
    monkeypatch.setattr(setup_mod, "detect_backend", lambda: "rocm")
    settings = load_settings()
    [spec] = setup_mod.runtime_specs(settings, "music")
    assert spec.runtime_id == "music-acemusic-rocm"
    assert spec.installer == "acemusic" and spec.component == "music"
    # ACE-Step の定義は残っていない。
    assert not hasattr(setup_mod, "ACESTEP_DIT") and not hasattr(setup_mod, "ACESTEP_LM")
    assert "acestep" not in " ".join(spec.extra_install).lower() and not spec.engine_models
    assert {"torch", "vllm", "acemusic"} <= set(spec.smoke_imports)
    assert re.fullmatch(r"[0-9a-f]{40}", setup_mod.ACEMUSIC_COMMIT)
    assert re.fullmatch(r"[0-9a-f]{64}", setup_mod.ACEMUSIC_BINARY_SHA256)
    assert setup_mod.ACEMUSIC_PYTHON_VERSION == "3.14"
    # requirements.txt は vLLM の ROCm 版を版指定で持ち、その wheel の置き場も指す。
    text = spec.requirements.read_text(encoding="utf-8")
    assert re.search(r"^vllm==0\.34\.0rc1\.dev1108\+gf8b29fab4\.rocm100$", text, re.M)
    assert re.search(r"^--extra-index-url https://wheels\.vllm\.ai/rocm/[0-9a-f]{40}/rocm100/$", text, re.M)
    # 取得先は固定の https。release の tar.gz は tag を含む（latest にしない）。
    assert setup_mod.ACEMUSIC_BINARY_URL.startswith("https://github.com/ACE-Music/ACE-Music-V1-Flash/releases/download/v")
    # 大きさ（venv 約 20GB + 重み 約 10GB）の見積りと、同意が要ること。
    assert spec.estimated_bytes >= 30_000_000_000
    assert spec.required_terms == (setup_mod.ACEMUSIC_LICENSE_ID,)


def test_apply_refuses_without_accepting_the_license(env, monkeypatch):
    """重みは Community License。同意なしに取りに行かない（Stable Audio の同意と同じ仕組み）。"""
    monkeypatch.setattr(setup_mod, "detect_backend", lambda: "rocm")
    settings = load_settings()
    ensure_directories(settings)
    factory = make_session_factory(settings)
    with factory() as session, pytest.raises(setup_mod.SetupError, match="terms_required"):
        asyncio.run(setup_mod.apply(settings, session, "music"))
    with factory() as session:
        result = asyncio.run(
            setup_mod.apply(settings, session, "music", accepted_terms=[setup_mod.ACEMUSIC_LICENSE_ID])
        )
    assert result["components"][0]["component"] == "music"


def test_plan_shows_size_license_and_needs_rocm(env, monkeypatch):
    monkeypatch.setattr(setup_mod, "detect_backend", lambda: "rocm")
    settings = load_settings()
    ensure_directories(settings)
    plan = setup_mod.plan(settings, "music")
    assert plan["required_bytes_estimate"] >= 30_000_000_000
    assert plan["terms"] == [setup_mod.ACEMUSIC_LICENSE_ID]
    assert any("acemusic.ai" in warning for warning in plan["warnings"])
    monkeypatch.setattr(setup_mod, "detect_backend", lambda: "cpu")
    specs = setup_mod.runtime_specs(settings, "music")
    assert any("music" in blocker for blocker in setup_mod._blockers(specs))


def test_fingerprint_does_not_follow_the_core_python(env, monkeypatch):
    """この runtime は uv が取る Python 3.14。核の Python が変わるたびに 20GB を作り直さない。"""
    monkeypatch.setattr(setup_mod, "detect_backend", lambda: "rocm")
    [spec] = setup_mod.runtime_specs(load_settings(), "music")
    first = setup_mod._fingerprint(spec)
    monkeypatch.setattr(setup_mod.sys, "version", "3.99.0 (fake)")
    assert setup_mod._fingerprint(spec) == first


def test_binary_is_checked_against_the_pinned_digest(tmp_path):
    import io
    import tarfile

    archive = tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        data = b"#!/bin/sh\necho acemusic 0.1.0\n"
        info = tarfile.TarInfo("acemusic")
        info.size = len(data)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(data))
        evil = tarfile.TarInfo("../evil")
        evil.size = 1
        tar.addfile(evil, io.BytesIO(b"x"))
    target = tmp_path / "bin/acemusic"
    setup_mod._extract_acemusic_binary(archive, target)
    assert target.read_bytes() == data and os.access(target, os.X_OK)
    assert not (tmp_path / "evil").exists() and not (tmp_path.parent / "evil").exists()
    assert setup_mod._sha256_of(archive) != setup_mod.ACEMUSIC_BINARY_SHA256


def test_the_setup_api_and_cli_accept_the_new_profile():
    body = SetupApplyRequest.model_validate({"profile": "music", "components": [], "accepted_terms": []})
    assert setup_mod.PROFILE_COMPONENTS[body.profile] == ["music"]
    SetupApplyRequest.model_validate({"profile": "custom", "components": ["music"]})
    assert "music" in [c["id"] for c in _status_components()]


def _status_components():
    from sonicforge.db import make_session_factory as factory_of

    settings = load_settings()
    ensure_directories(settings)
    with factory_of(settings)() as session:
        return setup_mod.status(session)["components"]


# ---------------------------------------------------------------- 選び方（route・受付・一覧）


def test_every_music_request_goes_to_acemusic(env, monkeypatch):
    monkeypatch.setenv("SONICFORGE_ENABLE_FAKE", "0")
    monkeypatch.delenv("SONICFORGE_MUSIC_COMMAND", raising=False)
    settings = load_settings()
    with pytest.raises(WorkerError, match="setup: music"):
        route(settings, "music.generate", "auto")
    _fake_runtime(settings, "music-acemusic-rocm")
    for engine in (None, ACEMUSIC_ENGINE, "music.ace-step-1.5", "anything"):
        chosen, python, script = route(settings, "music.generate", "auto", engine)
        assert chosen == ACEMUSIC_ENGINE and script.parent.name == "acemusic", engine
        assert python.parent.parent.name == "music-acemusic-rocm"
    # 効果音・読み上げは影響を受けない。
    with pytest.raises(WorkerError):
        route(settings, "audio.sfx.generate", "auto")


def test_acestep_is_gone_from_the_tree():
    """機能ごと消した。実行環境の定義・担い手・試験の名前が残っていない。"""
    assert not (ROOT / "worker_packs/acestep").exists()
    assert not (ROOT / "runtimes/music-rocm").exists()
    for relative in ("backend/sonicforge/workers.py", "backend/sonicforge/jobs.py", "backend/sonicforge/setup.py"):
        text = _read(relative).lower()
        assert "acestep.handler" not in text and "worker_packs/acestep" not in text, relative
        assert "optimum.quanto" not in text and "_small_budget_warm" not in text, relative


def test_legacy_engine_names_are_moved_to_acemusic_not_rejected():
    """保存済みの依頼・古い呼び出し側に ACE-Step の指定が残っていても落とさない。"""
    for engine in ("music.ace-step-1.5", "ace-step", "music.ace-step"):
        request = TaskRequest(task="music.generate", input={"prompt": "x"},
                              routing={"engine": engine, "model": "acestep-v15-turbo"})
        assert request.routing.engine == ACEMUSIC_ENGINE and request.routing.model is None
    # 効果音の engine は触らない。
    sfx = TaskRequest(task="audio.sfx.generate", input={"prompt": "x"}, routing={"engine": "audio.moss-sfx"})
    assert sfx.routing.engine == "audio.moss-sfx"


def test_music_input_contract_is_unchanged_for_the_new_engine():
    """歌入りは歌詞が要る（既存の検査）。ACE Music でも同じで、1〜600 秒を受ける。"""
    base = {"task": "music.generate"}
    TaskRequest(**base, input={"prompt": "x", "duration_sec": 600})
    with pytest.raises(ValidationError, match="duration_out_of_range"):
        TaskRequest(**base, input={"prompt": "x", "duration_sec": 601})
    with pytest.raises(ValidationError, match="missing_lyrics"):
        TaskRequest(**base, input={"prompt": "x", "instrumental": False})
    request = TaskRequest(**base, input={"prompt": "x", "instrumental": False, "lyrics": "朝の光が窓を照らす"})
    assert request.input["vocal_language"] == "ja"


def test_catalog_names_acemusic_as_the_only_music_engine_with_its_attribution(env):
    from sonicforge.models_catalog import model_document

    settings = load_settings()
    ensure_directories(settings)
    with make_session_factory(settings)() as session:
        session.add(SetupComponent(id="music", state="available", detail={"runtime_id": "music-acemusic-rocm"}))
        session.commit()
        document = model_document(session, settings=settings)
    music = {item["task"]: item for item in document["tasks"]}["music.generate"]
    assert music["engine"] == ACEMUSIC_ENGINE and music["installed"] is True
    assert "engines" not in music  # 選択肢が 1 つなので選ぶ欄を出さない
    assert [m["id"] for m in music["models"]] == ["ACE-Music/ACE-Music-V1-Flash"]
    attribution = music["attribution"]
    assert attribution["text"] == "ACE Music" and attribution["url"] == "https://acemusic.ai"
    assert attribution["model_url"] == "https://huggingface.co/ACE-Music/ACE-Music-V1-Flash"


def test_capability_follows_the_music_component(env):
    from sonicforge.capabilities import capability_document

    settings = load_settings()
    ensure_directories(settings)
    with make_session_factory(settings)() as session:
        session.add(SetupComponent(id="music", state="available", detail={"runtime_id": "music-acemusic-rocm"}))
        session.commit()
        document = capability_document(session)
    assert next(i for i in document["capabilities"] if i["id"] == "music.generate")["state"] == "available"


def test_a_music_row_left_by_acestep_is_read_as_not_installed(env):
    """0.12.x までに ACE-Step を入れた機械の「music = available」は、実行環境が music-rocm のまま。
    そのまま available と数えると、画面は「作れる」と言ってジョブが落ちる。missing（入れ直し）に読み替える。"""
    from sonicforge.capabilities import capability_document

    settings = load_settings()
    ensure_directories(settings)
    with make_session_factory(settings)() as session:
        session.add(SetupComponent(id="music", state="available", detail={"runtime_id": "music-rocm", "installed": True}))
        session.commit()
        document = capability_document(session)
        assert next(i for i in document["capabilities"] if i["id"] == "music.generate")["state"] == "setup_required"
        status = {c["id"]: c for c in setup_mod.status(session)["components"]}
    assert status["music"]["state"] == "missing"


def test_purge_removes_only_the_acestep_files_and_runs_after_acemusic_is_installed(env, monkeypatch):
    monkeypatch.setattr(setup_mod, "detect_backend", lambda: "rocm")
    settings = load_settings()
    ensure_directories(settings)
    old = [
        settings.runtime_dir / "music-rocm/bin/python",
        settings.runtime_dir / ".music-rocm.previous/x",
        settings.models_dir / "ace-step/acestep-v15-turbo/w.bin",
        settings.cache_dir / "ace-step/note",
    ]
    keep = [settings.models_dir / "gpt-sovits/keep", settings.runtime_dir / "speech-rocm/bin/python"]
    for path in [*old, *keep]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 10)
    dry = setup_mod.purge_legacy_music(settings, dry_run=True)
    assert len(dry) == 4 and all(Path(item["path"]).exists() for item in dry)
    assert sum(item["bytes"] for item in dry) == 40
    # 新しい音楽の入れ方が失敗したときは、古いものを消さない。
    async def boom(_settings, _spec):
        raise setup_mod.SetupError("boom")

    monkeypatch.setattr(setup_mod, "_build_runtime", boom)
    with make_session_factory(settings)() as session, pytest.raises(setup_mod.SetupError):
        asyncio.run(setup_mod.apply(settings, session, "music", accepted_terms=[setup_mod.ACEMUSIC_LICENSE_ID]))
    assert all(path.exists() for path in old)
    # 入れ終わったら消す。
    monkeypatch.undo()
    monkeypatch.setattr(setup_mod, "detect_backend", lambda: "rocm")
    with make_session_factory(settings)() as session:
        asyncio.run(setup_mod.apply(settings, session, "music", accepted_terms=[setup_mod.ACEMUSIC_LICENSE_ID]))
    assert not any(path.exists() for path in old)
    assert all(path.exists() for path in keep)


# ---------------------------------------------------------------- GPU の貸し借り


def test_resource_estimate_borrows_the_startup_peak_exclusively(env):
    from sonicforge.events import EventBus
    from sonicforge.jobs import ACEMUSIC_PEAK_BYTES, JobManager

    settings = load_settings()
    ensure_directories(settings)
    manager = JobManager(settings, make_session_factory(settings), EventBus())
    chosen = manager._resource_estimate({"task": "music.generate", "routing": {}}, "j")
    # 実測 2026-12-12: 起動中 27.8 GiB・生成中 16.4 GiB。起動の山を借りる。
    assert ACEMUSIC_PEAK_BYTES == 28 * 1024**3
    assert chosen["vram"]["execution_peak_bytes"] == ACEMUSIC_PEAK_BYTES
    assert chosen["compute_mode"] == "exclusive-preferred"
    assert chosen["residency_key"] == "sonicforge:acemusic"
    assert chosen["vram"]["minimum_bytes"] == ACEMUSIC_PEAK_BYTES  # 下限＝山（小さい枠へは落ちない。下限を言わないと常駐の小さな部品だけで永遠に待つ・2026-12-12 本番）
    legacy = manager._resource_estimate({"task": "music.generate", "routing": {"engine": "music.ace-step-1.5"}}, "j")
    assert legacy["vram"]["execution_peak_bytes"] == ACEMUSIC_PEAK_BYTES  # 古い指定でも ACE-Step の 20 GiB ではない

def test_acemusic_is_held_warm_reported_and_released_on_request():
    """温まった service は VRAM を握る。ホストの「退いてくれ」で降ろせ、残量の申告に載る。"""
    assert ACEMUSIC_ENGINE in workers._WARM_ENGINES
    assert workers._ENGINE_VRAM_ESTIMATE[ACEMUSIC_ENGINE] >= 16 * 1024**3

    class Proc:
        returncode = 0
        pid = -1
        stdin = None

    key = (ACEMUSIC_ENGINE, ("x",), "{}")
    workers._warm[key] = Proc()
    workers._warm_used_at[key] = time.monotonic()
    try:
        assert workers.held_engines()[ACEMUSIC_ENGINE] == workers._ENGINE_VRAM_ESTIMATE[ACEMUSIC_ENGINE]
        # 走っている最中は降ろさない。
        workers._warm_busy.add(key)
        assert asyncio.run(workers.release_idle_now()) == ([], 0)
        workers._warm_busy.discard(key)
        engines, freed = asyncio.run(workers.release_idle_now())
        assert engines == [ACEMUSIC_ENGINE] and freed >= 16 * 1024**3
        assert key not in workers._warm
    finally:
        workers._warm.pop(key, None)
        workers._warm_used_at.pop(key, None)
        workers._warm_busy.discard(key)


def test_worker_environment_keeps_the_service_inside_sonicforge(env):
    settings = load_settings()
    value = workers._worker_environment(settings, ACEMUSIC_ENGINE)
    home = settings.cache_dir / "acemusic"
    assert value["SONICFORGE_ACEMUSIC_HOME"] == str(home)
    assert value["XDG_CONFIG_HOME"].startswith(str(home)) and value["XDG_DATA_HOME"].startswith(str(home))
    assert value["SONICFORGE_ACEMUSIC_MODELS"] == str(settings.models_dir / "acemusic")
    assert value["HF_HUB_OFFLINE"] == "1"
    # 他の engine には渡さない。
    assert "SONICFORGE_ACEMUSIC_HOME" not in workers._worker_environment(settings, "music.ace-step-1.5")


# ---------------------------------------------------------------- 担い手: 依頼の組み立て


def test_vocal_request_passes_lyrics_duration_seed_and_bpm():
    worker = _load_worker()
    body = worker.build_session_body({
        "seed": 7,
        "input": {"prompt": "J-pop, bright female vocal", "instrumental": False,
                  "lyrics": "[verse]\n朝の光が窓を照らす", "duration_sec": 30, "bpm": 120},
    })
    assert body["lyrics"] == "[verse]\n朝の光が窓を照らす"
    assert body["caption"] == "J-pop, bright female vocal"
    assert body["duration"] == 30.0 and body["seed"] == 7 and body["bpm"] == 120


def test_instrumental_request_sends_no_lyrics_and_says_so():
    worker = _load_worker()
    body = worker.build_session_body({"input": {"prompt": "Warm jazz piano", "duration_sec": 45}})
    assert body["lyrics"] == "" and body["caption"].endswith("instrumental") and body["duration"] == 45.0
    assert "seed" not in body and "bpm" not in body
    # 楽器だけなのに歌詞が来ても渡さない（歌い出さない）。
    body = worker.build_session_body({"input": {"prompt": "x instrumental", "instrumental": True, "lyrics": "la la"}})
    assert body["lyrics"] == "" and body["caption"] == "x instrumental"


def test_vocal_request_without_lyrics_is_refused_not_silently_instrumental():
    worker = _load_worker()
    with pytest.raises(ValueError, match="missing_lyrics"):
        worker.build_session_body({"input": {"prompt": "x", "instrumental": False}})
    with pytest.raises(ValueError, match="prompt_too_long"):
        worker.build_session_body({"input": {"prompt": "x" * 3000, "instrumental": False, "lyrics": "y" * 1500}})
    with pytest.raises(ValueError, match="prompt"):
        worker.build_session_body({"input": {}})


def _silent_wav(path: Path, seconds: float = 0.2, rate: int = 48000) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(3)  # 24 bit。ACE Music の出力と同じ。
        out.setframerate(rate)
        out.writeframes(b"\x00" * 6 * int(rate * seconds))


def test_wav_gets_an_ai_generated_mark_without_touching_the_audio(tmp_path):
    worker = _load_worker()
    path = tmp_path / "a.wav"
    _silent_wav(path)
    before = path.read_bytes()
    assert worker.tag_ai_generated(path) is True
    after = path.read_bytes()
    assert b"AI-generated" in after and b"ICMT" in after and b"https://acemusic.ai" in after
    assert after.startswith(b"RIFF") and int.from_bytes(after[4:8], "little") == len(after) - 8
    with wave.open(str(path), "rb") as reader:  # 標準の読み手がそのまま読める
        assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (2, 3, 48000)
        assert reader.getnframes() == 9600
    # 音のデータ（先頭から data チャンクの終わりまで）は変わらない。
    assert after[8:len(before)] == before[8:]
    other = tmp_path / "b.bin"
    other.write_bytes(b"not a wav at all")
    assert worker.tag_ai_generated(other) is False


# ---------------------------------------------------------------- 担い手: service の起動・停止（偽の service）

FAKE_SERVICE = textwrap.dedent('''
    import json, sys, threading, time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    port, record = int(sys.argv[1]), sys.argv[2]
    songs = {}

    def note(kind, value):
        with open(record, "a", encoding="utf-8") as out:
            out.write(json.dumps({"kind": kind, "value": value}, ensure_ascii=False) + "\\n")

    wav = open(sys.argv[3], "rb").read()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/api/identity":
                return self.reply(200, {"service": "acemusic", "version": "0.1.0"})
            if "/events" in self.path:
                return self.reply(200, {"events": [
                    {"seq": 1, "event": "metadata", "metadata": {"bpm": 118, "language": "ja", "duration": 30}},
                    {"seq": 2, "event": "audio", "start": 0, "end": 1440000, "sample_rate": 48000},
                ], "status": "complete"})
            if self.path.endswith("/wav"):
                return self.reply(200, wav, "audio/wav")
            self.reply(404, {"error": "unknown"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/api/sessions":
                note("session", body)
                return self.reply(200, {"id": "a" * 32, "status": "running", "options": {"seed": body.get("seed", 99)}})
            if self.path == "/api/library":
                note("library", body)
                return self.reply(200, {})
            if self.path == "/api/shutdown":
                note("shutdown", {})
                self.reply(202, {"shutting_down": True})
                threading.Thread(target=lambda: (time.sleep(0.3), server.shutdown()), daemon=True).start()
                return
            self.reply(404, {"error": "unknown"})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.serve_forever()
''')

FAKE_BINARY = textwrap.dedent('''
    #!{python}
    import json, os, subprocess, sys, time, socket
    args = sys.argv[1:]
    record = {record!r}
    with open(record, "a", encoding="utf-8") as out:
        out.write(json.dumps({{"kind": "argv", "value": args, "python": os.environ.get("ACEMUSIC_PYTHON"),
                              "host": os.environ.get("ACEMUSIC_HOST"), "xdg": os.environ.get("XDG_CONFIG_HOME")}}) + "\\n")
    if args[:2] == ["service", "start"]:
        port = int(args[args.index("--port") + 1])
        subprocess.Popen([{python!r}, {server!r}, str(port), record, {wav!r}], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        print(json.dumps({{"running": True, "host": f"http://127.0.0.1:{{port}}"}}))
    elif args[:2] == ["service", "stop"]:
        print(json.dumps({{"running": False}}))
    else:
        print("acemusic 0.1.0")
''').lstrip()


@pytest.fixture
def fake_service(tmp_path):
    home = tmp_path / "home"
    models = tmp_path / "models"
    (models / "lm").mkdir(parents=True)
    record = tmp_path / "record.jsonl"
    wav = tmp_path / "service.wav"
    _silent_wav(wav, 1.0)
    server = tmp_path / "fake_server.py"
    server.write_text(FAKE_SERVICE, encoding="utf-8")
    binary = tmp_path / "bin/acemusic"
    binary.parent.mkdir()
    binary.write_text(
        FAKE_BINARY.format(python=sys.executable, record=str(record), server=str(server), wav=str(wav)),
        encoding="utf-8",
    )
    binary.chmod(0o755)
    environment = {
        **os.environ,
        "SONICFORGE_ACEMUSIC_HOME": str(home),
        "SONICFORGE_ACEMUSIC_MODELS": str(models),
        "SONICFORGE_ACEMUSIC_BIN": str(binary),
        "XDG_CONFIG_HOME": str(home / "xdg-config"),
    }
    spawned: list[subprocess.Popen] = []

    def records() -> list[dict]:
        if not record.is_file():
            return []
        return [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines() if line]

    def start(extra: dict | None = None) -> subprocess.Popen:
        proc = subprocess.Popen(
            [sys.executable, str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**environment, **(extra or {})}, text=True, start_new_session=True,
        )
        spawned.append(proc)
        return proc

    yield type("Fake", (), {"start": staticmethod(start), "records": staticmethod(records), "home": home})
    # 後始末: 偽の service が残っていれば落とす。
    for line in records():
        if line["kind"] == "argv" and line["value"][:2] == ["service", "start"]:
            port = int(line["value"][line["value"].index("--port") + 1])
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    pass
            except OSError:
                continue
            import urllib.request
            try:
                urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/shutdown", data=b"{}"), timeout=2)
            except Exception:  # noqa: BLE001
                pass
    for proc in spawned:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def _ask(proc: subprocess.Popen, request: dict, work: Path) -> tuple[list[dict], dict]:
    proc.stdin.write(json.dumps({"request": request, "work_dir": str(work)}) + "\n")
    proc.stdin.flush()
    events = []
    while True:
        line = proc.stdout.readline()
        assert line, "worker closed stdout: " + (proc.stderr.read() if proc.poll() is not None else "")
        event = json.loads(line)
        events.append(event)
        if event["type"] in {"result", "error"}:
            return events, event


def _port_of(records: list[dict]) -> int:
    starts = [r for r in records if r["kind"] == "argv" and r["value"][:2] == ["service", "start"]]
    return int(starts[-1]["value"][starts[-1]["value"].index("--port") + 1])


def _refuses(port: int, wait: float = 20.0) -> bool:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                time.sleep(0.2)
        except OSError:
            return True
    return False


def test_worker_starts_the_service_once_sends_the_request_and_stops_on_eof(fake_service, tmp_path):
    proc = fake_service.start()
    request = {
        "task": "music.generate", "seed": 42,
        "input": {"prompt": "J-pop", "instrumental": False, "lyrics": "[verse]\n朝の光", "duration_sec": 30, "bpm": 100},
    }
    events, final = _ask(proc, request, tmp_path / "w1")
    assert final["type"] == "result", final
    assert final["engine_id"] == ACEMUSIC_ENGINE and final["model_id"] == "ACE-Music/ACE-Music-V1-Flash"
    assert final["model_license_id"] == "acemusic-v1-flash-community-license"
    out = Path(final["output_path"])
    assert out.parent == tmp_path / "w1" and b"AI-generated" in out.read_bytes()
    payload = final["payload"]
    assert payload["ai_generated"] is True and payload["service_started"] is True
    assert payload["attribution"]["url"] == "https://acemusic.ai" and payload["seed"] == 42
    assert payload["has_lyrics"] is True and payload["vocal_language"] == "ja"
    records = fake_service.records()
    argv = next(r for r in records if r["kind"] == "argv" and r["value"][:2] == ["service", "start"])
    assert argv["python"] == sys.executable  # worker 自身の venv の Python を service に使わせる
    assert "--models" in argv["value"] and "--out" in argv["value"] and "--json" in argv["value"]
    assert argv["host"].startswith("http://127.0.0.1:")
    sent = next(r["value"] for r in records if r["kind"] == "session")
    assert sent == {"caption": "J-pop", "lyrics": "[verse]\n朝の光", "duration": 30.0, "seed": 42, "bpm": 100}
    assert any(r["kind"] == "library" and r["value"]["action"] == "delete_song" for r in records)

    # 2 本目は起動し直さない（温まったまま）。楽器だけは歌詞を空で渡す。
    events, final = _ask(proc, {"task": "music.generate", "input": {"prompt": "piano", "duration_sec": 30}}, tmp_path / "w2")
    assert final["type"] == "result" and final["payload"]["service_started"] is False
    records = fake_service.records()
    assert len([r for r in records if r["kind"] == "argv" and r["value"][:2] == ["service", "start"]]) == 1
    second = [r["value"] for r in records if r["kind"] == "session"][1]
    assert second["lyrics"] == "" and second["caption"] == "piano, instrumental" and "seed" not in second

    # 親が stdin を閉じる（降ろす）と、service を止めてから終わる。
    port = _port_of(records)
    proc.stdin.close()
    assert proc.wait(timeout=30) == 0
    assert _refuses(port), "service が残っている"
    assert any(r["kind"] == "shutdown" for r in fake_service.records())


def test_worker_stops_the_service_when_unused(fake_service, tmp_path):
    """使わない時間が続いたら、親が先に降ろさなくても worker 自身が service を止めて GPU を返す。"""
    proc = fake_service.start({"SONICFORGE_ACEMUSIC_IDLE_SEC": "1.5"})
    _events, final = _ask(proc, {"task": "music.generate", "input": {"prompt": "piano", "duration_sec": 30}}, tmp_path / "w")
    assert final["type"] == "result"
    port = _port_of(fake_service.records())
    started = time.monotonic()
    assert proc.wait(timeout=30) == 0  # stdin は開いたまま。遊休で自分から終わる。
    assert time.monotonic() - started < 25
    assert _refuses(port), "遊休で止まっていない"


def test_worker_stops_the_service_on_sigterm(fake_service, tmp_path):
    proc = fake_service.start()
    _ask(proc, {"task": "music.generate", "input": {"prompt": "piano", "duration_sec": 30}}, tmp_path / "w")
    port = _port_of(fake_service.records())
    os.killpg(proc.pid, signal.SIGTERM)  # 親の _terminate と同じ送り方
    proc.wait(timeout=30)
    assert _refuses(port), "SIGTERM で service が残った"


def test_worker_reports_a_missing_runtime_instead_of_hanging(fake_service, tmp_path):
    proc = fake_service.start({"SONICFORGE_ACEMUSIC_BIN": str(tmp_path / "nope")})
    _events, final = _ask(proc, {"task": "music.generate", "input": {"prompt": "x", "duration_sec": 30}}, tmp_path / "w")
    assert final["type"] == "error" and "setup: music" in final["message"]
    proc.stdin.close()
    proc.wait(timeout=30)


# ---------------------------------------------------------------- 出所のリンク（画面・help・version・文書）


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def test_the_music_screen_links_acemusic_when_it_is_chosen():
    """ライセンス第 3 節: 使う画面に "ACE Music" を https://acemusic.ai へのリンクで、常に見える形で出す。"""
    constants = _read("frontend/src/constants.ts")
    forms = _read("frontend/src/forms.tsx")
    messages = _read("frontend/src/messages.ts")
    built = _read("frontend/app.js")
    assert 'ACEMUSIC_SITE = "https://acemusic.ai"' in constants
    assert 'ACEMUSIC_MODEL_URL = "https://huggingface.co/ACE-Music/ACE-Music-V1-Flash"' in constants
    assert '<a href={ACEMUSIC_SITE}' in forms and ">ACE Music</a>" in forms
    # 音楽の画面に常に出る（唯一の engine）。ホバーだけにしない（title 属性・CSS の hover に頼らない）。
    assert "<AceMusicCredit />" in forms
    assert "hover" not in forms.split("export function AceMusicCredit")[1].split("export function MusicForm")[0]
    # engine を選ぶ欄は無い（選択肢が 1 つ）。ACE-Step への言及も残さない。
    assert "music.engine" not in forms and "ACE_STEP_ENGINE" not in forms and "ACEMUSIC_ENGINE" not in forms
    assert "ACE-Step" not in constants + forms + messages
    # 設定画面（credits の役）にも常に出る。
    assert "credit.settings" in _read("frontend/src/views.tsx")
    # 日英の文言が両方にある。
    for key in ("credit.acemusic.lead", "credit.acemusic.tail", "credit.acemusic.model", "credit.settings",
                "setup.termsAceMusic", "component.music",
                "model.ACE-Music/ACE-Music-V1-Flash"):
        assert messages.count(f'"{key}"') == 2, key
    # 組み立て済みの画面に入っている（app.js をビルドし忘れていない）。
    assert "https://acemusic.ai" in built and "ACE-Step" not in built


def test_help_and_version_name_acemusic_and_its_address(capsys):
    from sonicforge import __main__ as cli

    for argv in (["--version"], ["--help"]):
        old = sys.argv
        sys.argv = ["sonic-forge", *argv]
        try:
            with pytest.raises(SystemExit):
                cli.main()
        finally:
            sys.argv = old
        text = capsys.readouterr().out
        assert "ACE Music" in text and "https://acemusic.ai" in text, argv


def test_documents_carry_the_attribution_and_the_terms():
    for relative in ("README.md", "docs/21-ace-music.md", "CHANGELOG.md"):
        text = _read(relative)
        assert "ACE Music" in text and "https://acemusic.ai" in text, relative
    doc = _read("docs/21-ace-music.md")
    for needle in ("Community License", "huggingface.co/ACE-Music/ACE-Music-V1-Flash", "学習"):
        assert needle in doc, needle
    schema = _read("schemas/generate-request.json")
    assert "ACE Music v1 Flash" in schema and "acemusic.ai" in schema and "ace-step-1.5\"" not in schema.replace("music.ace-step-1.5 は", "")


def test_code_and_addon_versions_agree():
    """コードの版と addon.json の版がそろう（版を上げるたびに数字を書き換えなくてよいように、決め打ちしない）。"""
    from sonicforge import __version__

    assert json.loads(_read("addon.json"))["version"] == __version__


# ---------------------------------------------------------------- 実機（既定では飛ばす）


@pytest.mark.skipif(
    os.environ.get("SONICFORGE_ACEMUSIC_REAL") != "1",
    reason="実際の GPU と重みを使う。SONICFORGE_ACEMUSIC_REAL=1 と SONICFORGE_ACEMUSIC_* の場所の指定で走らせる",
)
def test_real_gpu_makes_a_short_song_and_releases_the_gpu(tmp_path):
    binary = Path(os.environ["SONICFORGE_ACEMUSIC_BIN"])
    python = Path(os.environ["SONICFORGE_ACEMUSIC_PYTHON"])
    models = Path(os.environ["SONICFORGE_ACEMUSIC_MODELS"])
    home = tmp_path / "home"
    environment = {
        **os.environ,
        "SONICFORGE_ACEMUSIC_HOME": str(home), "SONICFORGE_ACEMUSIC_MODELS": str(models),
        "SONICFORGE_ACEMUSIC_BIN": str(binary), "XDG_CONFIG_HOME": str(home / "xdg-config"),
        "XDG_DATA_HOME": str(home / "xdg-data"),
    }
    proc = subprocess.Popen([str(python), str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=environment, text=True, start_new_session=True)
    try:
        _events, final = _ask(proc, {"task": "music.generate", "seed": 1,
                                     "input": {"prompt": "Warm jazz piano", "duration_sec": 20}}, tmp_path / "w")
        assert final["type"] == "result", final
        with wave.open(final["output_path"], "rb") as reader:
            assert reader.getframerate() == 48000 and reader.getnchannels() == 2
            assert 15 <= reader.getnframes() / 48000 <= 25
    finally:
        proc.stdin.close()
        proc.wait(timeout=120)


def test_service_does_not_inherit_the_pytorch_allocator_setting(monkeypatch):
    """目的: SonicForge の service の unit が音声のために入れる PyTorch の割り当ての設定（expandable_segments）を、ACE Music の service へ渡さない。
    根拠: 2026-12-12 本番。渡すと vLLM（ROCm）の言語モデルが温めで壊れた出力を返し「The language model did not close the plan」で起動に失敗した。外すと同じ環境・重みで通った。"""
    worker = _load_worker()
    for key in ("PYTORCH_ALLOC_CONF", "PYTORCH_HIP_ALLOC_CONF", "PYTORCH_CUDA_ALLOC_CONF"):
        monkeypatch.setenv(key, "expandable_segments:True")
    monkeypatch.setenv("SOME_OTHER", "kept")
    env = worker._service_env(23765)
    assert not any(k in env for k in ("PYTORCH_ALLOC_CONF", "PYTORCH_HIP_ALLOC_CONF", "PYTORCH_CUDA_ALLOC_CONF"))
    assert env["SOME_OTHER"] == "kept" and env["ACEMUSIC_HOST"] == "http://127.0.0.1:23765"
