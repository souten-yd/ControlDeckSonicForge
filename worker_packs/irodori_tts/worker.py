"""Irodori-TTS の worker（日本語の読み上げ、48kHz）。

上流: https://github.com/Aratako/Irodori-TTS（MIT）
重み（routing.model で選ぶ。版は sonicforge.setup.MODEL_REVISIONS と同じ値で固定）:
- voicedesign-v3（既定）: Aratako/Irodori-TTS-600M-v3-VoiceDesign（MIT）。文・見本の声・注文文の 3 本立て
- v4.1-small: Aratako/Irodori-TTS-v4.1-Small（MIT）
codec は Aratako/Semantic-DACVAE-Japanese-32dim（MIT）。

できること:
- (a) 説明文で読む: 文だけ（参照なし）で、input.emotion / style または保存した声の
  説明（recipe.design_instruction）に日本語の自然文を書くと、声と言い方の注文（caption）になる。
- (a') 説明文から声を作る: 下書きの声（recipe.method=design・見本の音なし）を渡されたら、
  注文文だけで見本を 1 本作り、感情別の見本は「その見本を参照＋感情の注文」で作る。
- (b) 見本の声で読む: 保存した声に見本の音があれば、それを参照にして同じ声で読む
  （Qwen3-TTS で作った声もそのまま使える。感情別の見本があれば、その感情の見本）。
  保存せず、input の見本の音（reference_grant / upload_id）をそのまま参照にもできる。
  Irodori は見本の書き起こしを要しない。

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

# 型の選定（2026-12-08・同じ 9 行・同じ条件・seed 固定・GPU）: docs/19 の表。
MODELS = {
    "voicedesign-v3": {
        "repo": "Aratako/Irodori-TTS-600M-v3-VoiceDesign",
        "revision": "e863a3a93e652e09afeff3e84823a206a0a60314",
        "version": "600m-v3-voicedesign",
        "independent_cfg": True,  # 評価で使った値（text 3.0・caption 3.0・speaker 5.0）
    },
    "v4.1-small": {
        "repo": "Aratako/Irodori-TTS-v4.1-Small",
        "revision": "2b28324dc263ed5e6638b3cf3dd94c82ead07b4b",
        "version": "4.1-small",
        "independent_cfg": False,
    },
}
DEFAULT_MODEL = "voicedesign-v3"
# VoiceDesign が使う tokenizer（setup が tokenizer のファイルだけを版固定で取る）。
TOKENIZER_ID = "llm-jp/llm-jp-3-150m"
TOKENIZER_REVISION = "b112feef602fff752e4dac4c30af6a2c2fa41c7a"
TOKENIZER_FILES = ["tokenizer.json", "tokenizer_config.json", "special_tokens_map.json"]  # setup.MODEL_ALLOW_PATTERNS と同じ
CODEC_ID = "Aratako/Semantic-DACVAE-Japanese-32dim"
CODEC_REVISION = "47376ee24834d7a05a48ebabfe3cde29b3c5e214"
# 品質ごとの段数。評価は 40 段（どちらの checkpoint も既定）。
STEPS = {"fast": 24, "balanced": 40, "quality": 40}
# 感情別の見本を作るときの言い方の足し文（見本の音＋この注文で、同じ声のまま感情を乗せる）。
EMOTION_CUES = {
    "joy": "嬉しそうに、弾んだ明るい声で話す。",
    "anger": "強い怒りを込めて、語気を荒らげて話す。",
    "sorrow": "悲しげに、沈んだ小さな声で話す。",
}
GAP_SEC = 0.4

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
_KANA_OR_KANJI = re.compile(r"[ぁ-ゖァ-ヺ一-龯々〆ヵヶ]")
_RUNTIMES: dict[tuple, object] = {}


def _emit(event: dict) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


def _snapshot(repo: str, revision: str, allow_patterns: list[str] | None = None) -> Path:
    from huggingface_hub import snapshot_download

    try:
        return Path(snapshot_download(
            repo_id=repo, revision=revision, local_files_only=True, allow_patterns=allow_patterns))
    except Exception as exc:  # noqa: BLE001 - 取得前・版違いを、直し方つきで伝える
        raise ValueError(
            f"model_not_downloaded: {repo}@{revision[:8]} is not on this machine. "
            "Open Settings and run Update for the Irodori component (tts-irodori) to download it."
        ) from exc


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


def _pin_tokenizer() -> None:
    """上流が名前（llm-jp/llm-jp-3-150m）で読む tokenizer を、版を固定した手元の写しへ向ける。

    sha で取った snapshot には refs/main が付かず、名前で読むと「見つからない」になる。
    名前のままネットへ取りに行くと版が動くので、ここで固定の写しに差し替える。
    """
    from transformers import AutoTokenizer

    if getattr(AutoTokenizer, "_sonicforge_pinned", False):
        return
    local = str(_snapshot(TOKENIZER_ID, TOKENIZER_REVISION, TOKENIZER_FILES))
    original = AutoTokenizer.from_pretrained

    def pinned(name, *args, **kwargs):
        return original(local if name == TOKENIZER_ID else name, *args, **kwargs)

    AutoTokenizer.from_pretrained = staticmethod(pinned)
    AutoTokenizer._sonicforge_pinned = True


def pick_model(requested) -> str:
    """routing.model（キー・repo 名のどちらでも）から使う型を決める。知らない型は断る。"""
    text = str(requested or "").strip()
    if not text:
        return DEFAULT_MODEL
    for key, spec in MODELS.items():
        if text in {key, spec["repo"]}:
            return key
    raise ValueError(
        f"unknown Irodori model: {text} (choose from {', '.join(MODELS)})"
    )


def _runtime(device: str, model_key: str = DEFAULT_MODEL):
    precision = "bf16" if device != "cpu" else "fp32"
    key = (device, precision, model_key)
    cached = _RUNTIMES.get(key)
    if cached is not None:
        return cached
    with redirect_stdout(sys.stderr):
        import torchaudio

        torchaudio.load = _load_with_soundfile
        if MODELS[model_key]["independent_cfg"]:
            _pin_tokenizer()
        from irodori_tts.inference_runtime import InferenceRuntime, RuntimeKey

        spec = MODELS[model_key]
        checkpoint = _snapshot(spec["repo"], spec["revision"]) / "model.safetensors"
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


def caption_for(inp: dict, has_reference: bool, voice: dict | None = None) -> str | None:
    """言い方・声の注文（caption）。日本語の自然文のときだけ渡す。

    上流の caption は日本語で学習されている。英語の注文文（Qwen3-TTS の声の
    description など）を渡しても効かないうえ、参照音と食い違うと崩れる
    （上流の Limitations: Conditioning Conflicts）ので渡さない。

    保存した声に日本語の説明（recipe.design_instruction）があれば先に置き、
    input.emotion / style の言い方を後ろに足す。実測（docs/19）で「説明文＋見本の声」が
    全方式で最良だったので、見本があっても説明文は外さない。
    """
    parts: list[str] = []
    recipe = (voice or {}).get("recipe") if isinstance(voice, dict) else None
    description = str((recipe or {}).get("design_instruction") or "").strip()
    if description and _KANA_OR_KANJI.search(description):
        parts.append(description)
    raw = inp.get("emotion") or inp.get("style") or ""
    if isinstance(raw, dict):
        # 画面の旧い形（{"preset": ..., "instruction": ...}）。注文文だけを見る。
        raw = raw.get("instruction") or ""
    text = str(raw).strip()
    if text and _KANA_OR_KANJI.search(text):
        parts.append(text)
    if len(parts) < 2:
        return parts[0] if parts else None
    # 2 つ並べるときだけ句点でつなぐ（1 つのときは書かれたとおり渡す）。
    return "".join(p if p.endswith(("。", "．", ".")) else p + "。" for p in parts)


def _synthesize(runtime, model_key: str, *, text, caption, reference, steps, seed):
    from irodori_tts.inference_runtime import SamplingRequest, resolve_cfg_scales

    extra: dict = {}
    if MODELS[model_key]["independent_cfg"]:
        scale_text, scale_caption, scale_speaker, _ = resolve_cfg_scales(
            cfg_guidance_mode="independent", cfg_scale_text=3.0, cfg_scale_caption=3.0,
            cfg_scale_speaker=5.0, cfg_scale=None,
            use_caption_condition=caption is not None,
            use_speaker_condition=reference is not None,
        )
        extra = dict(
            cfg_scale_text=scale_text, cfg_scale_caption=scale_caption,
            cfg_scale_speaker=scale_speaker, cfg_guidance_mode="independent",
        )
    return runtime.synthesize(
        SamplingRequest(
            text=text, caption=caption, ref_wav=reference, no_ref=reference is None,
            num_steps=steps, seed=int(seed), **extra,
        ),
        log_fn=None,
    )


def _to_mono(result):
    audio = result.audio.detach().float().cpu()
    if audio.ndim == 2:
        audio = audio.mean(dim=0) if audio.shape[0] <= 2 else audio[:, 0]
    return audio.numpy()


def is_design_draft(voice: dict | None) -> bool:
    """説明文から声を作る途中の下書き（見本の音がまだ無い）か。"""
    recipe = (voice or {}).get("recipe") if isinstance(voice, dict) else None
    return bool(
        isinstance(recipe, dict)
        and recipe.get("method") == "design"
        and str(recipe.get("design_instruction") or "").strip()
        and not recipe.get("reference_audio")
        and not recipe.get("references")
    )


def handle(payload: dict, emit=_emit) -> None:
    request = payload["request"]
    work = Path(payload["work_dir"])
    work.mkdir(parents=True, exist_ok=True)
    inp = request.get("input", {})
    text = str(inp.get("text") or "").strip()
    if not text:
        raise ValueError("speech synthesis requires input.text")
    if request.get("content_language") == "en" or not _KANA_OR_KANJI.search(text):
        raise ValueError(
            "Irodori-TTS reads Japanese only; English audio is unavailable"
        )
    routing = request.get("routing", {})
    model_key = pick_model(routing.get("model"))
    spec = MODELS[model_key]
    voice = inp.get("_internal_voice")
    draft = is_design_draft(voice)
    # 見本の音の優先順: 呼び出しで渡した見本（reference_grant / upload_id）> 保存した声の見本。
    # 下書き（声を作っている最中）は見本なしで、説明文だけから作る。
    supplied = inp.get("_internal_reference_audio") or inp.get("_internal_staged_input")
    reference = None
    if not draft:
        reference = str(supplied) if supplied else reference_for(
            voice, inp.get("_internal_emotion_label")
        )
    caption = None if draft else caption_for(inp, reference is not None, voice)
    seed = request.get("seed")
    if seed is None:
        seed = int.from_bytes(os.urandom(4), "little") & 0x7FFFFFFF
    steps = STEPS.get(str(request.get("quality") or "balanced"))
    device = _resolve_device(str(routing.get("device") or "auto"))

    emit({"type": "progress", "progress": 0.05, "message": "Loading Irodori-TTS"})
    started = time.monotonic()
    runtime = _runtime(device, model_key)
    loaded = time.monotonic()
    emit({"type": "progress", "progress": 0.3, "message": "Synthesizing speech"})
    segments: list[dict] = []
    with redirect_stdout(sys.stderr):
        import soundfile as sf
        import torch

        if device != "cpu":
            torch.cuda.reset_peak_memory_stats()  # 常駐する worker でも 1 件ごとの山を測る
        if draft:
            wav, sample_rate, segments, caption = _design_voice(
                runtime, model_key, voice["recipe"], text, steps, work, emit=emit
            )
            recipe_seed = voice["recipe"].get("seed")
            used_seed = int(recipe_seed if recipe_seed is not None else seed)
        else:
            result = _synthesize(
                runtime, model_key, text=text, caption=caption,
                reference=reference, steps=steps, seed=seed,
            )
            wav = _to_mono(result)
            sample_rate = int(result.sample_rate)
            used_seed = int(result.used_seed)
        peak_vram = (
            int(torch.cuda.max_memory_allocated()) if device != "cpu" else None
        )
    out = work / "output.wav"
    sf.write(out, wav, sample_rate, subtype="PCM_24")
    finished = time.monotonic()
    result_payload = {
        "duration_sec": round(len(wav) / sample_rate, 3),
        "sample_rate": sample_rate,
        "device": device,
        "seed": used_seed,
        "caption": caption,
        "model": model_key,
        "voice_reference": bool(reference),
        "reference_source": (
            "request" if (reference and supplied) else "voice" if reference else None
        ),
        "load_sec": round(loaded - started, 2),
        "generate_sec": round(finished - loaded, 2),
        "watermarked": bool(getattr(getattr(runtime, "watermarker", None), "ready", False)),
        "filename": "speech.wav",
    }
    if draft:
        result_payload["segments"] = segments
        result_payload["voice_mode"] = "design"
    if isinstance(voice, dict):
        result_payload["voice_id"] = voice.get("id")
    if peak_vram is not None:
        result_payload["peak_vram_bytes"] = peak_vram
    emit({
        "type": "result",
        "engine_id": "tts.irodori",
        "engine_version": spec["version"],
        "model_id": spec["repo"],
        "model_revision": spec["revision"],
        "model_license_id": "MIT",
        "output_path": str(out),
        "payload": result_payload,
    })


def _design_voice(runtime, model_key, recipe, anchor_fallback, steps, work, emit=_emit):
    """説明文（caption）だけで見本を 1 本作り、感情別の見本をその見本からの参照で作る。

    声の同一性は「注文文・本文・seed」で決まるので、中立の見本は 1 本だけ作る。
    感情別は、その見本を参照にして感情の注文文を足す（実測: 説明文＋見本の声が最良の組）。
    返り値は (波形, サンプルレート, 見本の境目, 使った注文文)。
    """
    import numpy as np
    import soundfile as sf

    description = str(recipe["design_instruction"]).strip()
    anchor = str(recipe.get("anchor_text") or "").strip() or anchor_fallback
    seed = recipe.get("seed")
    if seed is None:
        seed = int.from_bytes(os.urandom(4), "little") & 0x7FFFFFFF
    base_caption = description if description.endswith("。") else description + "。"
    first = _synthesize(
        runtime, model_key, text=anchor, caption=base_caption, reference=None,
        steps=steps, seed=seed,
    )
    sample_rate = int(first.sample_rate)
    pieces = [_to_mono(first)]
    emotion_texts = [
        (str(item[0]), str(item[1]))
        for item in (recipe.get("emotion_texts") or [])
        if isinstance(item, (list, tuple)) and len(item) == 2
    ]
    if emotion_texts:
        anchor_path = work / "anchor.wav"
        sf.write(anchor_path, pieces[0], sample_rate, subtype="PCM_24")
        for index, (label, spoken) in enumerate(emotion_texts):
            emit({
                "type": "progress",
                "progress": 0.5 + 0.4 * (index / max(1, len(emotion_texts))),
                "message": f"Deriving {label} reference",
            })
            cue = EMOTION_CUES.get(label, "")
            piece = _synthesize(
                runtime, model_key, text=spoken, caption=base_caption + cue,
                reference=str(anchor_path), steps=steps, seed=seed,
            )
            if int(piece.sample_rate) != sample_rate:
                raise ValueError("emotion sample rate does not match the anchor")
            pieces.append(_to_mono(piece))
    gap = np.zeros(int(sample_rate * GAP_SEC), dtype=pieces[0].dtype)
    chunks, segments, cursor = [], [], 0
    for index, array in enumerate(pieces):
        if index:
            chunks.append(gap)
            cursor += len(gap)
        segments.append({"start": cursor, "end": cursor + len(array)})
        chunks.append(array)
        cursor += len(array)
    return np.concatenate(chunks), sample_rate, segments, base_caption


def main() -> None:
    # 重みと tokenizer は setup が版を固定して取ってある。ここで外へ取りに行かない
    # （取れていなければ _snapshot が設定の「更新」へ導く）。import 時ではなく起動時に決める。
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    while True:
        raw = sys.stdin.readline()
        if not raw:
            return
        if not raw.strip():
            continue
        # The live protocol correlates every event; regular persistent jobs omit the ID.
        request_id = None

        def emit(event: dict) -> None:
            _emit({**event, "request_id": request_id} if request_id is not None else event)

        try:
            payload = json.loads(raw)
            if payload.get("type") == "shutdown":
                return
            request_id = payload.get("request_id")
            handle(payload, emit)
        except Exception as exc:  # noqa: BLE001 - worker は理由を返して次を待つ
            emit({"type": "error", "message": str(exc)[:2000]})


if __name__ == "__main__":
    main()
