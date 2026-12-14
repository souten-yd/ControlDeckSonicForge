"""CPU English synthesis with the pinned offline Supertonic 3 F1 stock voice."""

from __future__ import annotations

import json
import os
import sys
import wave
from contextlib import redirect_stdout
from functools import lru_cache
from pathlib import Path

ENGINE_ID = "tts.supertonic"
SDK_VERSION = "1.3.1"
MODEL_ID = "supertone-oss-archive/supertonic-3"
MODEL_REVISION = "aafc6e32416a594460b32413efc49d7fe4ce6d46"
MODEL_LICENSE_ID = "OpenRAIL-M"
MODEL_DIR_ENV = "SONICFORGE_SUPERTONIC_MODEL_DIR"
STOCK_VOICE = "F1"
REFERENCE_FIELDS = (
    "voice", "voice_id", "reference_audio", "reference_text",
    "reference_grant", "reference_upload", "upload_id", "references",
    "_internal_voice", "_internal_staged_input", "_internal_reference_audio",
)


def _emit(event: dict) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


@lru_cache(maxsize=1)
def _runtime(model_dir: Path):
    from supertonic import TTS

    # This pinned SDK's ONNX provider is CPUExecutionProvider; never fetch on a job.
    tts = TTS(model="supertonic-3", model_dir=model_dir, auto_download=False,
              intra_op_num_threads=4, inter_op_num_threads=1)
    return tts, tts.get_voice_style(STOCK_VOICE)


def _supported_only(text: str, model_dir: Path) -> str:
    indexer = json.loads((model_dir / "onnx" / "unicode_indexer.json").read_text(encoding="utf-8"))
    clean = "".join(ch for ch in text
                    if ch.isspace() or (ord(ch) < len(indexer) and indexer[ord(ch)] != -1))
    if not clean.strip():
        raise ValueError("English text contains no supported characters")
    return clean


def _render(model_dir: Path, text: str) -> tuple[bytes, int]:
    import numpy as np

    tts, voice_style = _runtime(model_dir)

    def run(value: str):
        return tts.synthesize(value, voice_style=voice_style, lang="en", speed=1.05, total_steps=8)[0]

    try:
        waveform = run(text)
    except ValueError as error:
        if "unsupported character" not in str(error):
            raise
        waveform = run(_supported_only(text, model_dir))
    samples = np.asarray(waveform[0])
    if not samples.size or not np.isfinite(samples).all():
        raise ValueError("Supertonic returned no valid audio")
    frames = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    return frames, int(tts.sample_rate)


def handle(payload: dict, emit=_emit) -> None:
    request = payload["request"]
    inp = request.get("input", {})
    if (any(inp.get(key) is not None and inp.get(key) != "" for key in REFERENCE_FIELDS)
            or inp.get("speaker") not in (None, "", STOCK_VOICE)):
        raise ValueError("Supertonic English uses a stock voice only; remove the saved voice or audio reference")
    if request.get("content_language", "auto") not in {"en", "auto"}:
        raise ValueError("This Supertonic route is for English text only")
    text = inp.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("speech synthesis requires input.text")
    configured = os.environ.get(MODEL_DIR_ENV)
    if not configured or not Path(configured).is_dir():
        raise ValueError("Supertonic 3 is not installed; prepare the English TTS component first")

    emit({"type": "progress", "progress": 0.1, "message": "Synthesizing speech"})
    with redirect_stdout(sys.stderr):
        frames, rate = _render(Path(configured), text.strip())
    work = Path(payload["work_dir"])
    work.mkdir(parents=True, exist_ok=True)
    out = work / "output.wav"
    with wave.open(str(out), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(frames)
    emit({
        "type": "result",
        "engine_id": ENGINE_ID,
        "engine_version": SDK_VERSION,
        "model_id": MODEL_ID,
        "model_revision": MODEL_REVISION,
        "model_license_id": MODEL_LICENSE_ID,
        "output_path": str(out),
        "payload": {
            "duration_sec": round(len(frames) / (2 * rate), 3),
            "sample_rate": rate,
            "device": "cpu",
            "voice": STOCK_VOICE,
            "voice_reference": False,
            "filename": "speech.wav",
        },
    })


def main() -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    for raw in sys.stdin:
        if not raw.strip():
            continue
        request_id = None

        def emit(event: dict) -> None:
            _emit({**event, "request_id": request_id} if request_id is not None else event)

        try:
            payload = json.loads(raw)
            if payload.get("type") == "shutdown":
                return
            request_id = payload.get("request_id")
            handle(payload, emit)
        except Exception as exc:  # Worker protocol reports an error and can process the next line.
            emit({"type": "error", "message": str(exc)[:2000]})


if __name__ == "__main__":
    main()
