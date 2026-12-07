"""読み上げの後の検査と、検査に落ちたときの作り直し。

2026-12-07 利用者「読みの辞書とチェック機能を SonicForge に導入すること」。ChaosHead の台詞で
(1) Qwen3-TTS の声の複製で、声を作ったときの見本の文が台詞の頭に混ざる（デモ 37 行中 7 行）、
(2) 同じ語を繰り返す暴走、(3) 漢字の読み違い、が多かった。

読み上げた音を日本語 ASR（Haas-ja、CPU）で書き起こし、読み（かな）にそろえて台本と比べる。
- 長さの比が大きい（混入・暴走）・小さい（読み落とし）・近さがとても低い（崩れ）ものは、
  seed を変えて作り直す（回数の上限つき）。いちばん良かったものを返す。
- 読み違いの語は「辞書の候補」として結果に載せる（画面から 1 押しで辞書に足せる）。

検査の部品（speech-check）が入っていなければ何もしない。日本語の文だけを見る。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any

from .config import Settings

RUNTIME_ID = "speech-check-cpu"
RETRY_VERDICTS = frozenset({"contaminated", "truncated", "garbled"})
DEFAULT_MAX_RETRIES = 2
MAX_RETRIES_LIMIT = 5
CHECK_TIMEOUT_SEC = 180
THREADS = 4
_JAPANESE = re.compile(r"[぀-ヿ㐀-鿿]")
# Haas-ja は 1 回 1 GiB 前後を使う。同時に何本も走らせない。
_gate = asyncio.Semaphore(1)


class CheckUnavailable(RuntimeError):
    pass


def runtime_python(settings: Settings) -> Path | None:
    path = settings.runtime_dir / RUNTIME_ID / "bin/python"
    return path if path.exists() and path.stat().st_size > 32 else None


def options(inp: dict[str, Any]) -> dict[str, Any]:
    """要求の `input.speech_check` を読む。既定は auto（部品があれば検査し、作り直しは 2 回まで）。"""
    raw = inp.get("speech_check")
    if raw in (None, "auto", True):
        raw = {}
    if raw in ("off", False):
        return {"mode": "off", "max_retries": 0}
    if raw == "report":
        raw = {"mode": "report"}
    if not isinstance(raw, dict):
        raise ValueError("speech_check は auto / off / report か {mode, max_retries}")
    mode = str(raw.get("mode") or "auto")
    if mode not in {"auto", "off", "report"}:
        raise ValueError("speech_check.mode は auto / off / report")
    retries = raw.get("max_retries", DEFAULT_MAX_RETRIES)
    if not isinstance(retries, int) or isinstance(retries, bool) or not 0 <= retries <= MAX_RETRIES_LIMIT:
        raise ValueError(f"speech_check.max_retries は 0〜{MAX_RETRIES_LIMIT}")
    return {"mode": mode, "max_retries": 0 if mode == "report" else retries}


def applies_to(text: str) -> bool:
    return bool(_JAPANESE.search(text or ""))


def reference_texts(request: dict[str, Any]) -> list[str]:
    """声の見本の書き起こし（混入して聞こえうる文）。声の複製は見本の文の続きを喋ることがある。"""
    inp = request.get("input") or {}
    recipe = ((inp.get("_internal_voice") or {}).get("recipe")) or {}
    texts = [recipe.get("reference_text"), recipe.get("anchor_text"), inp.get("reference_text")]
    references = recipe.get("references")
    if isinstance(references, dict):
        texts.extend((item or {}).get("text") for item in references.values() if isinstance(item, dict))
    seen: list[str] = []
    for text in texts:
        if isinstance(text, str) and text.strip() and text.strip() not in seen:
            seen.append(text.strip())
    return seen[:6]


async def check(
    settings: Settings, audio: Path, expected: str, references: list[str] | None = None,
    trim_to: Path | None = None,
) -> dict[str, Any]:
    python = runtime_python(settings)
    if python is None:
        raise CheckUnavailable("speech-check is not installed")
    script = settings.repo_root / "worker_packs" / "speech_check" / "worker.py"
    env = {
        **os.environ,
        "HF_HOME": str(settings.models_dir / "huggingface"),
        "HF_HUB_OFFLINE": "1",
        "PYTHONPATH": str(settings.repo_root),
        # GPU は使わない。ROCm の初期化もさせない。
        "HIP_VISIBLE_DEVICES": "",
        "CUDA_VISIBLE_DEVICES": "",
        "OMP_NUM_THREADS": str(THREADS),
    }
    payload = {"audio": str(audio), "expected": expected, "threads": THREADS, "references": references or [],
               "trim_to": str(trim_to) if trim_to else None}
    async with _gate:
        proc = await asyncio.create_subprocess_exec(
            str(python), str(script),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            start_new_session=os.name != "nt",
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate((json.dumps(payload, ensure_ascii=False) + "\n").encode()),
                timeout=CHECK_TIMEOUT_SEC,
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise CheckUnavailable("speech check timed out") from None
    for line in reversed(stdout.decode(errors="replace").splitlines()):
        if not line.startswith("{"):
            continue
        event = json.loads(line)
        if event.get("type") == "result":
            return event["payload"]
        if event.get("type") == "error":
            raise CheckUnavailable(str(event.get("message") or "speech check failed")[:500])
    raise CheckUnavailable(
        "speech check returned no result: " + stderr.decode(errors="replace")[-300:]
    )


def score(result: dict[str, Any]) -> tuple:
    """作り直した中から選ぶ順。作り直しの理由が無いもの → 近さが高いもの → 長さの比が 1 に近いもの。"""
    return (
        result.get("verdict") not in RETRY_VERDICTS,
        float(result.get("similarity") or 0.0),
        -abs(1.0 - float(result.get("length_ratio") or 0.0)),
    )


def summary(result: dict[str, Any], attempts: list[dict[str, Any]]) -> dict[str, Any]:
    """job の結果に載せる形。辞書の候補は {term, reading（台本の読み）, heard} で返す。"""
    return {
        "verdict": result.get("verdict"),
        "similarity": result.get("similarity"),
        "length_ratio": result.get("length_ratio"),
        "asr_text": result.get("asr_text"),
        "expected_kana": result.get("expected_kana"),
        "heard_kana": result.get("heard_kana"),
        "asr_sec": result.get("asr_sec"),
        "duration_sec": result.get("duration_sec"),
        "runaway": bool(result.get("runaway")),
        "trimmed_head_sec": result.get("trimmed_head_sec"),
        "leaked_head": result.get("leaked_head"),
        "attempts": attempts,
        "dictionary_candidates": [
            {"term": item["term"], "reading": item["expected"], "heard": item.get("heard", "")}
            for item in result.get("mismatches") or []
        ],
    }
