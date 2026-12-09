"""登場人物の声づくり（voicecast）の純粋な部品。標準ライブラリだけで動く。

説明文（caption）から見本の声の候補を作り、測って 1 本を選び、台詞を読ませて検査に通す流れ
（`/addon/v1/workflow/voice/cast` と `tools/voicecast/`）が共有する判定をここに 1 つだけ置く。
同じ判定を 2 か所に書くと、片方だけ直って食い違う。

- 音の測り方: 長さ・先頭と末尾の無音・途中の長い無音・音割れ・RMS・F0（声の高さ）。
- 性別の食い違い: 説明文が男性・女性と言っているのに F0 が逆側なら違反（子どもは見ない）。
- 読みの比べ方: speech-check が返した 2 つのかな（期待と聞こえた）から、誤り率と「付け足しの比」を出す。
  付け足しの比は混入・暴走（元の文に無い声が足された）を見る。読みの置き換えでは増えない。
- 再試行の句読点の変え方: 言葉は変えず句読点だけで別の結果を引く。

重いもの（numpy・librosa・pyopenjtalk）は使わない。F0 は自己相関の素朴な実装で、
候補を選り分ける目的には足りる（性別の食い違いを拾うだけで、声の高さを測り切る道具ではない）。
"""

from __future__ import annotations

import difflib
import math
import re
import struct
import wave
from pathlib import Path
from typing import Any

# 見本として採る範囲と、違反とみなす境目（実際の台詞づくりで測って決めた値）。
LIMITS: dict[str, float] = {
    "min_sec": 4.0,
    "max_sec": 10.0,
    "clip_frac": 0.001,
    "lead_sec": 0.8,
    "gap_sec": 1.5,
    "male_f0_max": 230.0,
    "female_f0_min": 160.0,
    "target_sec": 6.5,
}
# 台詞の関門。
GATE: dict[str, float] = {
    "max_cer": 0.4,
    "max_added": 1.12,
    "max_sec_per_kana": 0.7,
    "short_kana": 6,
    "short_sec": 4.0,
}

_FEMALE = re.compile(r"女の子|少女|女性|女の")
_MALE = re.compile(r"男の子|少年|男性|男の|青年")


# ---------------------------------------------------------------- 音の測り方

def read_wav(path: str | Path) -> tuple[list[float], int]:
    """wav をモノラルの -1〜1 の列にして読む。8・16・24・32 bit の整数 PCM。"""
    with wave.open(str(path), "rb") as handle:
        rate, channels, width = handle.getframerate(), handle.getnchannels(), handle.getsampwidth()
        raw = handle.readframes(handle.getnframes())
    if width == 1:
        values = [(byte - 128) / 128.0 for byte in raw]
    elif width == 2:
        values = [v / 32768.0 for v in struct.unpack(f"<{len(raw) // 2}h", raw)]
    elif width == 3:
        values = [
            int.from_bytes(raw[i:i + 3], "little", signed=True) / 8388608.0
            for i in range(0, len(raw) - 2, 3)
        ]
    elif width == 4:
        values = [v / 2147483648.0 for v in struct.unpack(f"<{len(raw) // 4}i", raw)]
    else:
        raise ValueError(f"unsupported sample width: {width}")
    if channels > 1:
        values = [sum(values[i:i + channels]) / channels for i in range(0, len(values) - channels + 1, channels)]
    return values, rate


def measure(samples: list[float], rate: int) -> dict[str, float]:
    """長さ・無音・音割れ・RMS。20 ms ごとの RMS が 0.01 を超える所を「声がある」とみなす。"""
    total = len(samples)
    frame = max(1, int(rate * 0.02))
    count = total // frame
    env = [
        math.sqrt(sum(x * x for x in samples[i * frame:(i + 1) * frame]) / frame)
        for i in range(count)
    ]
    loud = [i for i, e in enumerate(env) if e > 0.01]
    sec = total / rate if rate else 0.0
    if loud:
        lead = loud[0] * 0.02
        trail = (count - 1 - loud[-1]) * 0.02
        gap = cur = 0
        for e in env[loud[0]:loud[-1] + 1]:
            cur = cur + 1 if e <= 0.01 else 0
            gap = max(gap, cur)
    else:
        lead = trail = sec
        gap = 0
    peak = max((abs(x) for x in samples), default=0.0)
    clipped = sum(1 for x in samples if abs(x) >= 0.999)
    rms = math.sqrt(sum(x * x for x in samples) / total) if total else 0.0
    return {
        "sec": round(sec, 2),
        "lead_sec": round(lead, 2),
        "trail_sec": round(trail, 2),
        "max_gap_sec": round(gap * 0.02, 2),
        "peak": round(peak, 3),
        "clip_frac": round(clipped / total, 5) if total else 0.0,
        "rms_db": round(20 * math.log10(rms + 1e-9), 1),
    }


def spoken_sec(samples: list[float], rate: int, thresh: float = 0.03) -> float:
    """声のある長さ。頭と尻の無音（50 ms の RMS が全体の RMS の thresh 倍未満）を除く。"""
    win = max(1, int(0.05 * rate))
    if len(samples) < win:
        return len(samples) / rate if rate else 0.0
    overall = math.sqrt(sum(x * x for x in samples) / len(samples))
    floor = overall * thresh
    hop = win
    idx = [
        i for i in range(0, len(samples) - win + 1, hop)
        if math.sqrt(sum(x * x for x in samples[i:i + win]) / win) > floor
    ]
    if not idx:
        return len(samples) / rate
    return (idx[-1] + win - idx[0]) / rate


def f0_median(samples: list[float], rate: int) -> float | None:
    """声の高さ（F0 の中央値、Hz）。自己相関の素朴な実装。声のある枠が少なければ None。"""
    step = max(1, round(rate / 8000))
    low = [
        sum(samples[i:i + step]) / step for i in range(0, len(samples) - step + 1, step)
    ]
    sr = rate / step
    frame = int(sr * 0.05)
    hop = int(sr * 0.1)
    lag_lo, lag_hi = int(sr / 400), int(sr / 60)
    if len(low) < frame + lag_hi + 1:
        return None
    rms_all = math.sqrt(sum(x * x for x in low) / len(low)) or 1e-9
    found: list[float] = []
    for start in range(0, len(low) - frame - lag_hi, hop):
        seg = low[start:start + frame]
        energy = sum(x * x for x in seg)
        if math.sqrt(energy / frame) < rms_all * 0.5 or energy <= 0:
            continue
        values = []
        for lag in range(lag_lo, lag_hi + 1):
            other = low[start + lag:start + lag + frame]
            cross = sum(a * b for a, b in zip(seg, other))
            norm = math.sqrt(energy * sum(b * b for b in other)) or 1e-9
            values.append(cross / norm)
        best = max(values)
        if best < 0.5:
            continue
        # 周期の整数倍でも相関は高い（オクターブ誤り）ので、最良に近い最初の山を採る。
        index = next(i for i, v in enumerate(values) if v >= best * 0.9)
        while index + 1 < len(values) and values[index + 1] > values[index]:
            index += 1
        found.append(sr / (lag_lo + index))
    if len(found) < 3:
        return None
    found.sort()
    return round(found[len(found) // 2], 1)


# ---------------------------------------------------------------- 説明文

def expected_gender(caption: str) -> str | None:
    """説明文が言っている性別。"F" / "M" / None（言っていない・中性）。"""
    head = caption.split("。")[0] if caption else ""
    if _FEMALE.search(head):
        return "F"
    if _MALE.search(head):
        return "M"
    return None


def is_child(caption: str) -> bool:
    head = caption.split("。")[0] if caption else ""
    match = re.match(r"\s*(\d+)歳", head)
    return bool((match and int(match.group(1)) < 18) or "子ども" in head or "歳くらい" in head
                or re.search(r"男の子|女の子|少年|少女", head))


def gender_mismatch(gender: str | None, f0: float | None, caption: str) -> bool:
    if gender is None or f0 is None or is_child(caption):
        return False
    return (gender == "M" and f0 >= LIMITS["male_f0_max"]) or (gender == "F" and f0 < LIMITS["female_f0_min"])


def parse_gender_age(caption: str) -> tuple[str, int | None]:
    """説明文の先頭から (性別 "男"/"女"/"中性"/"?", 年齢) を読む。見直しページの初期値用。"""
    head = caption.split("。")[0] if caption else ""
    if re.search("中性|性別", head):
        gender = "中性"
    elif re.search("女", head):
        gender = "女"
    elif re.search("男|少年|青年|老人", head):
        gender = "男"
    else:
        gender = "?"
    num = re.search(r"(\d+)歳", head)
    decade = re.search(r"(\d+)代", head)
    if num:
        age: int | None = int(num.group(1))
    elif decade:
        age = int(decade.group(1)) + 5
    elif re.search("老|年配|年老", head):
        age = 75
    elif re.search("子ども|少年|少女|女の子|男の子", head):
        age = 13
    elif re.search("若|青年", head):
        age = 22
    else:
        age = None
    return gender, age


def gender_word(gender: str, age: int | None) -> str:
    child = age is not None and age < 13
    if gender in ("女", "F"):
        return "女の子" if child else "女性"
    if gender in ("男", "M"):
        return "男の子" if child else "男性"
    return "中性的な人"


def retarget_caption(caption: str, gender: str, age: int | None) -> str:
    """説明文の最初の一文（歳・性別）を新しい値に書き換える。残りの声質・話し方は保つ。"""
    head, sep, rest = caption.partition("。")
    new = (f"{age}歳の" if age is not None else "") + gender_word(gender, age)
    if not sep:
        return new + "。"
    # 先頭の「43歳の男性」だけを置き換え、同じ文に続く特徴（「…の元傭兵」など）は残す。
    stripped = re.sub(
        r"^\s*(\d+歳|\d+代|年配|年老いた|壮年|中年|若い|成熟した|老|若)?[のな]?(男性|女性|男の子|女の子|少年|少女|青年|老人|中性的な人|男|女)?",
        "", head, count=1,
    ).lstrip("、の ")
    return new + ("、" + stripped if stripped else "") + "。" + rest


# ---------------------------------------------------------------- 候補の選び方

def violations(m: dict[str, float], f0: float | None, caption: str) -> list[str]:
    bad = []
    if gender_mismatch(expected_gender(caption), f0, caption):
        bad.append("性別の高さ")
    if not LIMITS["min_sec"] <= m["sec"] <= LIMITS["max_sec"]:
        bad.append("長さ")
    if m["clip_frac"] >= LIMITS["clip_frac"]:
        bad.append("音割れ")
    if m["lead_sec"] >= LIMITS["lead_sec"]:
        bad.append("先頭無音")
    if m["max_gap_sec"] >= LIMITS["gap_sec"]:
        bad.append("途中無音")
    return bad


def kana_stats(expected_kana: str, heard_kana: str) -> dict[str, float]:
    """期待のかなと聞こえたかなから、誤り率・長さの比・付け足しの比を出す。

    誤り率 = 編集距離 / 期待の長さ。付け足しの比 = (期待 + 元に無い所へ足されたかな) / 期待。
    """
    n = max(1, len(expected_kana))
    sm = difflib.SequenceMatcher(None, expected_kana, heard_kana, autojunk=False)
    edits = inserted = 0
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        edits += max(i2 - i1, j2 - j1)
        if op == "insert":
            inserted += j2 - j1
    return {
        "cer": round(edits / n, 3),
        "len_ratio": round(len(heard_kana) / n, 2),
        "added_ratio": round((len(expected_kana) + inserted) / n, 2),
    }


def candidate_row(file: str, m: dict[str, float], f0: float | None, caption: str,
                  check: dict[str, Any] | None) -> dict[str, Any]:
    """候補 1 本の採点行。ASR の検査が無ければ cer は None（not_checked）。"""
    row: dict[str, Any] = {"file": file, **m, "f0_median_hz": f0, "violations": violations(m, f0, caption)}
    if check and check.get("verdict") not in (None, "unavailable") and check.get("expected_kana") is not None:
        row["asr"] = {"text": check.get("asr_text"), **kana_stats(check["expected_kana"], check.get("heard_kana") or "")}
        row["cer"] = row["asr"]["cer"]
        row["checked"] = True
    else:
        row["cer"] = None
        row["checked"] = False
    return row


def pick_best(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """違反の少ない順 → 誤り率の低い順（検査していない候補は最後）→ 長さが目標に近い順。"""
    return min(rows, key=lambda r: (
        len(r["violations"]),
        r["cer"] if r["cer"] is not None else 9.0,
        abs(r["sec"] - LIMITS["target_sec"]),
    ))


def why_chosen(best: dict[str, Any], total: int) -> str:
    cer = "未検査" if best["cer"] is None else f"誤り率 {best['cer']}"
    tail = "違反なし" if not best["violations"] else "違反: " + "、".join(best["violations"])
    return f"{cer}・{best['sec']} 秒・{tail}（候補 {total} 本中の最良）"


# ---------------------------------------------------------------- 台詞の関門

def line_gate(check: dict[str, Any] | None, spoken: float | None, gate: dict[str, float] | None = None) -> dict[str, Any]:
    """台詞 1 本の合否。check は speech-check の要約（expected_kana / heard_kana を含む）。

    - 検査が無い・使えない: status="unchecked"（採るが、確かめていないと明記する）。
    - 付け足しの比 > max_added: 混入・暴走。誤り率 > max_cer: 別の文。
    - 1 かなあたり max_sec_per_kana 秒超: 止まらずに上限まで喋った。短い台詞は spoken が short_sec 以内なら見ない。
    """
    g = {**GATE, **(gate or {})}
    if not check or check.get("verdict") in (None, "unavailable") or check.get("expected_kana") is None:
        return {"status": "unchecked", "reason": "speech-check が使えないため確かめていない"}
    stats = kana_stats(check["expected_kana"], check.get("heard_kana") or "")
    kana = len(check["expected_kana"])
    per = round(spoken / max(1, kana), 3) if spoken is not None else None
    calm = per is None or per <= g["max_sec_per_kana"] or (kana <= g["short_kana"] and (spoken or 0) <= g["short_sec"])
    out: dict[str, Any] = {**stats, "sec_per_kana": per, "asr_text": check.get("asr_text")}
    if stats["added_ratio"] > g["max_added"]:
        out.update(status="rejected", reason="混入・暴走（元の文に無い声が足されている）")
    elif stats["cer"] > g["max_cer"]:
        out.update(status="rejected", reason="書き起こしが元の文と離れている（誤り率が高い）")
    elif not calm:
        out.update(status="rejected", reason=f"止まらない（1 かな {per} 秒・上限まで喋り続けた）")
    else:
        out["status"] = "ok"
    return out


def better(a: dict[str, Any], b: dict[str, Any] | None) -> bool:
    """a が b より良い再試行の結果か（ok > unchecked > rejected、同じなら誤り率が低い方）。"""
    if b is None:
        return True
    order = {"ok": 0, "unchecked": 1, "rejected": 2}
    ka = (order.get(a["status"], 3), a.get("cer", 9.0))
    kb = (order.get(b["status"], 3), b.get("cer", 9.0))
    return ka < kb


def punctuation_variant(text: str, index: int) -> str:
    """言葉は変えず、句読点だけを変えた別の読ませ方（同じ文・同じ声では毎回同じ音が返るため）。"""
    body = text.rstrip("。！？…")
    options = [text, "……" + text, text.replace("、", "。"), body + "……", body + "！", "……" + text.replace("、", "。")]
    options = list(dict.fromkeys(options))
    return options[index % len(options)]


def apply_readings(text: str, readings: list[tuple[str, str]]) -> str:
    """読みの置き換え。長い表記から先に当て、1 回の走査で置き換える（置き換えた読みは再度当てない）。"""
    pairs = sorted((p for p in readings if p[0]), key=lambda p: -len(p[0]))
    if not pairs:
        return text
    pattern = re.compile("|".join(re.escape(term) for term, _ in pairs))
    table = dict(pairs)
    return pattern.sub(lambda m: table[m.group(0)], text)


def load_readings(data: Any) -> list[tuple[str, str]]:
    """読み替えの辞書の形 3 つ: {"表記": "読み"} / [{"term", "reading"}] / {"readings": [{term, reading}]}。"""
    if isinstance(data, dict) and isinstance(data.get("readings"), list):
        data = data["readings"]
    if isinstance(data, dict):
        return [(str(k), str(v)) for k, v in data.items()]
    if isinstance(data, list):
        return [(str(i["term"]), str(i["reading"])) for i in data if isinstance(i, dict) and i.get("term") and i.get("reading")]
    raise ValueError("読み替えの辞書は {表記: 読み} か [{term, reading}] の形です")


def preset_record(character: dict[str, Any], *, voice_id: str, voice_name: str,
                  reference_audio: str, seed: int | None, engine: str = "tts.irodori") -> dict[str, Any]:
    """人物のプリセット JSON（`docs/voicecast.md` の形）。"""
    gender, age = parse_gender_age(character.get("caption", ""))
    return {
        "id": character["id"],
        "name": character.get("name") or character["id"],
        "caption": character["caption"],
        "ref_text": character["ref_text"],
        "reference_audio": reference_audio,
        "voice_id": voice_id,
        "voice_name": voice_name,
        "engine": engine,
        "gender": character.get("gender") or gender,
        "age": character.get("age") if character.get("age") is not None else age,
        "seed": seed,
    }
