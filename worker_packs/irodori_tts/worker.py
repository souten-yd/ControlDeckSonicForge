"""Irodori-TTS v4.1-Small の worker（日本語の読み上げ、48kHz）。

上流: https://github.com/Aratako/Irodori-TTS（MIT）
重み: Aratako/Irodori-TTS-v4.1-Small と codec の Aratako/Semantic-DACVAE-Japanese-32dim
（版は sonicforge.setup.MODEL_REVISIONS で固定）

できること:
- 文だけ（参照なし）で読む。input.emotion / style に日本語の自然文を書くと、
  声と言い方の注文（caption）として渡す。
- 保存した声（voice_id）に見本の音があれば、それを参照にして同じ声で読む
  （Qwen3-TTS で作った声もそのまま使える）。感情別の見本があれば、その感情の見本を使う。

日本語専用。英語の文は読めない（上流の Limitations）。

GPU では DiT を bf16 で動かす。gfx1201 は fp32 の大きな matmul が黙って壊れる
（M > 2^19）ので fp32 にしない。codec は上流の既定どおり CPU の fp32 で復号する。
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path

MODEL_ID = "Aratako/Irodori-TTS-v4.1-Small"
MODEL_REVISION = "2b28324dc263ed5e6638b3cf3dd94c82ead07b4b"
CODEC_ID = "Aratako/Semantic-DACVAE-Japanese-32dim"
CODEC_REVISION = "47376ee24834d7a05a48ebabfe3cde29b3c5e214"
# 品質ごとの段数。None は checkpoint の推奨（v4.1-Small は 40）。
STEPS = {"fast": 24, "balanced": None, "quality": None}

def _parent_death_guard() -> None:
    """親（SonicForge）が落ちたら一緒に終わる。常駐する worker が取り残されて
    VRAM を握り続けないようにする（qwen_tts の worker と同じ）。"""
    if sys.platform != "linux":
        return
    import ctypes
    import signal

    parent = os.getppid()
    try:
        libc = ctypes.CDLL(None)
        if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
            return
    except Exception:
        return
    if os.getppid() != parent:
        os.kill(os.getpid(), signal.SIGTERM)


_parent_death_guard()
_KANA_OR_KANJI = re.compile(r"[぀-ヿ㐀-鿿]")
_RUNTIMES: dict[tuple, object] = {}


def _emit(event: dict) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


def _snapshot(repo: str, revision: str) -> Path:
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(repo_id=repo, revision=revision, local_files_only=True))


def _resolve_device(requested: str) -> str:
    if requested not in {"auto", ""}:
        return requested
    with redirect_stdout(sys.stderr):
        import torch

    return "cuda" if torch.cuda.is_available() else "cpu"


def _load_with_soundfile(path, *args, **kwargs):
    """torchaudio.load の代わり。torchaudio 2.10 の load は torchcodec（FFmpeg）を要るが、
    この runtime には入れていない。見本の音は wav/flac/ogg なので soundfile で読める。

    実測 2026-12-07: 見本を参照にすると「TorchCodec is required for load_with_torchcodec」
    で落ちた（上流の _load_audio は RuntimeError しか拾わない）。
    """
    import soundfile as sf
    import torch

    data, rate = sf.read(str(path), dtype="float32", always_2d=True)
    return torch.from_numpy(data.T.copy()), int(rate)


def _runtime(device: str):
    precision = "bf16" if device != "cpu" else "fp32"
    key = (device, precision)
    cached = _RUNTIMES.get(key)
    if cached is not None:
        return cached
    with redirect_stdout(sys.stderr):
        import torchaudio

        torchaudio.load = _load_with_soundfile
        from irodori_tts.inference_runtime import InferenceRuntime, RuntimeKey

        checkpoint = _snapshot(MODEL_ID, MODEL_REVISION) / "model.safetensors"
        codec = _snapshot(CODEC_ID, CODEC_REVISION) / "weights.pth"
        runtime = InferenceRuntime.from_key(
            RuntimeKey(
                checkpoint=str(checkpoint),
                model_device=device,
                codec_repo=str(codec),
                model_precision=precision,
                codec_device="cpu",
                codec_precision="fp32",
            )
        )
    _RUNTIMES[key] = runtime
    return runtime


def reference_for(voice: dict | None, emotion_label: str | None) -> str | None:
    """保存した声から参照に使う見本の音を選ぶ。無ければ None。

    感情別の見本があれば、その感情のものを使う。当たらなければ平静（neutral）、
    それも無ければ声を作ったときの見本。
    """
    if not isinstance(voice, dict):
        return None
    recipe = voice.get("recipe") or {}
    references = recipe.get("references")
    if isinstance(references, dict) and references:
        for label in (emotion_label, "neutral"):
            entry = references.get(label) if label else None
            if isinstance(entry, dict) and entry.get("audio"):
                return str(entry["audio"])
        first = next(iter(references.values()))
        if isinstance(first, dict) and first.get("audio"):
            return str(first["audio"])
    audio = recipe.get("reference_audio")
    return str(audio) if isinstance(audio, str) and audio else None


def caption_for(inp: dict, has_reference: bool) -> str | None:
    """言い方の注文（caption）。日本語の自然文のときだけ渡す。

    上流の caption は日本語で学習されている。英語の注文文（Qwen3-TTS の声の
    description など）を渡しても効かないうえ、参照音と食い違うと崩れる
    （上流の Limitations: Conditioning Conflicts）ので渡さない。
    """
    raw = inp.get("emotion") or inp.get("style") or ""
    if isinstance(raw, dict):
        # 画面の旧い形（{"preset": ..., "instruction": ...}）。注文文だけを見る。
        raw = raw.get("instruction") or ""
    text = str(raw).strip()
    if not text or not _KANA_OR_KANJI.search(text):
        return None
    if has_reference and text in {"neutral", "joy", "anger", "sorrow"}:
        return None
    return text


def handle(payload: dict) -> None:
    request = payload["request"]
    work = Path(payload["work_dir"])
    work.mkdir(parents=True, exist_ok=True)
    inp = request.get("input", {})
    text = str(inp.get("text") or "").strip()
    if not text:
        raise ValueError("speech synthesis requires input.text")
    if request.get("content_language") == "en" or not _KANA_OR_KANJI.search(text):
        raise ValueError(
            "Irodori-TTS reads Japanese only; use tts.qwen3 for English text"
        )
    voice = inp.get("_internal_voice")
    reference = reference_for(voice, inp.get("_internal_emotion_label"))
    caption = caption_for(inp, reference is not None)
    seed = request.get("seed")
    if seed is None:
        seed = int.from_bytes(os.urandom(4), "little") & 0x7FFFFFFF
    steps = STEPS.get(str(request.get("quality") or "balanced"))
    device = _resolve_device(str(request.get("routing", {}).get("device") or "auto"))

    _emit({"type": "progress", "progress": 0.05, "message": "Loading Irodori-TTS"})
    started = time.monotonic()
    runtime = _runtime(device)
    loaded = time.monotonic()
    _emit({"type": "progress", "progress": 0.3, "message": "Synthesizing speech"})
    with redirect_stdout(sys.stderr):
        import soundfile as sf
        import torch
        from irodori_tts.inference_runtime import SamplingRequest

        if device != "cpu":
            torch.cuda.reset_peak_memory_stats()  # 常駐する worker でも 1 件ごとの山を測る
        result = runtime.synthesize(
            SamplingRequest(
                text=text,
                caption=caption,
                ref_wav=reference,
                no_ref=reference is None,
                num_steps=steps,
                seed=int(seed),
            ),
            log_fn=None,
        )
        peak_vram = (
            int(torch.cuda.max_memory_allocated()) if device != "cpu" else None
        )
    audio = result.audio.detach().float().cpu()
    if audio.ndim == 2:
        audio = audio.mean(dim=0) if audio.shape[0] <= 2 else audio[:, 0]
    wav = audio.numpy()
    sample_rate = int(result.sample_rate)
    out = work / "output.wav"
    sf.write(out, wav, sample_rate, subtype="PCM_24")
    finished = time.monotonic()
    result_payload = {
        "duration_sec": round(len(wav) / sample_rate, 3),
        "sample_rate": sample_rate,
        "device": device,
        "seed": int(result.used_seed),
        "caption": caption,
        "voice_reference": bool(reference),
        "load_sec": round(loaded - started, 2),
        "generate_sec": round(finished - loaded, 2),
        "watermarked": bool(getattr(getattr(runtime, "watermarker", None), "ready", False)),
        "filename": "speech.wav",
    }
    if isinstance(voice, dict):
        result_payload["voice_id"] = voice.get("id")
    if peak_vram is not None:
        result_payload["peak_vram_bytes"] = peak_vram
    _emit({
        "type": "result",
        "engine_id": "tts.irodori",
        "engine_version": "4.1-small",
        "model_id": MODEL_ID,
        "model_revision": MODEL_REVISION,
        "model_license_id": "MIT",
        "output_path": str(out),
        "payload": result_payload,
    })


def main() -> None:
    while True:
        raw = sys.stdin.readline()
        if not raw:
            return
        if not raw.strip():
            continue
        try:
            payload = json.loads(raw)
            if payload.get("type") == "shutdown":
                return
            handle(payload)
        except Exception as exc:  # noqa: BLE001 - worker は理由を返して次を待つ
            _emit({"type": "error", "message": str(exc)[:2000]})


if __name__ == "__main__":
    main()
