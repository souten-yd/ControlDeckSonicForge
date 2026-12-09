from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import shutil
import signal
import stat
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from .config import Settings
from .db import SetupComponent

PROFILE_COMPONENTS = {
    "speech-essentials": ["speech-essentials"],
    "gpt-sovits": ["gpt-sovits"],
    "game-audio": ["game-audio"],
    "music": ["music"],
    "full-studio": ["speech-essentials", "gpt-sovits", "game-audio", "music", "speech-check"],
    # 読み上げの後の検査（日本語 ASR とかなの照合）。CPU だけで動く。
    "speech-check": ["speech-check"],
    # 高品質の追加の部品。どれも GPU（ROCm）で動かし、既定の道（Qwen3-TTS・
    # Stable Audio・ACE-Step）は変えない。選んだときだけ使う。
    "sfx-moss": ["sfx-moss"],
    "tts-irodori": ["tts-irodori"],
    "hq-audio": ["sfx-moss", "tts-irodori", "speech-check"],
    "cpu-essentials": ["speech-essentials"],
    "custom": [],
}

STABILITY_TERMS = "stability-ai-community-license"
QWEN_CUSTOM_VOICE = "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"
QWEN_CLONE_BASE = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
QWEN_VOICE_DESIGN = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
GPT_SOVITS_MODEL = "lj1995/GPT-SoVITS"
KOTOBA_WHISPER = "kotoba-tech/kotoba-whisper-v2.0"
WHISPER_TURBO = "openai/whisper-large-v3-turbo"
STABLE_AUDIO_SMALL_SFX = "stabilityai/stable-audio-3-small-sfx"
ACESTEP_DIT = "acestep-v15-turbo"
ACESTEP_LM = "acestep-5Hz-lm-0.6B"
MOSS_SFX = "OpenMOSS-Team/MOSS-SoundEffect-v2.0"
# 既定は VoiceDesign（文・見本の声・注文文の 3 本立て）。同じ 9 行・同じ条件で v4.1-Small と
# 比べ、caption のみ・caption＋見本のどちらも文字誤り率が低く（docs/19 の 2.2）、VRAM も小さい。
IRODORI_TTS = "Aratako/Irodori-TTS-600M-v3-VoiceDesign"
# 選べる別の型（部品 tts-irodori は取らない。使うときは別に取得する）。
IRODORI_SMALL = "Aratako/Irodori-TTS-v4.1-Small"
IRODORI_CODEC = "Aratako/Semantic-DACVAE-Japanese-32dim"
# VoiceDesign は文と注文文の符号化に llm-jp-3-150m の tokenizer を使う（v4.1-Small は自分の
# tokenizer を持つ）。実測 2026-12-08: これを取らないと「huggingface.co に繋げない」で落ちる。
# 必要なのは tokenizer のファイル（約 6.4MB）だけで、重み（約 0.3GB）は取らない。
IRODORI_TOKENIZER = "llm-jp/llm-jp-3-150m"
MODEL_ALLOW_PATTERNS = {
    IRODORI_TOKENIZER: ["tokenizer.json", "tokenizer_config.json", "special_tokens_map.json"],
}

# 取得する版を固定するモデル。固定しないと、上流が重みを差し替えた日から黙って
# 別のモデルになる（音も読みも変わるのに、記録には同じ名前しか残らない）。
# 版を上げるときはここを書き換え、聞き比べと試験を通してから出す。
# 読み上げの検査の ASR。Haas-ja v1.0（Third Intelligence、Apache-2.0、元の版 660728d3）を
# sherpa-onnx 向けに変換・量子化したもの（Apache-2.0。NOTICE に変換の記録）。ControlDeck の
# 音声入力と同じ版。
CHECK_ASR = "oboroge0/Haas-ja-v1.0-onnx-quantized"
MODEL_REVISIONS = {
    CHECK_ASR: "7f5ab0a4b1bf39db78afd6691eeecbc4f9d42e39",
    MOSS_SFX: "517659da401f2702565ddafda9379efc7ccfc6ab",
    IRODORI_TTS: "e863a3a93e652e09afeff3e84823a206a0a60314",
    IRODORI_SMALL: "2b28324dc263ed5e6638b3cf3dd94c82ead07b4b",
    IRODORI_TOKENIZER: "b112feef602fff752e4dac4c30af6a2c2fa41c7a",
    IRODORI_CODEC: "47376ee24834d7a05a48ebabfe3cde29b3c5e214",
}
# 配布元が名乗るライセンス（Hugging Face のカードの license 欄）。整備の記録と
# 生成物の出どころに残す。同意の手続きが要るものは required_terms で別に持つ。
MODEL_LICENSES = {
    CHECK_ASR: "apache-2.0",
    MOSS_SFX: "apache-2.0",
    IRODORI_TTS: "mit",
    IRODORI_SMALL: "mit",
    IRODORI_TOKENIZER: "apache-2.0",
    IRODORI_CODEC: "mit",
}
# 上流のコード。重みと同じく版を固定する。
MOSS_SFX_SOURCE = (
    "git+https://github.com/OpenMOSS/MOSS-TTS@6d24d68d3cb785c9ce8b627e18e1ae83c162c7f0"
    "#subdirectory=moss_soundeffect_v2"
)
IRODORI_SOURCE = "git+https://github.com/Aratako/Irodori-TTS@f01c08cd40c0afa62a862439a5de12f6dcf62054"
DACVAE_SOURCE = "git+https://github.com/facebookresearch/dacvae@414c20785fc3a28373073ea8ef7a1316eeeaca6e"
# audiotools は DAC VAE の読み書きにだけ使う。本体の依存（protobuf<3.20・tensorboard
# など）は学習と可視化のためのもので、--no-deps で入れて要るものは requirements に書く。
AUDIOTOOLS_SOURCE = "descript-audiotools==0.7.2"


class SetupError(RuntimeError):
    pass


# Hugging Face が gate している配布物。ライセンス同意だけでは足りず、同意した
# アカウントのアクセストークンで認証しないと 401 になる。どのコンポーネントが
# どのモデルで詰まるのかを、UI がそのまま出せる形で持っておく。
GATED_MODELS = {
    STABLE_AUDIO_SMALL_SFX: {
        "component": "game-audio",
        "url": f"https://huggingface.co/{STABLE_AUDIO_SMALL_SFX}",
        "terms": STABILITY_TERMS,
    },
}


def read_credentials(settings: Settings) -> dict:
    """Return stored provisioning credentials, or an empty mapping.

    The file holds a Hugging Face access token the operator pasted in. It is
    never returned over the API; only whether it is present is reported.
    """
    try:
        value = json.loads(settings.credentials_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def write_credentials(settings: Settings, values: dict) -> None:
    settings.credentials_path.parent.mkdir(parents=True, exist_ok=True)
    stored = read_credentials(settings)
    for key, value in values.items():
        if value is None:
            stored.pop(key, None)
        else:
            stored[key] = value
    settings.credentials_path.write_text(
        json.dumps(stored, ensure_ascii=True), encoding="utf-8"
    )
    settings.credentials_path.chmod(stat.S_IRUSR | stat.S_IWUSR)


def credential_state(settings: Settings) -> dict:
    stored = read_credentials(settings)
    token = stored.get("huggingface_token")
    return {
        "huggingface_token_set": bool(token),
        "gated_models": [
            {"repo": repo, "component": meta["component"], "url": meta["url"]}
            for repo, meta in GATED_MODELS.items()
        ],
    }


def _gated_repo_hint(spec: "RuntimeSpec", stderr: str) -> str | None:
    """Turn a Hugging Face gate refusal into something a person can act on.

    huggingface_hub raises GatedRepoError with a stack trace. Surfacing that
    trace tells the reader nothing about what to do next, which is exactly the
    state the UX rules say must never be shown.
    """
    lowered = stderr.lower()
    if "gatedrepoerror" not in lowered and "gated repo" not in lowered:
        return None
    for repo, meta in GATED_MODELS.items():
        if repo in stderr and meta["component"] == spec.component:
            return (
                f"{repo} is a gated Hugging Face repository. "
                f"Accept its license at {meta['url']} while signed in, then paste a "
                "Hugging Face access token from that same account into SonicForge's "
                "settings and run the setup again."
            )
    return None


@dataclass(frozen=True)
class RuntimeSpec:
    component: str
    runtime_id: str
    requirements: Path
    estimated_bytes: int
    extra_install: tuple[str, ...] = ()
    smoke_imports: tuple[str, ...] = ()
    # そのランタイムが要る NLTK の資源。pip では入らず、初回の実行時に
    # 取りに行こうとして落ちる。整備の時点で揃えておく。
    nltk_resources: tuple[str, ...] = ()
    prefetch_models: tuple[str, ...] = ()
    engine_models: tuple[str, ...] = ()
    required_terms: tuple[str, ...] = ()
    model_preparer: Path | None = None


def _relocate_virtualenv(runtime: Path, target: Path) -> int:
    bin_dir = runtime / "bin"
    if not bin_dir.is_dir():
        return 0
    stale_roots: set[bytes] = set()
    for path in bin_dir.iterdir():
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
            continue
        with path.open("rb") as stream:
            first_line = stream.readline(4096)
        if not first_line.startswith(b"#!"):
            continue
        try:
            interpreter = Path(first_line[2:].strip().decode("utf-8"))
        except UnicodeDecodeError:
            continue
        root = interpreter.parent.parent
        if root != target and root.parent.name == ".staging":
            stale_roots.add(str(root).encode("utf-8"))
    if runtime.parent.name == ".staging":
        stale_roots.add(str(runtime).encode("utf-8"))
    if not stale_roots:
        return 0

    replacement = str(target).encode("utf-8")
    changed = 0
    candidates = list(bin_dir.iterdir())
    pyvenv = runtime / "pyvenv.cfg"
    if pyvenv.exists():
        candidates.append(pyvenv)
    for path in candidates:
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
            continue
        if path != pyvenv and not path.name.startswith("activate"):
            with path.open("rb") as stream:
                if stream.read(2) != b"#!":
                    continue
        original = path.read_bytes()
        updated = original
        for stale in stale_roots:
            updated = updated.replace(stale, replacement)
        if updated == original:
            continue
        temporary = path.with_name(f".{path.name}.relocate-{uuid.uuid4().hex[:8]}")
        try:
            temporary.write_bytes(updated)
            temporary.chmod(stat.S_IMODE(info.st_mode))
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        changed += 1
    return changed


def detect_backend() -> str:
    if platform.system() == "Linux" and (
        Path("/dev/kfd").exists() or shutil.which("rocminfo")
    ):
        return "rocm"
    return "cpu"


def runtime_specs(
    settings: Settings, profile: str, explicit: list[str] | None = None
) -> list[RuntimeSpec]:
    components = list(explicit or PROFILE_COMPONENTS.get(profile, []))
    backend = detect_backend()
    specs: list[RuntimeSpec] = []

    if "speech-essentials" in components:
        runtime_id = "speech-rocm" if backend == "rocm" else "speech-cpu"
        specs.append(
            RuntimeSpec(
                "speech-essentials",
                runtime_id,
                settings.repo_root / "runtimes" / runtime_id / "requirements.txt",
                # Runtime + all models exposed by initial Speech/Voices UI.
                # This remains an intentionally conservative free-space estimate.
                18_000_000_000,
                smoke_imports=("torch", "qwen_tts", "transformers"),
                prefetch_models=(
                    QWEN_CUSTOM_VOICE,
                    QWEN_CLONE_BASE,
                    QWEN_VOICE_DESIGN,
                    KOTOBA_WHISPER,
                    WHISPER_TURBO,
                ),
            )
        )
    if "gpt-sovits" in components and backend == "rocm":
        specs.append(
            RuntimeSpec(
                "gpt-sovits",
                "speech-gpt-sovits-rocm",
                settings.repo_root
                / "runtimes"
                / "speech-gpt-sovits-rocm"
                / "requirements.txt",
                8_000_000_000,
                extra_install=("pyopenjtalk==0.4.1",),
                smoke_imports=("torch", "torchaudio", "soundfile"),
                # 英語の読み付けは g2p_en を通り、そこが NLTK の品詞タグと
                # 発音辞書を要る。入っていないと日本語だけ通って英語が
                # worker_failed で落ちる（実機で起きた。NLTK 3.8.2 で
                # averaged_perceptron_tagger が _eng へ改名されており、旧名
                # だけがある機械では見つからない）。
                nltk_resources=("averaged_perceptron_tagger_eng", "cmudict"),
                engine_models=(GPT_SOVITS_MODEL,),
                model_preparer=settings.repo_root
                / "worker_packs"
                / "gpt_sovits"
                / "prepare.py",
            )
        )

    if "game-audio" in components:
        specs.append(
            RuntimeSpec(
                "game-audio",
                "game-audio-cpu",
                settings.repo_root
                / "runtimes"
                / "game-audio-cpu"
                / "requirements.txt",
                8_000_000_000,
                extra_install=(
                    "git+https://github.com/Stability-AI/stable-audio-3@a0b57f5483c4588f827f3552b7d5c6ca2a9687be",
                ),
                smoke_imports=("torch", "stable_audio_3"),
                prefetch_models=(STABLE_AUDIO_SMALL_SFX,),
                required_terms=(STABILITY_TERMS,),
            )
        )

    if "music" in components:
        specs.append(
            RuntimeSpec(
                "music",
                "music-rocm",
                settings.repo_root / "runtimes" / "music-rocm" / "requirements.txt",
                14_000_000_000,
                extra_install=(
                    "git+https://github.com/ace-step/ACE-Step-1.5@14c0211d5a0653b0f63e27686f4c3f151b4d8629",
                ),
                # optimum.quanto は小さい枠の道でだけ使う。整備の時点で import を確かめないと、
                # GPU が空いている間は気づけず、混んだときに初めて落ちる。
                smoke_imports=("torch", "acestep", "optimum.quanto"),
                engine_models=(ACESTEP_DIT, ACESTEP_LM),
            )
        )

    if "speech-check" in components:
        specs.append(
            RuntimeSpec(
                "speech-check",
                "speech-check-cpu",
                settings.repo_root / "runtimes" / "speech-check-cpu" / "requirements.txt",
                # runtime 約 0.4GB + ASR の重み 0.5GB。
                1_200_000_000,
                smoke_imports=("sherpa_onnx", "fugashi", "unidic_lite", "soundfile"),
                prefetch_models=(CHECK_ASR,),
            )
        )

    if "sfx-moss" in components:
        specs.append(
            RuntimeSpec(
                "sfx-moss",
                "sfx-moss-rocm",
                settings.repo_root / "runtimes" / "sfx-moss-rocm" / "requirements.txt",
                # runtime 約 9GB + 重み 11.2GB。
                22_000_000_000,
                extra_install=(AUDIOTOOLS_SOURCE, MOSS_SFX_SOURCE),
                smoke_imports=("torch", "audiotools", "moss_soundeffect_v2"),
                prefetch_models=(MOSS_SFX,),
            )
        )

    if "tts-irodori" in components:
        specs.append(
            RuntimeSpec(
                "tts-irodori",
                "tts-irodori-rocm",
                settings.repo_root / "runtimes" / "tts-irodori-rocm" / "requirements.txt",
                # runtime 約 8GB + 重み 2.7GB（VoiceDesign 2.3GB・codec 0.4GB・tokenizer 6MB）。
                12_000_000_000,
                extra_install=(AUDIOTOOLS_SOURCE, DACVAE_SOURCE, IRODORI_SOURCE),
                smoke_imports=("torch", "dacvae", "irodori_tts.inference_runtime"),
                prefetch_models=(IRODORI_TTS, IRODORI_CODEC, IRODORI_TOKENIZER),
            )
        )
    return specs


# GPU でだけ確かめた部品。CPU でも import はできるが、速さも出来も測っていない。
GPU_ONLY_COMPONENTS = frozenset({"sfx-moss", "tts-irodori"})
STATUS_COMPONENTS = (
    "core", "speech-essentials", "gpt-sovits", "game-audio", "music", "sfx-moss", "tts-irodori",
    "speech-check",
)


def _blockers(specs: list[RuntimeSpec]) -> list[str]:
    result: list[str] = []
    for spec in specs:
        if not spec.requirements.is_file():
            result.append(f"missing runtime requirements: {spec.runtime_id}")
        if spec.component == "music" and detect_backend() != "rocm":
            result.append(
                "Music pack currently requires the experimental Linux ROCm route"
            )
        if spec.component == "gpt-sovits" and detect_backend() != "rocm":
            result.append("GPT-SoVITS currently requires the Linux ROCm route")
        if spec.component in GPU_ONLY_COMPONENTS and detect_backend() != "rocm":
            result.append(f"{spec.component} currently requires the Linux ROCm route")
        if spec.component == "sfx-moss" and sys.version_info[:2] < (3, 12):
            result.append("MOSS-SoundEffect runtime requires Python 3.12 or newer")
        if spec.component == "music" and not (3, 11) <= sys.version_info[:2] < (3, 13):
            result.append("ACE-Step runtime requires Python 3.11 or 3.12")
    return result


def status(session: Session) -> dict:
    rows = {row.id: row for row in session.query(SetupComponent).all()}
    return {
        "state": (
            "available"
            if rows.get("speech-essentials")
            and rows["speech-essentials"].state == "available"
            else "setup_required"
        ),
        "components": [
            {
                "id": cid,
                "state": (
                    rows[cid].state
                    if cid in rows
                    else ("available" if cid == "core" else "missing")
                ),
                "detail": rows[cid].detail if cid in rows else {},
            }
            for cid in STATUS_COMPONENTS
        ],
    }


def plan(
    settings: Settings, profile: str, explicit: list[str] | None = None
) -> dict:
    specs = runtime_specs(settings, profile, explicit)
    free = shutil.disk_usage(settings.data_dir).free
    terms = sorted({term for spec in specs for term in spec.required_terms})
    components: list[dict] = []
    for spec in specs:
        existing = next((item for item in components if item["id"] == spec.component), None)
        if existing is None:
            existing = {
                "id": spec.component,
                "runtime_id": spec.runtime_id,
                "runtime_ids": [],
                "requirements": [],
                "estimated_bytes": 0,
                "models": [],
                "terms": [],
            }
            components.append(existing)
        existing["runtime_ids"].append(spec.runtime_id)
        existing["requirements"].append(spec.requirements.name)
        existing["estimated_bytes"] += spec.estimated_bytes
        existing["models"].extend([*spec.prefetch_models, *spec.engine_models])
        existing["terms"] = sorted(set(existing["terms"]) | set(spec.required_terms))
    return {
        "profile": profile,
        "backend": detect_backend(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "free_bytes": free,
        "required_bytes_estimate": sum(s.estimated_bytes for s in specs),
        "components": components,
        "warnings": (
            ["Music on ROCm is experimental until target-hardware evidence is recorded."]
            if any(s.component == "music" for s in specs)
            else []
        ),
        "blockers": _blockers(specs),
        "terms": terms,
    }


def _upsert(
    session: Session, component: str, state: str, detail: dict | None = None
) -> None:
    row = session.get(SetupComponent, component) or SetupComponent(id=component)
    row.state = state
    row.detail = detail or {}
    session.add(row)
    session.commit()


async def _run_process(
    argv: list[str],
    *,
    env: dict[str, str],
    cwd: Path | None = None,
    capture: bool = False,
) -> str:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=os.name != "nt",
    )
    try:
        stdout, stderr = await proc.communicate()
    except asyncio.CancelledError:
        if proc.returncode is None:
            try:
                if os.name != "nt":
                    os.killpg(proc.pid, signal.SIGTERM)
                else:
                    proc.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=3)
            except TimeoutError:
                try:
                    if os.name != "nt":
                        os.killpg(proc.pid, signal.SIGKILL)
                    else:
                        proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
        raise
    if proc.returncode != 0:
        tail = (stderr or b"").decode(errors="replace")[-2000:]
        raise SetupError(
            tail or f"command failed with exit code {proc.returncode}: {argv[0]}"
        )
    return (stdout or b"").decode(errors="replace")[-65536:] if capture else ""


def _fingerprint(spec: RuntimeSpec) -> str:
    h = hashlib.sha256()
    h.update(spec.requirements.read_bytes())
    for item in spec.extra_install:
        h.update(b"\0")
        h.update(item.encode())
    for model in (*spec.prefetch_models, *spec.engine_models):
        h.update(b"\0model\0")
        h.update(model.encode())
        if model in MODEL_REVISIONS:
            h.update(b"@")
            h.update(MODEL_REVISIONS[model].encode())
    if spec.model_preparer:
        h.update(b"\0preparer\0")
        h.update(spec.model_preparer.read_bytes())
    h.update(sys.version.encode())
    h.update(detect_backend().encode())
    return h.hexdigest()


def _runtime_bootstrap_python() -> str:
    """Select the host interpreter used to create heavyweight worker venvs.

    In a PyInstaller Release Bundle ``sys.executable`` is the SonicForge
    launcher, not a general-purpose Python interpreter.  Invoking it with
    ``-m venv`` therefore re-enters the SonicForge CLI.  MediaForge solves the
    same packaging boundary by locating the host's explicit ``python3``
    executable; keep that precedent here without sharing either product's
    environment.
    """
    executable = shutil.which("python3")
    if executable is None:
        raise SetupError("python3 is required to provision SonicForge runtimes")
    return executable


async def _fetch_nltk_resources(
    python: Path, spec: RuntimeSpec, env: dict[str, str]
) -> None:
    """そのランタイムが要る NLTK の資源を、整備の時点で置く。

    置き場所はランタイムの中（`<venv>/share/nltk_data`）にする。NLTK は
    `sys.prefix` の下を探すので、実行時に環境変数を足さなくても見つかる。
    利用者の home へ書かないのは、アドオンの整備が home を汚さないためと、
    ランタイムを捨てたときに一緒に消えるためである。
    """
    if not spec.nltk_resources:
        return
    code = (
        "import sys, nltk\n"
        "target = sys.argv[1]\n"
        "for name in sys.argv[2:]:\n"
        "    if not nltk.download(name, download_dir=target, quiet=True):\n"
        "        raise SystemExit(f'nltk resource could not be fetched: {name}')\n"
    )
    target = python.parent.parent / "share" / "nltk_data"
    target.mkdir(parents=True, exist_ok=True)
    await _run_process(
        [str(python), "-c", code, str(target), *spec.nltk_resources], env=env
    )


async def _prefetch_models(
    settings: Settings,
    python: Path,
    spec: RuntimeSpec,
    env: dict[str, str],
) -> list[dict]:
    if (
        not spec.prefetch_models
        or os.environ.get("SONICFORGE_SETUP_SKIP_MODEL_PREFETCH") == "1"
    ):
        return []
    code = (
        "import json,sys\n"
        "from pathlib import Path\n"
        "from huggingface_hub import snapshot_download\n"
        "out=[]\n"
        "allow=json.loads(sys.argv[2])\n"
        "pins=json.loads(sys.argv[3])\n"
        "for repo in json.loads(sys.argv[1]):\n"
        " p=Path(snapshot_download(repo_id=repo,revision=pins.get(repo),allow_patterns=allow.get(repo))).resolve()\n"
        " out.append({'repo':repo,'snapshot':str(p),'revision':p.name})\n"
        "print(json.dumps(out))"
    )
    pins = {
        repo: MODEL_REVISIONS[repo]
        for repo in spec.prefetch_models
        if repo in MODEL_REVISIONS
    }
    raw = await _run_process(
        [
            str(python),
            "-c",
            code,
            json.dumps(list(spec.prefetch_models)),
            json.dumps({r: MODEL_ALLOW_PATTERNS[r] for r in spec.prefetch_models if r in MODEL_ALLOW_PATTERNS}),
            json.dumps(pins),
        ],
        env=env,
        capture=True,
    )
    try:
        value = json.loads(raw.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError) as exc:
        raise SetupError("model prefetch returned invalid metadata") from exc
    if not isinstance(value, list):
        return []
    for item in value:
        if not isinstance(item, dict):
            continue
        repo = item.get("repo")
        pinned = MODEL_REVISIONS.get(repo)
        # 固定した版と違う snapshot が返ったら使わない。黙って別の重みで動かさない。
        if pinned and item.get("revision") != pinned:
            raise SetupError(
                f"model prefetch returned {repo}@{item.get('revision')}, expected {pinned}"
            )
        if repo in MODEL_LICENSES:
            item["license"] = MODEL_LICENSES[repo]
        item["source"] = f"https://huggingface.co/{repo}"
    return value


async def _prepare_engine_models(
    settings: Settings,
    python: Path,
    spec: RuntimeSpec,
    env: dict[str, str],
) -> list[dict]:
    if (
        not spec.engine_models
        or os.environ.get("SONICFORGE_SETUP_SKIP_MODEL_PREFETCH") == "1"
    ):
        return []
    if spec.model_preparer:
        raw = await _run_process(
            [str(python), str(spec.model_preparer), str(settings.models_dir / "gpt-sovits")],
            env=env,
            capture=True,
        )
        for line in reversed(raw.splitlines()):
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, list):
                return value
        raise SetupError("GPT-SoVITS model preparation returned invalid metadata")
    if spec.component != "music":
        raise SetupError(f"unsupported engine model preparation: {spec.component}")
    checkpoint_dir = settings.models_dir / "ace-step"
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    code = (
        "import json,sys\n"
        "from pathlib import Path\n"
        "from acestep.api.model_download import ensure_model_downloaded\n"
        "root=Path(sys.argv[1]).resolve()\n"
        "out=[]\n"
        "for model in json.loads(sys.argv[2]):\n"
        " p=Path(ensure_model_downloaded(model,str(root))).resolve()\n"
        " if not p.exists(): raise RuntimeError(f'model preparation returned missing path: {p}')\n"
        " out.append({'model':model,'path':str(p),'source':'acestep.model_download'})\n"
        "print(json.dumps(out))"
    )
    raw = await _run_process(
        [
            str(python),
            "-c",
            code,
            str(checkpoint_dir),
            json.dumps(list(spec.engine_models)),
        ],
        env=env,
        capture=True,
    )
    try:
        value = json.loads(raw.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError) as exc:
        raise SetupError("ACE-Step model preparation returned invalid metadata") from exc
    return value if isinstance(value, list) else []


def _reusable_runtime(settings: Settings, spec: RuntimeSpec) -> dict | None:
    """同じ fingerprint の runtime が既に入っていれば、その記録を返す（作り直さない＝新しい容量は要らない）。"""
    active = settings.runtime_dir / spec.runtime_id
    metadata_file = active / "sonicforge-runtime.json"
    if not ((active / "bin/python").exists() and metadata_file.exists()):
        return None
    try:
        value = json.loads(metadata_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) and value.get("fingerprint") == _fingerprint(spec) else None


async def _build_runtime(settings: Settings, spec: RuntimeSpec) -> dict:
    active = settings.runtime_dir / spec.runtime_id
    fingerprint = _fingerprint(spec)
    metadata_file = active / "sonicforge-runtime.json"
    reusable = _reusable_runtime(settings, spec)
    if reusable is not None:
        _relocate_virtualenv(active, active)
        return reusable
    if settings.setup_test_mode:
        active.mkdir(parents=True, exist_ok=True)
        (active / "bin").mkdir(exist_ok=True)
        (active / "bin/python").write_text("test-mode\n" * 8, encoding="utf-8")
        meta = {
            "runtime_id": spec.runtime_id,
            "test_mode": True,
            "installed": True,
            "fingerprint": fingerprint,
            "models": [],
        }
        metadata_file.write_text(json.dumps(meta), encoding="utf-8")
        return meta

    op = uuid.uuid4().hex[:12]
    staging = settings.runtime_dir / ".staging" / f"{spec.runtime_id}-{op}"
    staging.parent.mkdir(parents=True, exist_ok=True)
    if staging.exists():
        shutil.rmtree(staging)
    env = os.environ.copy()
    env.setdefault("PIP_CACHE_DIR", str(settings.cache_dir / "pip"))
    env["HF_HOME"] = str(settings.models_dir / "huggingface")
    env["XDG_CACHE_HOME"] = str(settings.cache_dir)
    token = read_credentials(settings).get("huggingface_token")
    if token:
        # huggingface_hub reads either name depending on version.
        env["HF_TOKEN"] = str(token)
        env["HUGGING_FACE_HUB_TOKEN"] = str(token)
    if spec.component == "music":
        env["ACESTEP_CHECKPOINTS_DIR"] = str(settings.models_dir / "ace-step")
    try:
        await _run_process([_runtime_bootstrap_python(), "-m", "venv", str(staging)], env=env)
        pip = staging / "bin/pip"
        python = staging / "bin/python"
        await _run_process([str(pip), "install", "--upgrade", "pip"], env=env)
        await _run_process([str(pip), "install", "-r", str(spec.requirements)], env=env)
        for package in spec.extra_install:
            await _run_process([str(pip), "install", "--no-deps", package], env=env)
        if spec.smoke_imports:
            code = "import importlib,sys; [importlib.import_module(x) for x in sys.argv[1:]]"
            await _run_process([str(python), "-c", code, *spec.smoke_imports], env=env)
        await _fetch_nltk_resources(python, spec, env)
        try:
            models = await _prefetch_models(settings, python, spec, env)
        except SetupError as exc:
            hint = _gated_repo_hint(spec, str(exc))
            if hint is None:
                raise
            raise SetupError(hint) from exc
        models.extend(await _prepare_engine_models(settings, python, spec, env))
        meta = {
            "runtime_id": spec.runtime_id,
            "backend": detect_backend(),
            "requirements_sha256": hashlib.sha256(spec.requirements.read_bytes()).hexdigest(),
            "fingerprint": fingerprint,
            "sources": list(spec.extra_install),
            "models": models,
            "installed": True,
        }
        _relocate_virtualenv(staging, active)
        (staging / "sonicforge-runtime.json").write_text(
            json.dumps(meta, indent=2), encoding="utf-8"
        )
        backup = settings.runtime_dir / f".{spec.runtime_id}.previous"
        if backup.exists():
            shutil.rmtree(backup)
        if active.exists():
            active.rename(backup)
        staging.rename(active)
        return meta
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


async def apply(
    settings: Settings,
    session: Session,
    profile: str,
    explicit: list[str] | None = None,
    progress=None,
    accepted_terms: list[str] | None = None,
) -> dict:
    specs = runtime_specs(settings, profile, explicit)
    blockers = _blockers(specs)
    if blockers:
        raise SetupError("; ".join(blockers))
    accepted = set(accepted_terms or [])
    required = {term for spec in specs for term in spec.required_terms}
    missing_terms = sorted(required - accepted)
    if missing_terms:
        raise SetupError("terms_required:" + ",".join(missing_terms))
    if not specs:
        return {"profile": profile, "components": []}
    # 空きの確認は、これから作る runtime の分だけ。同じ fingerprint で入っている物は使い回すので数えない
    # （Release の更新のたびに全部の見積りを求め、空きの少ない機械で更新できなくなっていた・0.11.1）。
    required_bytes = sum(spec.estimated_bytes for spec in specs if _reusable_runtime(settings, spec) is None)
    if required_bytes and shutil.disk_usage(settings.data_dir).free < required_bytes:
        raise SetupError("insufficient_disk_space")
    results = []
    component_results: dict[str, list[dict]] = {}
    for index, spec in enumerate(specs):
        _upsert(
            session,
            spec.component,
            "installing",
            {"runtime_id": spec.runtime_id},
        )
        if progress:
            await progress(index / len(specs), f"Installing {spec.component}")
        try:
            result = await _build_runtime(settings, spec)
        except asyncio.CancelledError:
            _upsert(
                session,
                spec.component,
                "missing",
                {"runtime_id": spec.runtime_id, "canceled": True},
            )
            raise
        except Exception as exc:
            _upsert(session, spec.component, "error", {"error": str(exc)[:300]})
            raise
        component_results.setdefault(spec.component, []).append(result)
        if not any(other.component == spec.component for other in specs[index + 1 :]):
            gathered = component_results[spec.component]
            detail = gathered[0] if len(gathered) == 1 else {"runtimes": gathered}
            _upsert(session, spec.component, "available", detail)
        results.append({"component": spec.component, **result})
    if progress:
        await progress(1.0, "Setup complete")
    return {"profile": profile, "components": results}
