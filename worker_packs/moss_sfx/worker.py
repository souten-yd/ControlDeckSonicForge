"""MOSS-SoundEffect v2.0 の worker（効果音・環境音、48kHz）。

上流: https://github.com/OpenMOSS/MOSS-TTS/tree/main/moss_soundeffect_v2（Apache-2.0）
重み: OpenMOSS-Team/MOSS-SoundEffect-v2.0（版は sonicforge.setup.MODEL_REVISIONS で固定）

通信は他の worker と同じ JSON-lines。stdout は通信路なので、上流の出力は stderr へ寄せる。

GPU（ROCm）で bf16 にして動かす。上流は DiT を torch.compile + CUDA Graph で包むが、
ROCm で確かめていないので既定では切る（上流の README も TorchDynamo の不具合には
TORCHDYNAMO_DISABLE=1 を案内している）。SONICFORGE_MOSS_COMPILE=1 で戻せる。
"""

from __future__ import annotations

import json
import os
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path

if os.environ.get("SONICFORGE_MOSS_COMPILE") != "1":
    os.environ.setdefault("TORCHDYNAMO_DISABLE", "1")

MODEL_ID = "OpenMOSS-Team/MOSS-SoundEffect-v2.0"
MODEL_REVISION = "517659da401f2702565ddafda9379efc7ccfc6ab"
MAX_SECONDS = 30.0
MIN_SECONDS = 0.5
# 品質ごとの解法の段数。上流の推奨は 100。少なくすると速いが、
# 段数と出来の関係は docs/19-hq-audio-models.md の実測を見て決めている。
STEPS = {"fast": 50, "balanced": 100, "quality": 100}
CFG_SCALE = 4.0
SIGMA_SHIFT = 5.0

# 後ろの無音を落とす閾値（stable_audio3 の worker と同じ考え方）。
SILENCE_RATIO = 0.01
SILENCE_WINDOW_SEC = 0.01
SILENCE_KEEP_SEC = 0.05
MIN_KEPT_SEC = 0.05
# 書き出す前の山の上限（-1 dBFS）。MOSS の VAE の出力は ±1 を超えることがあり、
# 24bit の整数へ書くと超えた分が切れる（実測 2026-12-07: CPU 100 段の base_artillery
# が標本の山 0.0 dBFS に張り付いた）。超えたときだけ全体を下げ、形は変えない。
PEAK_CEILING = 10 ** (-1 / 20)

_PIPELINES: dict[tuple[str, str], object] = {}


def _emit(event: dict) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


def trim_trailing_silence(audio, sample_rate: int):
    """後ろの無音を落とす。落とした秒数を返す。先頭は触らない。"""
    import numpy as np

    mono = audio if getattr(audio, "ndim", 1) == 1 else audio.mean(axis=1)
    peak = float(np.abs(mono).max()) if mono.size else 0.0
    if peak <= 0:
        return audio, 0.0
    window = max(1, int(SILENCE_WINDOW_SEC * sample_rate))
    threshold = peak * SILENCE_RATIO
    end = len(mono)
    while end > window:
        block = mono[end - window:end]
        if float(np.sqrt((block.astype("float64") ** 2).mean())) > threshold:
            break
        end -= window
    keep = min(len(mono), end + int(SILENCE_KEEP_SEC * sample_rate))
    keep = max(keep, int(MIN_KEPT_SEC * sample_rate))
    if keep >= len(mono):
        return audio, 0.0
    return audio[:keep], (len(mono) - keep) / sample_rate


def limit_peak(audio):
    """山が PEAK_CEILING を超えていれば全体を下げる。下げた dB を返す（超えなければ 0）。"""
    import numpy as np

    peak = float(np.abs(audio).max()) if audio.size else 0.0
    if peak <= PEAK_CEILING:
        return audio, 0.0
    gain = PEAK_CEILING / peak
    return (audio * gain).astype("float32"), round(float(20 * np.log10(gain)), 2)


def _model_dir() -> str:
    """固定した版の snapshot を手元から探す。取得はしない（整備で済ませてある）。"""
    from huggingface_hub import snapshot_download

    return snapshot_download(
        repo_id=MODEL_ID, revision=MODEL_REVISION, local_files_only=True
    )


def _pipeline(device: str):
    key = (MODEL_ID, device)
    cached = _PIPELINES.get(key)
    if cached is not None:
        return cached
    with redirect_stdout(sys.stderr):
        import torch
        from moss_soundeffect_v2 import MossSoundEffectPipeline

        # bf16 で載せる。gfx1201 は fp32 の大きな matmul が黙って壊れる
        # （M > 2^19）。上流も推論は bf16 の autocast で回す。
        pipe = MossSoundEffectPipeline.from_pretrained(
            _model_dir(), torch_dtype=torch.bfloat16, device=device
        )
    _PIPELINES[key] = pipe
    return pipe


def _resolve_device(requested: str) -> str:
    if requested not in {"auto", ""}:
        return requested
    with redirect_stdout(sys.stderr):
        import torch

    return "cuda" if torch.cuda.is_available() else "cpu"


def handle(payload: dict) -> None:
    request = payload["request"]
    work = Path(payload["work_dir"])
    work.mkdir(parents=True, exist_ok=True)
    task = request.get("task", "audio.sfx.generate")
    inp = request.get("input", {})
    user_prompt = str(inp.get("prompt") or inp.get("description") or "").strip()
    prompt = str(inp.get("_internal_engine_prompt") or user_prompt).strip()
    if not prompt:
        raise ValueError("SFX generation requires input.prompt or input.description")
    duration = float(inp.get("duration_sec") or 3.0)
    if not MIN_SECONDS <= duration <= MAX_SECONDS:
        raise ValueError(
            f"MOSS-SoundEffect makes {MIN_SECONDS:g} to {MAX_SECONDS:g} seconds"
        )
    steps = STEPS.get(str(request.get("quality") or "balanced"), STEPS["balanced"])
    if os.environ.get("SONICFORGE_MOSS_STEPS"):
        # 段数と出来の関係を測るためだけの上書き（運用では使わない）。
        steps = max(1, int(os.environ["SONICFORGE_MOSS_STEPS"]))
    seed = request.get("seed")
    if seed is None:
        seed = int.from_bytes(os.urandom(4), "little") & 0x7FFFFFFF
    device = _resolve_device(str(request.get("routing", {}).get("device") or "auto"))

    _emit({"type": "progress", "progress": 0.05, "message": "Loading MOSS-SoundEffect"})
    started = time.monotonic()
    pipe = _pipeline(device)
    loaded = time.monotonic()

    def progress_bar(iterable, *args, **kwargs):
        items = list(iterable)
        total = max(1, len(items))
        for index, item in enumerate(items):
            if index % 10 == 0:
                _emit({
                    "type": "progress",
                    "progress": round(0.1 + 0.8 * index / total, 3),
                    "message": "Generating sound effect",
                })
            yield item

    with redirect_stdout(sys.stderr):
        import numpy as np
        import soundfile as sf
        import torch

        if device != "cpu":
            torch.cuda.reset_peak_memory_stats()  # 常駐する worker でも 1 件ごとの山を測る
        audio = pipe(
            prompt=prompt,
            seconds=duration,
            num_inference_steps=steps,
            cfg_scale=CFG_SCALE,
            sigma_shift=SIGMA_SHIFT,
            seed=int(seed),
            progress_bar_cmd=progress_bar,
        )
        peak_vram = (
            int(torch.cuda.max_memory_allocated()) if device != "cpu" else None
        )
    wav = audio.detach().float().cpu().numpy()
    if wav.ndim == 3:
        wav = wav[0]
    if wav.ndim == 2:
        wav = wav.T  # (T, C)
    if wav.ndim == 2 and wav.shape[1] == 1:
        wav = wav[:, 0]
    wav = np.nan_to_num(wav.astype("float32"))
    sample_rate = int(getattr(pipe, "sample_rate", 48000))
    trimmed_sec = 0.0
    if task == "audio.sfx.generate":
        # 単発の効果音は後ろの無音を落とす。環境音は途切れず続くものなので触らない。
        wav, trimmed_sec = trim_trailing_silence(wav, sample_rate)
    wav, gain_db = limit_peak(wav)
    out = work / "output.wav"
    sf.write(out, wav, sample_rate, subtype="PCM_24")
    finished = time.monotonic()
    result_payload = {
        "duration_requested": duration,
        "duration_sec": round(len(wav) / sample_rate, 3),
        "trimmed_tail_sec": round(trimmed_sec, 3),
        "peak_gain_db": gain_db,
        "device": device,
        "sample_rate": sample_rate,
        "steps": steps,
        "seed": int(seed),
        "load_sec": round(loaded - started, 2),
        "generate_sec": round(finished - loaded, 2),
        "filename": "sfx.wav" if task == "audio.sfx.generate" else "ambience.wav",
    }
    if peak_vram is not None:
        result_payload["peak_vram_bytes"] = peak_vram
    normalization = inp.get("_internal_prompt_normalization")
    if isinstance(normalization, dict):
        result_payload["prompt_normalization"] = normalization
    _emit({
        "type": "result",
        "engine_id": "audio.moss-sfx",
        "engine_version": "2.0",
        "model_id": MODEL_ID,
        "model_revision": MODEL_REVISION,
        "model_license_id": "Apache-2.0",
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
