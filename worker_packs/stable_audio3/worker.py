from __future__ import annotations

import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path

# 読み込んだモデルを持ち続ける。効果音を続けて何本も作るとき、1 本ごとに
# プロセスを起こし直すと毎回読み直すことになる。呼び出し側が stdin を開いた
# ままにしている間は、ここで抱えたものを使い回す。
_MODELS: dict[tuple[str, str], object] = {}


# 後ろの無音を落とすときの閾値。尖頭に対する比で見る。
#
# モデルは「指定 + 6 秒」を作ってから先頭の指定秒を切り出すので、2 秒で頼むと
# 音は前半で終わり、後ろに無音が残る（実測 2026-09-15: 2 秒指定で 1.00 秒、
# 3 秒指定で 2.40 秒が無音）。短い効果音は「短く頼む」のではなく、こうして
# 得る。短く頼むと音が立ち上がる前の過渡部分だけが返り、飽和した雑音になる。
SILENCE_RATIO = 0.01          # 尖頭の 1%（約 -40 dB）を下回れば無音とみなす
SILENCE_WINDOW_SEC = 0.01     # 判定の窓
SILENCE_KEEP_SEC = 0.05       # 減衰を切らないよう、無音の手前を少し残す
MIN_KEPT_SEC = 0.05           # 全部無音に見えても、これだけは残す
# 書き出す前の山の上限（-1 dBFS）。モデルの出力は ±1 を超えることがあり、そのまま
# 16bit で書くと超えた分が切れて歪む（実測 2026-12-07: 重い効果音 10 本のうち 4 本で
# 標本が満値に張り付いた。base_destroy は 575 標本）。超えたときだけ全体を下げる。
PEAK_CEILING = 10 ** (-1 / 20)


class _KeepOvers:
    """上流の generate の最後の `clamp(-1, 1)` だけを外す間の文脈。

    stable_audio_3 の StableAudio.generate は復号した波形を `clamp(-1, 1)` して返す
    （model.py。生成の道で -1〜1 の clamp はここだけ。他は gradio の画面と学習の
    データ読み）。超えた所を平らに切るので、あとで音量を下げても歪みは残る。
    この間だけ float32 の 3 次元の波形への clamp(-1, 1) を素通しにし、山は
    _limit_peak で全体を下げて収める。
    """

    def __enter__(self):
        import torch

        self._torch = torch
        self._original = torch.Tensor.clamp
        original = self._original

        def clamp(tensor, *args, **kwargs):
            if (
                args == (-1, 1)
                and not kwargs
                and tensor.dtype == torch.float32
                and tensor.dim() == 3
            ):
                return tensor
            return original(tensor, *args, **kwargs)

        torch.Tensor.clamp = clamp
        return self

    def __exit__(self, *exc):
        self._torch.Tensor.clamp = self._original
        return False


def _limit_peak(audio):
    """山が PEAK_CEILING を超えていれば全体を下げる。下げた dB を返す（超えなければ 0）。"""
    import numpy as np

    peak = float(np.abs(audio).max()) if getattr(audio, "size", 0) else 0.0
    if peak <= PEAK_CEILING:
        return audio, 0.0
    gain = PEAK_CEILING / peak
    return (audio * gain).astype("float32"), round(float(20 * np.log10(gain)), 2)


def _trim_trailing_silence(audio, sample_rate: int):
    """後ろの無音を落とす。落とした秒数を返す。

    先頭は触らない。頭の無音は鳴らし始めの遅れになるが、それを落とすかどうかは
    別の判断（ここで黙って変えない）。
    """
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
    trimmed = (len(mono) - keep) / sample_rate
    return audio[:keep], trimmed


def _emit(event: dict) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


def _model(model_name: str, device: str):
    key = (model_name, device)
    cached = _MODELS.get(key)
    if cached is not None:
        return cached
    # import そのものが stdout へ書く（flash_attn が無いときの案内など）。
    # stdout は JSON-lines の通信路なので、import ごと stderr へ寄せる。
    with redirect_stdout(sys.stderr):
        from stable_audio_3 import StableAudioModel

        value = StableAudioModel.from_pretrained(model_name, device=device)
    _MODELS[key] = value
    return value


def handle(payload: dict) -> None:
    request = payload["request"]
    work = Path(payload["work_dir"])
    work.mkdir(parents=True, exist_ok=True)
    _emit(
        {
            "type": "progress",
            "progress": 0.08,
            "message": "Loading Stable Audio 3 Small-SFX",
        }
    )

    # Upstream emits optional-acceleration diagnostics on stdout. Stdout is the
    # SonicForge JSON-lines protocol, so isolate all upstream chatter on stderr.
    with redirect_stdout(sys.stderr):
        import soundfile as sf

    inp = request.get("input", {})
    user_prompt = str(inp.get("prompt") or inp.get("description") or "").strip()
    prompt = str(inp.get("_internal_engine_prompt") or user_prompt).strip()
    if not prompt:
        raise ValueError("SFX generation requires input.prompt or input.description")
    duration = float(inp.get("duration_sec") or 3.0)
    if not 0.1 <= duration <= 120:
        raise ValueError("duration_sec must be between 0.1 and 120 seconds")
    model_name = request.get("routing", {}).get("model") or os.environ.get(
        "SONICFORGE_STABLE_AUDIO_MODEL", "small-sfx"
    )
    requested_device = request.get("routing", {}).get("device") or "auto"
    # Small-SFX is the conservative baseline. Upstream documents it as a CPU
    # model; do not silently treat torch HIP's `cuda` compatibility name as
    # evidence that this path is validated on ROCm.
    device = "cpu" if requested_device in {"auto", "cpu"} else requested_device
    if (
        device != "cpu"
        and model_name == "small-sfx"
        and os.environ.get("SONICFORGE_ALLOW_EXPERIMENTAL_AUDIO_GPU") != "1"
    ):
        raise ValueError(
            "GPU Small-SFX is experimental; use CPU or explicitly enable the experimental route"
        )
    model = _model(model_name, device)
    _emit(
        {
            "type": "progress",
            "progress": 0.5,
            "message": "Generating sound effect",
        }
    )
    with redirect_stdout(sys.stderr), _KeepOvers():
        audio = model.generate(
            prompt=prompt,
            duration=duration,
            steps=8,
            seed=request.get("seed", -1) if request.get("seed") is not None else -1,
            batch_size=1,
        )
    if hasattr(audio, "detach"):
        audio = audio.detach().float().cpu().numpy()
    if getattr(audio, "ndim", 0) == 3:
        audio = audio[0]
    if getattr(audio, "ndim", 0) == 2 and audio.shape[0] <= 2:
        audio = audio.T
    upstream_model = getattr(model, "model", None)
    sample_rate = int(
        getattr(upstream_model, "sample_rate", None)
        or getattr(model, "sample_rate", None)
        or 44100
    )
    audio, trimmed_sec = _trim_trailing_silence(audio, sample_rate)
    audio, gain_db = _limit_peak(audio)
    out = work / "output.wav"
    sf.write(out, audio, sample_rate)
    normalization = inp.get("_internal_prompt_normalization")
    result_payload = {
        "duration_requested": duration,
        # 後ろの無音を落としたので、頼んだ長さとは違う。実際の長さを返す。
        "duration_sec": round(len(audio) / sample_rate, 3),
        "trimmed_tail_sec": round(trimmed_sec, 3),
        "peak_gain_db": gain_db,
        "device": device,
        "sample_rate": sample_rate,
        "filename": "sfx.wav",
    }
    if isinstance(normalization, dict):
        result_payload["prompt_normalization"] = normalization
    _emit(
        {
            "type": "result",
            "engine_id": "audio.stable-audio-3",
            "engine_version": "0.1.0",
            "model_id": model_name,
            "model_license_id": "Stability-AI-Community",
            "output_path": str(out),
            "payload": result_payload,
        }
    )


def main() -> None:
    # readline を使う。`for raw in sys.stdin` は先読みバッファが埋まるか EOF まで
    # 1 行目を返さないので、stdin を開いたまま次の要求を待つ使い方（モデルを
    # 載せたままの常駐）だと止まる。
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
        except Exception as exc:
            _emit({"type": "error", "message": str(exc)[:2000]})


if __name__ == "__main__":
    main()
