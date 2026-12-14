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
from .capabilities import effective_state
from .db import SetupComponent

PROFILE_COMPONENTS = {
    "speech-essentials": ["speech-essentials"],
    # 旧 setup API・CLI の入力を判別し、廃止理由を明示できるよう残す。
    "gpt-sovits": [],
    "game-audio": ["game-audio"],
    # 音楽は ACE Music v1 Flash だけ（0.13.0 で ACE-Step を消した）。
    "music": ["music"],
    "full-studio": ["speech-essentials", "game-audio", "music", "speech-check"],
    # 読み上げの後の検査（日本語 ASR とかなの照合）。CPU だけで動く。
    "speech-check": ["speech-check"],
    # ROCm の TTS は Irodori。MOSS-SFX は必要なときに追加する。
    "sfx-moss": ["sfx-moss"],
    "tts-irodori": ["tts-irodori"],
    # English synthesis is a separate opt-in so automatic Japanese/ASR provision does not accept terms.
    "tts-supertonic": ["tts-supertonic"],
    "hq-audio": ["sfx-moss", "tts-irodori", "speech-check"],
    "cpu-essentials": ["speech-essentials"],
    "custom": [],
}

STABILITY_TERMS = "stability-ai-community-license"
SUPERTONIC_TERMS = "supertonic-3-openrail-m"
SUPERTONIC_RUNTIME_ID = "tts-supertonic-cpu"
SUPERTONIC_MODEL = "supertone-oss-archive/supertonic-3"
SUPERTONIC_REVISION = "aafc6e32416a594460b32413efc49d7fe4ce6d46"
SUPERTONIC_LICENSE_URL = f"https://huggingface.co/{SUPERTONIC_MODEL}/blob/{SUPERTONIC_REVISION}/LICENSE"
# Official archived snapshot; only the English default style, required ONNX data,
# and license. These size/hash pairs also bound writes even with no Content-Length.
SUPERTONIC_FILES: dict[str, tuple[int, str]] = {
    "LICENSE": (15007, "0d944a9110fed9a9602d60e0423a272903e7bd21ab060490774efc77c2275e9f"),
    "onnx/duration_predictor.onnx": (3700147, "c3eb91414d5ff8a7a239b7fe9e34e7e2bf8a8140d8375ffb14718b1c639325db"),
    "onnx/text_encoder.onnx": (36416150, "c7befd5ea8c3119769e8a6c1486c4edc6a3bc8365c67621c881bbb774b9902ff"),
    "onnx/tts.json": (8253, "42078d3aef1cd43ab43021f3c54f47d2d75ceb4e75f627f118890128b06a0d09"),
    "onnx/unicode_indexer.json": (277676, "9bf7346e43883a81f8645c81224f786d43c5b57f3641f6e7671a7d6c493cb24f"),
    "onnx/vector_estimator.onnx": (256534781, "883ac868ea0275ef0e991524dc64f16b3c0376efd7c320af6b53f5b780d7c61c"),
    "onnx/vocoder.onnx": (101424195, "085de76dd8e8d5836d6ca66826601f615939218f90e519f70ee8a36ed2a4c4ba"),
    "voice_styles/F1.json": (292046, "bbdec6ee00231c2c742ad05483df5334cab3b52fda3ba38e6a07059c4563dbc2"),
}
KOTOBA_WHISPER = "kotoba-tech/kotoba-whisper-v2.0"
WHISPER_TURBO = "openai/whisper-large-v3-turbo"
STABLE_AUDIO_SMALL_SFX = "stabilityai/stable-audio-3-small-sfx"
MOSS_SFX = "OpenMOSS-Team/MOSS-SoundEffect-v2.0"
# ACE Music v1 Flash（TimeDomain, Inc.）。重みは Community License（docs/21）。コードは Apache-2.0。
# 出所のリンクを使う画面・help・文書に出す決まり（ライセンスの第 3 節）。
ACEMUSIC_MODEL = "ACE-Music/ACE-Music-V1-Flash"
ACEMUSIC_LICENSE_ID = "acemusic-v1-flash-community-license"
ACEMUSIC_SITE = "https://acemusic.ai"
ACEMUSIC_MODEL_URL = f"https://huggingface.co/{ACEMUSIC_MODEL}"
ACEMUSIC_RUNTIME_ID = "music-acemusic-rocm"
# 上流のコードと実行ファイルは版を固定する。Python 側は commit、Rust の実行ファイルは release の
# tar.gz の SHA-256（違えば使わない）。重みは `acemusic download` が hub の一覧の長さと SHA-256 で検証する。
ACEMUSIC_REPO_URL = "https://github.com/ACE-Music/ACE-Music-V1-Flash.git"
ACEMUSIC_COMMIT = "e8494787cf434d1a5cbfb704327c0c57fcc10f39"
ACEMUSIC_BINARY_URL = (
    "https://github.com/ACE-Music/ACE-Music-V1-Flash/releases/download/v0.1.0/acemusic-linux-x86_64.tar.gz"
)
ACEMUSIC_BINARY_SHA256 = "659076e33e4ad7165b4901320e794340a2f17c755e39a615d8f9533a46db069f"
ACEMUSIC_PYTHON_VERSION = "3.14"
ACEMUSIC_UV = "uv==0.13.15"
# この PC で隔離して確かめたときの置き場（venv の元になる uv のキャッシュ・重み・コードの写し・実行ファイル）。
# 環境変数 SONICFORGE_ACEMUSIC_SEED_DIR で指す。あれば取り直さずに使い回し、無ければ手順どおり取る。
ACEMUSIC_SEED_ENV = "SONICFORGE_ACEMUSIC_SEED_DIR"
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
    # pip + venv の既定の組み立てでは作れない runtime の組み立て方（"acemusic" = uv・Python 3.14・
    # vLLM の ROCm 版・Rust の実行ファイル・重み）。
    installer: str | None = None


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


def _retired_setup_reason(profile: str, explicit: list[str] | None) -> str | None:
    if profile == "gpt-sovits" or "gpt-sovits" in (explicit or ()):
        return "tts_engine_retired: GPT-SoVITS is no longer available; use tts-irodori for Japanese speech synthesis"
    return None


def runtime_specs(
    settings: Settings, profile: str, explicit: list[str] | None = None
) -> list[RuntimeSpec]:
    backend = detect_backend()
    if _retired_setup_reason(profile, explicit):
        return []
    components = list(explicit or PROFILE_COMPONENTS.get(profile, []))
    # 既定の導入・更新では、ROCm 機だけ Irodori も用意する。CPU では Whisper
    # 単独の導入をブロックしない。明示されたコンポーネントは勝手に増やさない。
    if not explicit and backend == "rocm" and profile in {"speech-essentials", "full-studio"}:
        components.append("tts-irodori")
    specs: list[RuntimeSpec] = []

    if "speech-essentials" in components:
        asr_backend = "rocm" if backend == "rocm" and profile != "cpu-essentials" else "cpu"
        # 旧 speech-rocm / speech-cpu を書き替えないので、直前のバージョンへ
        # ロールバックでき、既存の共有 Whisper モデルも同じ場所から使える。
        runtime_id = f"speech-asr-{asr_backend}"
        specs.append(
            RuntimeSpec(
                "speech-essentials",
                runtime_id,
                settings.repo_root / "runtimes" / runtime_id / "requirements.txt",
                # Whisper 2 本と runtime の展開時の余裕を含む。
                12_000_000_000,
                smoke_imports=("torch", "transformers"),
                prefetch_models=(KOTOBA_WHISPER, WHISPER_TURBO),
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
                ACEMUSIC_RUNTIME_ID,
                settings.repo_root / "runtimes" / ACEMUSIC_RUNTIME_ID / "requirements.txt",
                # venv 約 20GB（torch・vLLM の ROCm 版）+ 重み 約 10GB + uv のキャッシュ（別の
                # ファイルシステムなら複製になる）の余裕。
                50_000_000_000,
                smoke_imports=("torch", "vllm", "acemusic"),
                # 重みは Community License。同意なしに取らない（Stable Audio と同じ仕組み）。
                required_terms=(ACEMUSIC_LICENSE_ID,),
                installer="acemusic",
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

    if "tts-supertonic" in components:
        specs.append(
            RuntimeSpec(
                "tts-supertonic",
                SUPERTONIC_RUNTIME_ID,
                settings.repo_root / "runtimes" / SUPERTONIC_RUNTIME_ID / "requirements.txt",
                1_500_000_000,
                smoke_imports=("onnxruntime", "supertonic"),
                prefetch_models=(SUPERTONIC_MODEL,),
                required_terms=(SUPERTONIC_TERMS,),
                installer="supertonic",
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
GPU_ONLY_COMPONENTS = frozenset({"sfx-moss", "tts-irodori", "music"})
STATUS_COMPONENTS = (
    "core", "speech-essentials", "game-audio", "music", "sfx-moss", "tts-irodori", "tts-supertonic",
    "speech-check",
)


def _blockers(specs: list[RuntimeSpec]) -> list[str]:
    result: list[str] = []
    for spec in specs:
        if not spec.requirements.is_file():
            result.append(f"missing runtime requirements: {spec.runtime_id}")
        if spec.component in GPU_ONLY_COMPONENTS and detect_backend() != "rocm":
            result.append(f"{spec.component} currently requires the Linux ROCm route")
        if spec.component == "music" and shutil.which("git") is None:
            result.append("ACE Music runtime requires git")
        if spec.component == "sfx-moss" and sys.version_info[:2] < (3, 12):
            result.append("MOSS-SoundEffect runtime requires Python 3.12 or newer")
    return result


# ---- ACE-Step の撤去（0.13.0）------------------------------------------------
# 音楽は ACE Music v1 Flash だけになった。以前の導入先に残る ACE-Step の物は、新しい音楽の runtime が
# 入ったあとに消す（先に消すと、入れ直しに失敗したとき音楽が何も無くなる）。


def legacy_music_paths(settings: Settings) -> list[Path]:
    """ACE-Step が置いた物（実行環境・前の版の退避・重み・作業の置き場）。存在するものだけ返す。"""
    candidates = [
        settings.runtime_dir / "music-rocm",
        settings.runtime_dir / ".music-rocm.previous",
        settings.models_dir / "ace-step",
        settings.cache_dir / "ace-step",
    ]
    return [path for path in candidates if path.exists() or path.is_symlink()]


def _tree_bytes(path: Path) -> int:
    if path.is_symlink() or path.is_file():
        return 0 if path.is_symlink() else path.stat().st_size
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).lstat().st_size
            except OSError:
                pass
    return total


def purge_legacy_music(settings: Settings, *, dry_run: bool = False) -> list[dict]:
    """ACE-Step の実行環境と重みを消す。消した（dry_run なら消す）物と大きさを返す。

    symlink は辿らずリンクだけを外す。新しい音楽の runtime（music-acemusic-rocm）が使える
    ときだけ呼ぶこと（apply が呼ぶ）。
    """
    removed: list[dict] = []
    for path in legacy_music_paths(settings):
        size = _tree_bytes(path)
        if not dry_run:
            if path.is_symlink() or path.is_file():
                path.unlink(missing_ok=True)
            else:
                shutil.rmtree(path, ignore_errors=True)
        removed.append({"path": str(path), "bytes": size})
    return removed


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
                    effective_state(rows[cid])
                    if cid in rows
                    else ("available" if cid == "core" else "missing")
                ),
                "detail": rows[cid].detail if cid in rows and effective_state(rows[cid]) == rows[cid].state else {},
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
    warnings = []
    if any(spec.component == "music" for spec in specs):
        warnings.append(
            "ACE Music v1 Flash is licensed under the ACE Music v1 Flash Community License "
            f"({ACEMUSIC_MODEL_URL}); the screens that use it link to {ACEMUSIC_SITE}. "
            "Its output may not be used to train other models."
        )
    if SUPERTONIC_TERMS in terms:
        warnings.append(f"Supertonic 3 fixed English voice is subject to OpenRAIL-M, including Attachment A: {SUPERTONIC_LICENSE_URL}")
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
        "warnings": warnings,
        "blockers": ([reason] if (reason := _retired_setup_reason(profile, explicit)) else _blockers(specs)),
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
    if spec.installer == "supertonic":
        h.update(SUPERTONIC_REVISION.encode())
        h.update(json.dumps(SUPERTONIC_FILES, sort_keys=True).encode())
    if spec.installer == "acemusic":
        # この runtime は uv が取る Python 3.14 で、核の Python には依らない。核の Python が変わるたびに
        # 20GB を作り直さない。作り方を決める固定値は入れる。
        for item in (ACEMUSIC_COMMIT, ACEMUSIC_BINARY_SHA256, ACEMUSIC_PYTHON_VERSION, ACEMUSIC_MODEL):
            h.update(b"\0acemusic\0")
            h.update(item.encode())
    else:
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
    if not isinstance(value, dict) or value.get("fingerprint") != _fingerprint(spec):
        return None
    if spec.installer == "supertonic" and not settings.setup_test_mode:
        root = _supertonic_model_dir(settings)
        if not _verified_supertonic_models(root):
            return None
    return value


async def _provision_pip_runtime(
    settings: Settings, spec: RuntimeSpec, staging: Path, env: dict[str, str]
) -> list[dict]:
    """既定の組み立て: venv + pip。smoke の後に重みを取り、取った重みの記録を返す。"""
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
        models = (
            await _install_supertonic_models(settings)
            if spec.installer == "supertonic"
            else await _prefetch_models(settings, python, spec, env)
        )
    except SetupError as exc:
        hint = _gated_repo_hint(spec, str(exc))
        if hint is None:
            raise
        raise SetupError(hint) from exc
    return models


def acemusic_sources() -> list[str]:
    """ACE Music の runtime が何から作られたか。整備の記録に残す。"""
    return [
        f"{ACEMUSIC_REPO_URL}@{ACEMUSIC_COMMIT}",
        f"{ACEMUSIC_BINARY_URL}#sha256={ACEMUSIC_BINARY_SHA256}",
    ]


def _acemusic_seed() -> Path | None:
    """隔離して確かめたときの置き場。あれば取り直さずに使い回す（無ければ None）。"""
    value = os.environ.get(ACEMUSIC_SEED_ENV)
    if not value:
        return None
    path = Path(value)
    return path if path.is_dir() else None


def _fetch_verified(url: str, target: Path, sha256: str) -> None:
    """url を target へ取り、SHA-256 が固定した値と違えば捨てる。"""
    import urllib.request

    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as reply, target.open("wb") as out:  # noqa: S310 - 固定の https URL
        while True:
            chunk = reply.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != sha256:
        target.unlink(missing_ok=True)
        raise SetupError(f"checksum mismatch for {url}: got {digest.hexdigest()}, expected {sha256}")


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _supertonic_model_dir(settings: Settings) -> Path:
    owned_root = settings.data_dir.resolve()
    root = settings.models_dir / "supertonic-3"
    if root.resolve() != owned_root / "models" / "supertonic-3":
        raise SetupError("Supertonic model directory must stay inside SonicForge storage")
    return root


def _verified_supertonic_models(root: Path) -> bool:
    try:
        for name, (size, digest) in SUPERTONIC_FILES.items():
            target = root / name
            if target.resolve() != root.resolve() / name:
                return False
            if not target.is_file() or target.stat().st_size != size or _sha256_of(target) != digest:
                return False
        return True
    except (OSError, RuntimeError):
        return False


async def _download_supertonic_file(client, name: str, path: Path, size: int, sha256: str) -> None:
    # All path components here come from the constant manifest, not request parameters.
    url = f"https://huggingface.co/{SUPERTONIC_MODEL}/resolve/{SUPERTONIC_REVISION}/{name}"
    path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    written = 0
    async with client.stream("GET", url) as response:
        response.raise_for_status()
        with path.open("xb") as out:
            async for chunk in response.aiter_bytes(1024 * 1024):
                written += len(chunk)
                if written > size:
                    raise SetupError(f"Supertonic artifact exceeds expected size: {name}")
                digest.update(chunk)
                out.write(chunk)
    if written != size or digest.hexdigest() != sha256:
        raise SetupError(f"Supertonic artifact does not match the pinned digest: {name}")


async def _install_supertonic_models(settings: Settings) -> list[dict]:
    import httpx

    target = _supertonic_model_dir(settings)
    # Never replace an existing unknown tree containing unverified data or symlinks.
    if target.exists() or target.is_symlink():
        if not await asyncio.to_thread(_verified_supertonic_models, target):
            raise SetupError("Existing Supertonic model directory did not verify; nothing was overwritten")
    else:
        stage = target.parent / f".supertonic-stage-{uuid.uuid4().hex}"
        stage.mkdir(parents=False, exist_ok=False)
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=60) as client:
                for name, (size, digest) in SUPERTONIC_FILES.items():
                    await _download_supertonic_file(client, name, stage / name, size, digest)
            if target.exists() or target.is_symlink():
                raise SetupError("Another operation installed a Supertonic model directory; no files were overwritten")
            stage.rename(target)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
    return [{
        "repo": SUPERTONIC_MODEL, "revision": SUPERTONIC_REVISION, "snapshot": str(target),
        "source": f"https://huggingface.co/{SUPERTONIC_MODEL}", "license": "openrail-m",
        "license_url": SUPERTONIC_LICENSE_URL,
    }]


def _extract_acemusic_binary(archive: Path, target: Path) -> None:
    """tar.gz から実行ファイル `acemusic` だけを取り出す。ほかの名前・種類は読まない。"""
    import tarfile

    with tarfile.open(archive, "r:gz") as tar:
        member = next((m for m in tar.getmembers() if m.name in {"acemusic", "./acemusic"} and m.isfile()), None)
        if member is None:
            raise SetupError("the acemusic archive does not contain the acemusic program")
        source = tar.extractfile(member)
        if source is None:
            raise SetupError("the acemusic archive could not be read")
        target.parent.mkdir(parents=True, exist_ok=True)
        with source, target.open("wb") as out:
            shutil.copyfileobj(source, out)
    target.chmod(0o755)


async def _acemusic_uv(settings: Settings, env: dict[str, str]) -> str:
    """uv の場所。PATH に無ければ、固定した版を専用の venv へ入れて使う（sudo を使わない）。"""
    found = shutil.which("uv")
    if found:
        return found
    boot = settings.cache_dir / "uv-boot"
    uv = boot / "bin/uv"
    if not uv.exists():
        await _run_process([_runtime_bootstrap_python(), "-m", "venv", str(boot)], env=env)
        await _run_process([str(boot / "bin/pip"), "install", ACEMUSIC_UV], env=env)
    return str(uv)


async def _acemusic_checkout(source: Path, seed: Path | None, env: dict[str, str]) -> None:
    """上流のコードを固定した commit で取り出す。seed があればそこから写し、無ければ GitHub から取る。"""
    git = shutil.which("git")
    if git is None:
        raise SetupError("git is required to provision the ACE Music runtime")
    seed_repo = seed / "repo" if seed else None
    if seed_repo and (seed_repo / ".git").exists():
        await _run_process([git, "clone", "--no-checkout", str(seed_repo), str(source)], env=env)
    else:
        source.mkdir(parents=True, exist_ok=True)
        await _run_process([git, "init", "-q", str(source)], env=env)
        await _run_process([git, "-C", str(source), "remote", "add", "origin", ACEMUSIC_REPO_URL], env=env)
        await _run_process([git, "-C", str(source), "fetch", "--depth", "1", "origin", ACEMUSIC_COMMIT], env=env)
    await _run_process([git, "-C", str(source), "checkout", "-q", "--detach", ACEMUSIC_COMMIT], env=env)
    head = (await _run_process([git, "-C", str(source), "rev-parse", "HEAD"], env=env, capture=True)).strip()
    if head != ACEMUSIC_COMMIT:
        raise SetupError(f"ACE Music source is at {head}, expected {ACEMUSIC_COMMIT}")


async def _provision_acemusic(
    settings: Settings, spec: RuntimeSpec, staging: Path, env: dict[str, str]
) -> list[dict]:
    """ACE Music v1 Flash の runtime: uv の venv（Python 3.14・vLLM の ROCm 版）+ Rust の実行ファイル + 重み。

    ほかの runtime（torch 2.10 など）とは混ぜない。別の venv に、公式の手順
    （docs/INSTALL.md の「Linux with an AMD GPU」）どおりに入れる:
        uv venv --python 3.14
        uv pip install vllm==... --extra-index-url ...   （requirements.txt）
        uv sync --inexact                                  （上流のコード。--no-editable で venv に閉じる）
    seed（SONICFORGE_ACEMUSIC_SEED_DIR）があれば uv のキャッシュ・コードの写し・実行ファイル・重みを
    そこから使い回す。vLLM の wheel だけで 10GB を超え、取り直しは遅い。
    """
    seed = _acemusic_seed()
    uv_env = dict(env)
    seed_cache = seed / "uvcache" if seed else None
    uv_env["UV_CACHE_DIR"] = str(seed_cache if seed_cache and seed_cache.is_dir() else settings.cache_dir / "uv")
    uv_env["UV_PROJECT_ENVIRONMENT"] = str(staging)
    # 上流の uv.lock の解決に任せず、vLLM が連れてきた ROCm 版の torch を壊さない。
    uv_env.pop("VIRTUAL_ENV", None)
    uv = await _acemusic_uv(settings, env)
    python = staging / "bin/python"
    source = staging.parent / f"{staging.name}-src"
    try:
        await _run_process([uv, "venv", "--python", ACEMUSIC_PYTHON_VERSION, str(staging)], env=uv_env)
        await _run_process(
            [uv, "pip", "install", "--python", str(python), "-r", str(spec.requirements)], env=uv_env
        )
        await _acemusic_checkout(source, seed, env)
        await _run_process(
            [uv, "sync", "--inexact", "--no-editable", "--project", str(source), "--python", str(python)],
            env=uv_env,
        )
    finally:
        shutil.rmtree(source, ignore_errors=True)

    # 実行ファイル。release の tar.gz を固定した SHA-256 で確かめてから取り出す。
    archive = staging.parent / f"{staging.name}-acemusic.tar.gz"
    try:
        local = seed / "dl" / "acemusic-linux-x86_64.tar.gz" if seed else None
        if local and local.is_file() and _sha256_of(local) == ACEMUSIC_BINARY_SHA256:
            shutil.copyfile(local, archive)
        else:
            await asyncio.to_thread(_fetch_verified, ACEMUSIC_BINARY_URL, archive, ACEMUSIC_BINARY_SHA256)
        _extract_acemusic_binary(archive, staging / "bin/acemusic")
    finally:
        archive.unlink(missing_ok=True)

    # smoke: import と、実行ファイルが起動すること。GPU は使わない（重みは読まない）。
    if spec.smoke_imports:
        code = "import importlib,sys; [importlib.import_module(x) for x in sys.argv[1:]]"
        await _run_process([str(python), "-c", code, *spec.smoke_imports], env=env)
    version = await _run_process([str(staging / "bin/acemusic"), "--version"], env=env, capture=True)
    if "acemusic" not in version.lower():
        raise SetupError("the acemusic program did not report its version")
    await _run_process([str(staging / "bin/acemusic"), "hardware", "--json"], env=env, capture=True)

    models: list[dict] = []
    if os.environ.get("SONICFORGE_SETUP_SKIP_MODEL_PREFETCH") == "1":
        return models
    destination = settings.models_dir / "acemusic"
    if seed and (seed / "models" / "lm").is_dir() and not (destination / "lm").exists():
        partial = destination.with_name(destination.name + ".partial")
        shutil.rmtree(partial, ignore_errors=True)
        partial.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.copytree, seed / "models", partial)
        shutil.rmtree(destination, ignore_errors=True)
        partial.rename(destination)
    destination.mkdir(parents=True, exist_ok=True)
    # 足りない分と欠けたファイルだけを取る（長さと SHA-256 が hub の一覧と合ったものは取り直さない）。
    config = settings.cache_dir / "acemusic" / "xdg-config"
    config.mkdir(parents=True, exist_ok=True)
    download_env = {**env, "XDG_CONFIG_HOME": str(config)}
    await _run_process(
        [str(staging / "bin/acemusic"), "download", "--models", str(destination),
         "--source", "huggingface", "--json", "--quiet"],
        env=download_env,
        capture=True,
    )
    folders = sorted(item.name for item in destination.iterdir() if item.is_dir())
    for needed in ("lm", "dit", "decoder"):
        if needed not in folders:
            raise SetupError(f"ACE Music model folder is missing: {needed}")
    models.append({
        "model": ACEMUSIC_MODEL,
        "path": str(destination),
        "folders": folders,
        "source": ACEMUSIC_MODEL_URL,
        "license": ACEMUSIC_LICENSE_ID,
    })
    return models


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
    try:
        if spec.installer == "acemusic":
            models = await _provision_acemusic(settings, spec, staging, env)
        else:
            models = await _provision_pip_runtime(settings, spec, staging, env)
        meta = {
            "runtime_id": spec.runtime_id,
            "backend": detect_backend(),
            "requirements_sha256": hashlib.sha256(spec.requirements.read_bytes()).hexdigest(),
            "fingerprint": fingerprint,
            "sources": acemusic_sources() if spec.installer == "acemusic" else list(spec.extra_install),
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
    if reason := _retired_setup_reason(profile, explicit):
        raise SetupError(reason)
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
        previous = session.get(SetupComponent, spec.component)
        keep_ready = previous is not None and effective_state(previous) == "available"
        # 別 staging で入れ直す間に、動いている実行環境の readiness を消さない。
        # ダウンロード失敗や中止は Job に出す。手元の既存環境はそのまま使える。
        if not keep_ready:
            _upsert(session, spec.component, "installing", {"runtime_id": spec.runtime_id})
        try:
            if progress:
                await progress(index / len(specs), f"Installing {spec.component}")
            result = await _build_runtime(settings, spec)
        except asyncio.CancelledError:
            if not keep_ready:
                _upsert(
                    session,
                    spec.component,
                    "missing",
                    {"runtime_id": spec.runtime_id, "canceled": True},
                )
            raise
        except Exception as exc:
            if not keep_ready:
                _upsert(session, spec.component, "error", {"error": str(exc)[:300]})
            raise
        component_results.setdefault(spec.component, []).append(result)
        if not any(other.component == spec.component for other in specs[index + 1 :]):
            gathered = component_results[spec.component]
            detail = gathered[0] if len(gathered) == 1 else {"runtimes": gathered}
            _upsert(session, spec.component, "available", detail)
            if spec.component == "music":
                # 新しい音楽が使えるので、ACE-Step の実行環境と重みを片付ける。
                purge_legacy_music(settings)
        results.append({"component": spec.component, **result})
    if progress:
        await progress(1.0, "Setup complete")
    return {"profile": profile, "components": results}
