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


# 1 回に書き起こす長さ。Haas-ja の encoder は長い音（実測 423 秒・655 秒）で
# 「BroadcastIterator::Init」で落ちる。台詞は長くても数十秒なので、長い音は区切る。
CHUNK_SEC = 30.0
# 読む速さ（かな/秒）の下限。これより遅い長さは、読み上げが止まらなかった（暴走）とみなす。
# 実測 2026-12-07: Qwen3-TTS の声の複製で 24 字の台詞が 423 秒・23 字が 655 秒になった。
# 普通の台詞はおよそ 6〜9 かな/秒。間の長い演技でも 2 かな/秒を下回らない。
RUNAWAY_KANA_PER_SEC = 2.0
RUNAWAY_MIN_SEC = 20.0


LEAK_MIN_KANA = 4
EXTRA_HEAD_KANA = 10


def leaked_head(expected: str, heard: str, references: list[str]) -> str | None:
    """台詞の前に余計な音があり、それが声の見本の文なら、その部分を返す。

    声の複製は見本の文の続きとして台詞を読むので、見本の終わりが台詞の頭に混ざる
    （ChaosHead のデモ 37 行中 7 行）。長い台詞では長さの比に出ない（実測: 61 字の
    台詞の頭に「ゆっくりやすんでください」が付いても比は 1.13）。
    """
    if not expected or not heard:
        return None
    probe = expected[:6]
    position = heard.find(probe)
    if position < 0:
        matcher = difflib.SequenceMatcher(None, expected, heard, autojunk=False)
        blocks = [block for block in matcher.get_matching_blocks() if block.size >= 3]
        if not blocks or blocks[0].a > 3:
            return None
        position = blocks[0].b - blocks[0].a
    head = heard[:max(0, position)]
    if len(head) < LEAK_MIN_KANA:
        return None
    for reference in references:
        kana = kana_of(reference)
        if head in kana or kana.endswith(head[-LEAK_MIN_KANA:]):
            return head
    # 見本が分からなくても、台本に無い長い頭は混入とみなす
    return head if len(head) >= EXTRA_HEAD_KANA else None


def write_trimmed(source: str, target: str, cut_sec: float) -> None:
    """元の音（元の標本化周波数・チャンネル）を cut_sec から書き出す。頭は 10ms で立ち上げる。"""
    import numpy as np
    import soundfile as sf

    data, rate = sf.read(source, dtype="float32", always_2d=True)
    data = data[int(cut_sec * rate):].copy()
    fade = min(len(data), int(TRIM_FADE_SEC * rate))
    if fade:
        data[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)[:, None]
    sf.write(target, data, rate, subtype=sf.info(source).subtype)


def read_mono(audio: str):
    import numpy as np
    import soundfile as sf

    data, rate = sf.read(audio, dtype="float32", always_2d=True)
    return np.ascontiguousarray(data.mean(axis=1)), int(rate)


def transcribe(mono, rate: int, threads: int, tokens: list | None = None) -> str:
    """書き起こす。tokens を渡すと (token, 始まりの秒) を詰める（頭の混入を切るため）。"""
    recognizer = _recognizer(_model_dir(), threads)
    step = int(CHUNK_SEC * rate)
    texts = []
    for start in range(0, max(1, len(mono)), step):
        piece = mono[start:start + step]
        if len(piece) < rate // 10:
            continue
        stream = recognizer.create_stream()
        stream.accept_waveform(rate, piece)  # sherpa-onnx が 16 kHz へ直す
        recognizer.decode_stream(stream)
        texts.append(stream.result.text)
        if tokens is not None:
            offset = start / rate
            tokens.extend(
                (token, offset + float(stamp))
                for token, stamp in zip(stream.result.tokens, stream.result.timestamps)
            )
    return "".join(texts)


TRIM_WINDOW_SEC = 0.02
TRIM_FADE_SEC = 0.01


def find_leak_cut(mono, rate: int, tokens: list, leak: str) -> dict | None:
    """頭に混ざった見本の文を切る。

    書き起こしの区切りで見本の文の終わりを見つけ、その後の一番静かな 20ms で切る
    （ChaosHead の tools/demo/audio_export.py と同じ考え。焼き付いた声は seed を替えても
    混入が消えないので、作り直すより切る方が確か）。
    """
    import numpy as np
    import soundfile as sf

    text = ""
    for index, (token, _stamp) in enumerate(tokens):
        text += token
        if len(kana_of(text)) >= len(leak):
            break
    else:
        return None
    if index + 1 >= len(tokens):
        return None
    start = int(tokens[index][1] * rate)
    end = int(tokens[index + 1][1] * rate)
    window = max(1, int(TRIM_WINDOW_SEC * rate))
    best, best_energy = end, None
    for position in range(start, max(start + 1, end - window), max(1, window // 4)):
        energy = float(np.mean(np.square(mono[position:position + window])))
        if best_energy is None or energy < best_energy:
            best, best_energy = position, energy
    return {"cut_sample": best, "cut_sec": round(best / rate, 3)}


def runaway_limit_sec(expected_kana: str) -> float:
    return max(RUNAWAY_MIN_SEC, len(expected_kana) / RUNAWAY_KANA_PER_SEC)


def handle(payload: dict) -> None:
    started = time.monotonic()
    expected_text = str(payload.get("expected") or "")
    mono, rate = read_mono(str(payload["audio"]))
    duration = len(mono) / max(1, rate)
    limit = runaway_limit_sec(kana_of(expected_text))
    if duration > limit:
        # 止まらなかった読み上げ。書き起こすまでもない（長い音は書き起こしも重い）。
        result = compare(expected_text, "")
        result.update({
            "verdict": "contaminated", "runaway": True, "length_ratio": round(duration / limit, 2),
            "similarity": 0.0, "mismatches": [], "asr_text": "",
        })
    else:
        tokens: list = []
        with redirect_stdout(sys.stderr):
            text = transcribe(mono, rate, int(payload.get("threads") or 4), tokens)
        result = compare(expected_text, text)
        result["asr_text"] = text
        leak = leaked_head(result["expected_kana"], result["heard_kana"], list(payload.get("references") or []))
        if leak:
            result["verdict"] = "contaminated"
            result["leaked_head"] = leak
            cut = find_leak_cut(mono, rate, tokens, leak) if payload.get("trim_to") else None
            if cut:
                write_trimmed(str(payload["audio"]), str(payload["trim_to"]), cut["cut_sec"])
                # 切った音を書き起こし直して確かめる（token の継ぎ合わせは字が壊れることがある）
                trimmed_mono, trimmed_rate = read_mono(str(payload["trim_to"]))
                with redirect_stdout(sys.stderr):
                    rest = transcribe(trimmed_mono, trimmed_rate, int(payload.get("threads") or 4))
                trimmed = compare(expected_text, rest)
                if leaked_head(trimmed["expected_kana"], trimmed["heard_kana"], list(payload.get("references") or [])) is None:
                    trimmed.update({
                        "asr_text": rest, "trimmed_path": str(payload["trim_to"]),
                        "trimmed_head_sec": cut["cut_sec"], "leaked_head": leak,
                    })
                    result = trimmed
    result["duration_sec"] = round(duration, 2)
    result["asr_sec"] = round(time.monotonic() - started, 2)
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
