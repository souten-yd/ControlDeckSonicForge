"""声づくり画面の状態（<out>/review/state.json）。サーバーと AI 側の CLI（cast-state）が同じファイルを触る。

人物ごとの status:
  None       未着手
  submitted  受付済み（固定）。画像の直しは AI の作業待ち、声づくりは作業列で待っている
  ready      声づくりの注文を受け付けた。説明文を直して「候補を作る」を待っている（固定）
  working    作業中（作業列で生成している／AI が画像を直している）
  review     確認待ち（画面で橙に光る）。声づくりは「見本を選ぶ」「決める」、画像は結果の確認
  failed     失敗（サーバーが止まった途中も含む）。「もう一度」で作業を積み直す
  done       採用された。current（性別・年齢・音）が以後の基準
  ok         一致を確かめた
その他: request（受けた依頼）/ result（画像の結果）/ flow（声づくりの途中経過）/ current / history（日時つき・起きた順）
state 全体: {"version":1, "people":{id:{…}}, "jobs":[作業列], "seq":N}
"""

from __future__ import annotations

import contextlib
import fcntl
import glob
import pathlib
import threading
import time
import uuid
from typing import Any, Iterator

from vc_common import VoicecastError, read_json, safe_name, voice_cast, write_json

FIXES = {"ok", "image", "voice", "either"}
LOCKED = {"submitted", "ready", "working", "review", "failed"}
GENDERS = {"男", "女", "中性", "人外・不明"}
KEEP_JOBS = 40


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


class Store:
    def __init__(self, out: str | pathlib.Path):
        self.out = pathlib.Path(out)
        self.dir = self.out / "review"
        self.path = self.dir / "state.json"
        self._lock_path = self.dir / "state.lock"
        self._thread_lock = threading.Lock()

    @contextlib.contextmanager
    def tx(self, write: bool = True) -> Iterator[dict[str, Any]]:
        """スレッドの間と、別のプロセス（cast-state）との間で排他して、state を読み書きする。"""
        self.dir.mkdir(parents=True, exist_ok=True)
        with self._thread_lock, open(self._lock_path, "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            state = read_json(self.path, default={"version": 1, "people": {}, "jobs": [], "seq": 0})
            state.setdefault("people", {})
            state.setdefault("jobs", [])
            state.setdefault("seq", 0)
            yield state
            if write:
                write_json(self.path, state)

    def snapshot(self) -> dict[str, Any]:
        with self.tx(write=False) as state:
            return state


def person(state: dict[str, Any], ident: str) -> dict[str, Any]:
    return state["people"].setdefault(ident, {"status": None, "history": []})


def log(p: dict[str, Any], kind: str, **data: Any) -> None:
    p.setdefault("history", []).append({"kind": kind, "at": now(), **data})


def new_job(state: dict[str, Any], kind: str, ident: str, args: dict[str, Any] | None = None, quiet: bool = False) -> dict[str, Any]:
    state["seq"] += 1
    job = {"jid": f"j{state['seq']}", "kind": kind, "id": ident, "status": "queued", "at": now(), "args": args or {},
           "progress": "", "quiet": quiet}
    state["jobs"].append(job)
    done = [j for j in state["jobs"] if j["status"] in ("done", "failed", "cancelled")]
    for old in done[:-KEEP_JOBS]:
        state["jobs"].remove(old)
    return job


def active_job(state: dict[str, Any], ident: str) -> dict[str, Any] | None:
    return next((j for j in state["jobs"] if j["id"] == ident and j["status"] in ("queued", "running") and not j.get("quiet")), None)


# ---------------------------------------------------------------- 説明文

def clean_age(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        age = int(value)
    except (TypeError, ValueError):
        raise VoicecastError(f"年齢は整数です: {value!r}") from None
    if not 0 <= age <= 200:
        raise VoicecastError("年齢は 0〜200 です")
    return age


def append_note(caption: str, note: str) -> str:
    """利用者の注文を、説明文の末尾の一文として足す。"""
    note = " ".join(str(note or "").split())
    if not note:
        return caption
    if note[-1] not in "。！？.!?":
        note += "。"
    return caption.rstrip() + ("" if caption.rstrip().endswith("。") else "。") + note


def initial_caption(caption: str, gender: str | None, age: int | None, note: str) -> str:
    """今の caption に、正解の性別・年齢を apply と同じ規則で当て、注文を末尾に足す。"""
    if gender in ("男", "女", "中性"):
        caption = voice_cast.retarget_caption(caption, gender, age)
    return append_note(caption, note)


# ---------------------------------------------------------------- 受付

def accept_drafts(state: dict[str, Any], items: list[Any], captions: dict[str, Any]) -> tuple[list[str], list[str]]:
    """下書きを受け付ける。固定中の人物は受けない。一致は即 ok、画像は AI の待ち、声・どちらかは声づくりの入口へ。"""
    accepted, skipped = [], []
    for it in items:
        if not isinstance(it, dict):
            continue
        ident, fix = str(it.get("id") or ""), it.get("fix")
        if ident not in captions or fix not in FIXES:
            continue
        p = person(state, ident)
        if p.get("status") in LOCKED:
            skipped.append(ident)
            continue
        gender = it.get("gender") if it.get("gender") in GENDERS else None
        age = clean_age(it.get("age"))
        note = str(it.get("note") or "")[:500]
        req = {"rid": uuid.uuid4().hex[:8], "at": now(), "fix": fix, "gender": gender, "age": age, "note": note,
               "name": captions[ident].get("name")}
        log(p, "request", **req)
        if fix == "ok":
            p.update(status="ok", request=None, current={**(p.get("current") or {}), "gender": gender, "age": age})
        elif fix == "image":
            p.update(status="submitted", request=req, result=None)
        else:
            c = captions[ident]
            p.update(status="ready", request=req, result=None, flow={
                "phase": "caption", "round": (p.get("flow") or {}).get("round", 0), "trial_n": 0,
                "caption": initial_caption(c["caption"], gender, age, note), "ref_text": c.get("ref_text", ""),
                "gender": gender, "age": age, "candidates": [], "picked": None, "recommended": None, "trial": None})
        accepted.append(ident)
    return accepted, skipped


# ---------------------------------------------------------------- GPU

def gpu_info() -> list[dict[str, Any]]:
    """/sys/class/drm の VRAM の使用量（読めるものだけ）。"""
    cards = []
    for dev in sorted(glob.glob("/sys/class/drm/card[0-9]*/device")):
        try:
            used = int(pathlib.Path(dev, "mem_info_vram_used").read_text())
            total = int(pathlib.Path(dev, "mem_info_vram_total").read_text())
        except (OSError, ValueError):
            continue
        cards.append({"card": pathlib.Path(dev).parent.name, "used_mb": used // 2**20, "total_mb": total // 2**20})
    return cards


# ---------------------------------------------------------------- AI 側の CLI（画像の直し）

def image_cli(args: Any) -> int:
    """cast-state list|working|review。画像の直しを受けた AI が状態を進める。"""
    import shutil
    store = Store(args.out)
    with store.tx() as state:
        people = state["people"]
        if args.what == "list":
            for ident, p in people.items():
                if (args.id in (None, p.get("status"))) and (p.get("request") or {}).get("fix") == "image":
                    print(ident, p.get("status"), (p.get("request") or {}).get("note", ""))
            return 0
        p = people.get(args.id or "")
        if p is None:
            raise VoicecastError(f"{args.id} は受け付けていません")
        if p.get("status") not in ("submitted", "working") or (p.get("request") or {}).get("fix") != "image":
            raise VoicecastError(f"{args.id} は {p.get('status')}（画像の直しの作業待ちではない）")
        if args.what == "working":
            p["status"] = "working"
        else:
            image = ""
            if args.image:
                source = pathlib.Path(args.image)
                if not source.is_file():
                    raise VoicecastError(f"画像がありません: {source}")
                image = f"img/{safe_name(args.id)}-new-{uuid.uuid4().hex[:4]}{source.suffix.lower()}"
                (store.dir / "img").mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, store.dir / image)
            p.update(status="review", result={"url": args.url or "", "summary": args.summary or "", "image": image, "at": now(),
                                              "rid": (p.get("request") or {}).get("rid")})
            log(p, "result", url=args.url or "", summary=args.summary or "", image=image)
        print(args.id, p["status"])
    return 0
