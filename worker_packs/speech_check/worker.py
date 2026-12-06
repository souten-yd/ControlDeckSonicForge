"""読み上げた音の検査: 日本語 ASR で書き起こし、読み（かな）にそろえて台本と比べる。

runtime: speech-check-cpu（CPU だけ。GPU は使わない）
- ASR: Haas-ja v1.0（Third Intelligence、Apache-2.0）の ONNX 量子化版
  oboroge0/Haas-ja-v1.0-onnx-quantized（Apache-2.0、版は setup.MODEL_REVISIONS で固定）を sherpa-onnx で。
- かな: fugashi（MIT）＋ unidic-lite（UniDic 2.1.2。BSD-3-Clause を選んで使う）。

通信は他の worker と同じ JSON-lines。1 行の要求:
  {"audio": path, "expected": 台本（辞書をかけたあとの文）, "threads": n}
返り:
  {"type": "result", "payload": {asr_text, expected_kana, heard_kana, similarity, length_ratio,
                                 verdict, mismatches: [{term, expected, heard}], asr_sec}}

verdict: ok / contaminated（長さの比 > 1.3。見本の文の混入・同じ語の繰り返しの暴走）/
truncated（< 0.7。読み落とし）/ misread（近さ < 0.9。読み違い）/ garbled（近さ < 0.6）。
"""

from __future__ import annotations

import difflib
import json
import os
import re
import sys
import time
import unicodedata
from contextlib import redirect_stdout
from pathlib import Path

OVER_RATIO = 1.3
UNDER_RATIO = 0.7
MISREAD_SIMILARITY = 0.9
GARBLED_SIMILARITY = 0.6

_DROP = re.compile(r"[\s　、。，．,.!！?？「」『』（）()《》〈〉【】\[\]…‥・ー―－\-〜~：:；;\"'“”‘’/／]")
_NEEDS_READING = re.compile(r"[㐀-鿿A-Za-z0-9０-９Ａ-Ｚａ-ｚ]")
_DIGITS = "〇一二三四五六七八九"
_STATE: dict[str, object] = {}


def _emit(event: dict) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


def _number_to_kanji(value: int) -> str:
    """算用数字を漢数字に（読みをそろえるため）。1 億未満。"""
    if value == 0:
        return "零"
    units = [(10000, "万"), (1000, "千"), (100, "百"), (10, "十")]
    out = ""
    for size, name in units:
        count, value = divmod(value, size)
        if count:
            if size == 10000:
                out += _number_to_kanji(count) + name
            else:
                out += ("" if count == 1 else _DIGITS[count]) + name
    if value:
        out += _DIGITS[value]
    return out


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"\d{1,8}", lambda m: _number_to_kanji(int(m.group(0))), text)


def to_hiragana(text: str) -> str:
    return "".join(chr(ord(ch) - 0x60) if "ァ" <= ch <= "ヶ" else ch for ch in text)


def _tagger():
    tagger = _STATE.get("tagger")
    if tagger is None:
        import fugashi
        import unidic_lite

        tagger = fugashi.Tagger(f"-d {unidic_lite.DICDIR}")
        _STATE["tagger"] = tagger
    return tagger


def tokens_with_kana(text: str) -> list[tuple[str, str]]:
    """(表記, 読み のひらがな・記号を除いたもの) の列。読みが分からない語は表記のまま。"""
    result: list[tuple[str, str]] = []
    for word in _tagger()(normalize_text(text)):
        surface = word.surface
        kana = None
        try:
            kana = word.feature.kana
        except AttributeError:
            kana = None
        if not kana or kana == "*":
            kana = surface
        reading = _DROP.sub("", to_hiragana(kana))
        result.append((surface, reading))
    return result


def kana_of(text: str) -> str:
    return "".join(reading for _surface, reading in tokens_with_kana(text))


def edit_distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def compare(expected_text: str, heard_text: str) -> dict:
    """台本と書き起こしを読みで比べる。読み違いの語を辞書の候補として返す。"""
    tokens = tokens_with_kana(expected_text)
    owner: list[int] = []
    expected = ""
    for index, (_surface, reading) in enumerate(tokens):
        expected += reading
        owner.extend([index] * len(reading))
    heard = kana_of(heard_text)
    distance = edit_distance(expected, heard)
    similarity = max(0.0, 1.0 - distance / max(1, len(expected)))
    ratio = len(heard) / max(1, len(expected))

    mismatches: list[dict] = []
    seen: set[str] = set()
    matcher = difflib.SequenceMatcher(None, expected, heard, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        # 辞書の候補は「別の音に読んだ」所だけ。抜け（delete）は読み落としで、辞書では直らない。
        if tag != "replace":
            continue
        touched = sorted({owner[k] for k in range(i1, i2)})
        if not touched:
            continue
        # 前後の語へ広げて 1 つの語句にする（隣り合う語を続けて読み違えることが多い）
        first, last = touched[0], touched[-1]
        surface = "".join(tokens[k][0] for k in range(first, last + 1))
        if not _NEEDS_READING.search(surface):
            continue  # かなだけの語は読みが決まっている。辞書では直らない
        reading = "".join(tokens[k][1] for k in range(first, last + 1))
        start = sum(len(tokens[k][1]) for k in range(first))
        # 書き起こしの側の、同じ語句に当たる所
        offset_start = j1 - (i1 - start)
        offset_end = j2 + (start + len(reading) - i2)
        heard_part = heard[max(0, offset_start):max(0, offset_end)]
        if not heard_part or surface in seen:
            continue
        seen.add(surface)
        mismatches.append({"term": surface, "expected": reading, "heard": heard_part})

    if ratio > OVER_RATIO:
        verdict = "contaminated"
    elif ratio < UNDER_RATIO:
        verdict = "truncated"
    elif similarity < GARBLED_SIMILARITY:
        verdict = "garbled"
    elif similarity < MISREAD_SIMILARITY:
        verdict = "misread"
    else:
        verdict = "ok"
    return {
        "expected_kana": expected,
        "heard_kana": heard,
        "similarity": round(similarity, 3),
        "length_ratio": round(ratio, 2),
        "verdict": verdict,
        "mismatches": mismatches[:20],
    }


def _recognizer(model_dir: Path, threads: int):
    key = f"asr:{model_dir}:{threads}"
    recognizer = _STATE.get(key)
    if recognizer is None:
        import sherpa_onnx

        recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(model_dir / "encoder.quantized.onnx"),
            decoder=str(model_dir / "decoder.onnx"),
            joiner=str(model_dir / "joiner.onnx"),
            tokens=str(model_dir / "tokens.txt"),
            model_type="nemo_transducer",
            num_threads=threads,
            feature_dim=128,
        )
        _STATE[key] = recognizer
    return recognizer


def _model_dir() -> Path:
    from huggingface_hub import snapshot_download

    repo = os.environ.get("SONICFORGE_CHECK_ASR_REPO", "oboroge0/Haas-ja-v1.0-onnx-quantized")
    revision = os.environ.get("SONICFORGE_CHECK_ASR_REVISION", "7f5ab0a4b1bf39db78afd6691eeecbc4f9d42e39")
    return Path(snapshot_download(repo_id=repo, revision=revision, local_files_only=True))


def transcribe(audio: str, threads: int) -> str:
    import numpy as np
    import soundfile as sf

    data, rate = sf.read(audio, dtype="float32", always_2d=True)
    mono = np.ascontiguousarray(data.mean(axis=1))
    recognizer = _recognizer(_model_dir(), threads)
    stream = recognizer.create_stream()
    stream.accept_waveform(int(rate), mono)  # sherpa-onnx が 16 kHz へ直す
    recognizer.decode_stream(stream)
    return stream.result.text


def handle(payload: dict) -> None:
    started = time.monotonic()
    with redirect_stdout(sys.stderr):
        text = transcribe(str(payload["audio"]), int(payload.get("threads") or 4))
    asr_sec = time.monotonic() - started
    result = compare(str(payload.get("expected") or ""), text)
    result["asr_text"] = text
    result["asr_sec"] = round(asr_sec, 2)
    _emit({"type": "result", "payload": result})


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
