"""ACE Music v1 Flash の担い手。

上流の `acemusic` が持つ常駐の service（Rust）を、頼まれたときだけ起こして HTTP で曲を作らせ、
使われない時間が続いたら止めて GPU を返す。モデルは service が Python の別 process で持つので、
この worker は標準ライブラリだけで書く（runtime の Python 3.14 で動く）。

通信は他の worker と同じ JSON-lines（stdin に要求、stdout に progress / result / error）。
常駐の worker なので stdin を開いたまま次の要求を待つ。EOF・SIGTERM・遊休の時間切れで
service を止めてから終わる。

ライセンス（ACE Music v1 Flash Community License）:
  - 画面・help・文書に "ACE Music"（https://acemusic.ai）を出す。これは SonicForge の画面と文書の側。
  - 出力で他のモデルを学習しない。
  - 出力に AI 生成であることを記す（勧め）。WAV の INFO チャンク（ICMT）へ書く。
"""

from __future__ import annotations

import json
import os
import select
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ENGINE_ID = "music.acemusic-v1-flash"
ENGINE_VERSION = "0.1.0"
MODEL_ID = "ACE-Music/ACE-Music-V1-Flash"
LICENSE_ID = "acemusic-v1-flash-community-license"
SITE_URL = "https://acemusic.ai"
MODEL_URL = "https://huggingface.co/ACE-Music/ACE-Music-V1-Flash"
AI_GENERATED_COMMENT = (
    "AI-generated music. Made with ACE Music v1 Flash (https://acemusic.ai), "
    "ACE Music v1 Flash Community License."
)
SOFTWARE_TAG = "SonicForge / ACE Music v1 Flash"

# 説明と歌詞を合わせて 4096 文字まで（上流の制限）。
MAX_PROMPT_CHARS = 4096
# service の起動（モデルを載せて温める）。実測 約 135 秒。遅い機械のために長めに待つ。
START_TIMEOUT_SEC = float(os.environ.get("SONICFORGE_ACEMUSIC_START_TIMEOUT_SEC", "900"))
# 1 曲の上限。600 秒の曲でも実時間より速く作れるが、余裕を見る。
SONG_TIMEOUT_SEC = float(os.environ.get("SONICFORGE_ACEMUSIC_SONG_TIMEOUT_SEC", "1800"))
# 要求が来ない時間がこれを超えたら service を止めて終わる。親（SonicForge）の遊休の掃除
# （WARM_IDLE_SEC、既定 180 秒）が先に降ろすが、親が先に死んだ場合の保険。
IDLE_SEC = float(os.environ.get("SONICFORGE_ACEMUSIC_IDLE_SEC", "300"))
SAMPLE_RATE = 48000

_service_port: int | None = None
_state_path: Path | None = None


def _emit(event: dict) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


def _progress(value: float, message: str) -> None:
    _emit({"type": "progress", "progress": round(value, 3), "message": message})


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- 要求 → service への頼み


def build_session_body(request: dict) -> dict:
    """SonicForge の要求（input・seed）から、service の POST /api/sessions の本文を作る。

    - 歌ありは歌詞を必ず渡す（歌詞が空のまま歌を頼んでも歌わない。受付でも断っているが、
      ここでも黙って伴奏だけを返さない）。
    - 楽器だけは歌詞を空にする。上流は空の歌詞（タグだけも同じ）を [Instrumental] として扱う。
      説明にも instrumental と添える（説明に書いた声の指定が歌わせてしまうのを防ぐ）。
    - 長さ（秒）・seed・bpm は値としてそのまま渡す（説明の文ではなく、plan へ直に書かれる）。
    """
    inp = request.get("input") or {}
    caption = str(inp.get("prompt") or inp.get("description") or "").strip()
    if not caption:
        raise ValueError("music generation requires input.prompt or input.description")
    instrumental = inp.get("instrumental", True) is not False
    lyrics = "" if instrumental else str(inp.get("lyrics") or "").strip()
    if not instrumental and not lyrics:
        raise ValueError(
            "missing_lyrics: vocal music requires input.lyrics; "
            "instrumental=false alone produces an instrumental track"
        )
    if instrumental and "instrumental" not in caption.lower():
        caption = f"{caption}, instrumental"
    if len(caption) + len(lyrics) > MAX_PROMPT_CHARS:
        raise ValueError(
            f"prompt_too_long: description and lyrics together may be at most {MAX_PROMPT_CHARS} "
            f"characters (got {len(caption) + len(lyrics)})"
        )
    body: dict = {"caption": caption, "lyrics": lyrics}
    duration = inp.get("duration_sec")
    body["duration"] = float(duration if duration is not None else 30)
    seed = request.get("seed")
    if seed is not None:
        body["seed"] = int(seed)
    bpm = inp.get("bpm")
    if bpm:
        body["bpm"] = int(bpm)
    return body


# ---------------------------------------------------------------- WAV へ「AI 生成」の印


def tag_ai_generated(path: Path, comment: str = AI_GENERATED_COMMENT, software: str = SOFTWARE_TAG) -> bool:
    """WAV の末尾へ LIST/INFO チャンク（ICMT・ISFT）を足す。音のデータは触らない。

    ライセンスの勧め（生成した音声に AI 生成と分かる印を付ける）。標準ライブラリだけで、
    デコードし直さずに追記する。RIFF/WAVE でなければ何もしない（False）。
    """
    data = path.read_bytes()
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return False

    def field(tag: bytes, text: str) -> bytes:
        value = text.encode("utf-8") + b"\x00"
        if len(value) % 2:
            value += b"\x00"
        return tag + struct.pack("<I", len(value)) + value

    info = b"INFO" + field(b"ICMT", comment) + field(b"ISFT", software)
    chunk = b"LIST" + struct.pack("<I", len(info)) + info
    # RIFF の大きさは「先頭 8 バイトを除いた全体」。ストリーム書き出しで 0xFFFFFFFF が入っていたら、
    # 実際の大きさへ直す。
    body = data[8:]
    new = b"RIFF" + struct.pack("<I", len(body) + len(chunk)) + body + chunk
    temporary = path.with_name(path.name + ".tagged")
    temporary.write_bytes(new)
    temporary.replace(path)
    return True


# ---------------------------------------------------------------- service


def _opener() -> urllib.request.OpenerDirector:
    # loopback へは環境のプロキシを通さない。
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _call(port: int, path: str, body: dict | None = None, *, timeout: float = 30.0, raw: bool = False):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with _opener().open(req, timeout=timeout) as reply:
            payload = reply.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise RuntimeError(f"ACE Music service {path} answered {exc.code}: {detail}") from None
    return payload if raw else (json.loads(payload) if payload else {})


def _identity_ok(port: int) -> bool:
    try:
        reply = _call(port, "/api/identity", timeout=3.0)
    except Exception:  # noqa: BLE001 - 答えなければ居ない
        return False
    return reply.get("service") == "acemusic"


def _port_refuses(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0):
            return False
    except OSError:
        return True


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _paths() -> dict[str, Path]:
    home = Path(os.environ.get("SONICFORGE_ACEMUSIC_HOME") or Path.home() / ".cache" / "sonicforge-acemusic")
    models = Path(os.environ.get("SONICFORGE_ACEMUSIC_MODELS") or home / "models")
    binary = Path(os.environ.get("SONICFORGE_ACEMUSIC_BIN") or Path(sys.executable).parent / "acemusic")
    return {
        "home": home,
        "models": models,
        "songs": home / "songs",
        "state": home / "service.json",
        "binary": binary,
    }


# PyTorch の割り当ての設定（SonicForge の service の unit が音声のために expandable_segments:True を入れる）を、
# ACE Music の service へは渡さない。渡すと vLLM（ROCm）の言語モデルが温めの生成で壊れた出力を返し、
# 「The language model did not close the plan」で起動に失敗する（2026-12-12 本番で再現。外すと同じ環境で通る）。
_DROPPED_ENV = ("PYTORCH_ALLOC_CONF", "PYTORCH_HIP_ALLOC_CONF", "PYTORCH_CUDA_ALLOC_CONF")


def _service_env(port: int) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _DROPPED_ENV}
    env["ACEMUSIC_PYTHON"] = sys.executable
    env["ACEMUSIC_HOST"] = f"http://127.0.0.1:{port}"
    return env


def _write_state(path: Path, port: int, state: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"port": port, "state": state, "worker_pid": os.getpid()}), encoding="utf-8")


def _read_state(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def ensure_service() -> tuple[int, bool, float]:
    """service を使える状態にする。(port, 今回起こしたか, 起動にかけた秒) を返す。"""
    global _service_port
    paths = _paths()
    global _state_path
    _state_path = paths["state"]
    if _service_port is not None and _identity_ok(_service_port):
        return _service_port, False, 0.0
    state = _read_state(paths["state"])
    old = state.get("port")
    if isinstance(old, int):
        if state.get("state") == "stopping":
            # 前の worker が止めている最中。VRAM が空くまで待つ（重ねて起こすと載り切らない）。
            deadline = time.monotonic() + 90
            while not _port_refuses(old) and time.monotonic() < deadline:
                time.sleep(1.0)
        elif _identity_ok(old):
            # 前の worker が落ちて残った service。モデルは載っているので、そのまま引き継ぐ。
            _service_port = old
            _write_state(paths["state"], old, "running")
            return old, False, 0.0
    if not paths["binary"].is_file():
        raise RuntimeError(f"the acemusic program is missing: {paths['binary']} (setup: music)")
    if not (paths["models"] / "lm").is_dir():
        raise RuntimeError(f"ACE Music models are missing: {paths['models']} (setup: music)")
    for sub in ("songs", "xdg-config", "xdg-data"):
        (paths["home"] / sub).mkdir(parents=True, exist_ok=True)
    port = _free_port()
    started = time.monotonic()
    _progress(0.03, "Starting ACE Music (loading the models, about 2 minutes)")
    command = [
        str(paths["binary"]), "service", "start",
        "--models", str(paths["models"]),
        "--out", str(paths["songs"]),
        "--port", str(port),
        "--json",
    ]
    # 起動より先に state を書く。起動の途中で worker が殺されても、次の worker が引き継ぐか止められる。
    _write_state(paths["state"], port, "starting")
    proc = subprocess.Popen(  # noqa: S603 - argv は固定
        command, env=_service_env(port), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    deadline = started + START_TIMEOUT_SEC
    while True:
        try:
            out, err = proc.communicate(timeout=5)
            break
        except subprocess.TimeoutExpired:
            elapsed = time.monotonic() - started
            _progress(min(0.2, 0.03 + elapsed / 900), f"Loading ACE Music ({int(elapsed)} s)")
            if time.monotonic() > deadline:
                proc.kill()
                proc.communicate()
                stop_service(port)
                raise RuntimeError(f"ACE Music service did not become ready in {int(START_TIMEOUT_SEC)} s")
    if proc.returncode != 0 or not _identity_ok(port):
        stop_service(port)
        tail = (err or out or "").strip()[-1500:]
        raise RuntimeError(f"ACE Music service failed to start (exit {proc.returncode}): {tail}")
    _service_port = port
    _write_state(paths["state"], port, "running")
    return port, True, round(time.monotonic() - started, 1)


def stop_service(port: int | None = None) -> None:
    """service を止める（モデルを降ろして GPU を返す）。止めたと確かめるまで待つ。

    POST /api/shutdown は 202 を返してから後始末をする（最大 30 秒）。ポートが拒否し始めるのが
    止まった印。待ちきれないとき・応答が無いときは実行ファイルの `service stop` に任せる。
    """
    global _service_port
    port = port or _service_port
    if port is None:
        state = _read_state(_paths()["state"])
        port = state.get("port") if isinstance(state.get("port"), int) else None
    if port is None:
        return
    paths = _paths()
    _write_state(paths["state"], port, "stopping")
    try:
        _call(port, "/api/shutdown", {}, timeout=5.0)
    except Exception:  # noqa: BLE001 - 既に居ないか、応答が無い。下の確認と実行ファイルに任せる
        pass
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if _port_refuses(port):
            break
        time.sleep(0.5)
    else:
        try:
            subprocess.run(  # noqa: S603
                [str(paths["binary"]), "service", "stop", "--quiet"],
                env=_service_env(port), timeout=60, capture_output=True, check=False,
            )
        except Exception:  # noqa: BLE001
            pass
    if _port_refuses(port):
        try:
            paths["state"].unlink()
        except OSError:
            pass
    _service_port = None


# ---------------------------------------------------------------- 曲を作る


def generate(request: dict, work: Path) -> dict:
    body = build_session_body(request)
    port, started, startup_sec = ensure_service()
    _progress(0.22, "Generating music")
    session = _call(port, "/api/sessions", body, timeout=60.0)
    song_id = session["id"]
    plan: dict = {}
    seen = 0
    audio_end = 0
    seed = (session.get("options") or {}).get("seed", body.get("seed"))
    target_samples = max(1.0, body["duration"] * SAMPLE_RATE)
    began = time.monotonic()
    status = session.get("status", "running")
    while True:
        page = _call(port, f"/api/sessions/{song_id}/events?since={seen}", timeout=30.0)
        for event in page.get("events", []):
            seen = max(seen, int(event.get("seq", seen)))
            kind = event.get("event")
            if kind == "metadata":
                plan = event.get("metadata") or plan
            elif kind == "audio":
                audio_end = max(audio_end, int(event.get("end", 0)))
            elif kind == "error":
                raise RuntimeError(f"ACE Music failed: {str(event.get('message'))[:800]}")
        status = page.get("status", status)
        if status in ("complete", "stopped", "failed", "paused"):
            break
        if time.monotonic() - began > SONG_TIMEOUT_SEC:
            _call(port, f"/api/sessions/{song_id}/stop", {}, timeout=10.0)
            raise RuntimeError(f"ACE Music did not finish within {int(SONG_TIMEOUT_SEC)} s")
        _progress(0.25 + 0.65 * min(1.0, audio_end / target_samples), "Generating music")
        time.sleep(1.0)
    if status != "complete":
        raise RuntimeError(f"ACE Music ended with status {status}")
    generation_sec = round(time.monotonic() - began, 1)
    _progress(0.93, "Saving the audio")
    audio = _call(port, f"/api/sessions/{song_id}/wav", timeout=120.0, raw=True)
    out = work / "output.wav"
    out.write_bytes(audio)
    tagged = tag_ai_generated(out)
    try:
        # 取り出したら service の library から消す（曲が溜まり続けない）。
        _call(port, "/api/library", {"action": "delete_song", "id": song_id}, timeout=30.0)
    except Exception:  # noqa: BLE001 - 消せなくても曲は作れている
        _log("could not delete the song from the ACE Music library")
    return {
        "output": out, "plan": plan, "seed": seed, "song_id": song_id, "tagged": tagged,
        "service_started": started, "startup_sec": startup_sec, "generation_sec": generation_sec,
        "body": body,
    }


def handle(payload: dict) -> None:
    request = payload["request"]
    work = Path(payload["work_dir"])
    work.mkdir(parents=True, exist_ok=True)
    _progress(0.02, "Preparing ACE Music")
    result = generate(request, work)
    body = result["body"]
    granted = request.get("_internal_granted_vram_bytes")
    _emit({
        "type": "result",
        "engine_id": ENGINE_ID,
        "engine_version": ENGINE_VERSION,
        "model_id": MODEL_ID,
        "model_license_id": LICENSE_ID,
        "output_path": str(result["output"]),
        "payload": {
            "bpm": body.get("bpm") or (result["plan"] or {}).get("bpm"),
            "duration_requested": body["duration"],
            "has_lyrics": bool(body["lyrics"]),
            "vocal_language": (result["plan"] or {}).get("language"),
            "seed": result["seed"],
            "plan": result["plan"],
            # 来歴・ライセンス（第 3 節の出所と、AI 生成の印）。
            "ai_generated": True,
            "ai_generated_tag": result["tagged"],
            "attribution": {"text": "ACE Music", "url": SITE_URL, "model_url": MODEL_URL},
            "service_started": result["service_started"],
            "startup_sec": result["startup_sec"],
            "generation_sec": result["generation_sec"],
            "granted_vram_bytes": int(granted) if granted else None,
        },
    })


# ---------------------------------------------------------------- 常駐の loop


class _Terminated(BaseException):
    """SIGTERM。後片付け（service を止める）を通して抜けるための印。"""


def _on_term(_signum, _frame) -> None:
    raise _Terminated()


_buffer = bytearray()


def _read_line(timeout: float) -> bytes | None:
    """1 行読む。timeout 秒来なければ None、EOF なら b""。"""
    fd = sys.stdin.fileno()
    deadline = time.monotonic() + timeout
    while b"\n" not in _buffer:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            return None
        chunk = os.read(fd, 65536)
        if not chunk:
            line = bytes(_buffer)
            _buffer.clear()
            return line if line else b""
        _buffer.extend(chunk)
    index = _buffer.index(b"\n")
    line = bytes(_buffer[: index + 1])
    del _buffer[: index + 1]
    return line


def main() -> None:
    # 呼び出し元がシグナルを塞いだまま起動してくることがある（signal mask は子へ引き継がれる）。
    # 塞がれていると SIGTERM が届かず、親の「降ろす」が効かないまま service が残る。
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM, signal.SIGINT})
    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)
    try:
        while True:
            raw = _read_line(IDLE_SEC)
            if raw is None:
                # 使われない時間が続いた。service を止めて GPU を返し、終わる。
                _log(f"idle for {int(IDLE_SEC)} s; stopping the ACE Music service")
                return
            if raw == b"":
                return
            if not raw.strip():
                continue
            try:
                payload = json.loads(raw)
                if payload.get("type") == "shutdown":
                    return
                handle(payload)
            except _Terminated:
                raise
            except Exception as exc:  # noqa: BLE001 - 要求ごとの失敗は error で返す
                _emit({"type": "error", "message": str(exc)[:2000]})
    except _Terminated:
        pass
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        stop_service()


if __name__ == "__main__":
    main()
