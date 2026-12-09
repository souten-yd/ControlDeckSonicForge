"""声づくり画面の作業列と、ボタンの動き（候補を作る → 見本を選ぶ → 参照音声で試す → 決める）。

GPU は 1 枚なので、生成は 1 本の作業列で順に回す。ボタンは作業列へ積むだけで、画面は state の読み直しで進み具合を見る。
作業の種類: design（候補 N 本）/ trial（仮の声を登録して台詞を読む）/ adopt（本採用の名前で登録し直す）/ cleanup（仮の声を消す）。
出力フォルダ: <out>/<id>/round-N/cand-K.wav, gen.json ・ round-N/trial-M/line-L.wav ・ 採用で <out>/<id>/chosen.wav,
<out>/presets/<id>.json, <out>/index.json（CLI の synth がそのまま読める）。
"""

from __future__ import annotations

import pathlib
import shutil
import threading
import traceback
from typing import Any

from vc_common import SonicClient, VoicecastError, read_json, safe_name, stopped, voice_cast, write_json
from vc_stages import SEEDS, load_lines
from vc_state import LOCKED, Store, active_job, append_note, clean_age, log, new_job, now, person

TRIAL_LINES = 4


class Flow:
    def __init__(self, out: pathlib.Path, captions_path: str, *, client: SonicClient, lines_path: str | None = None,
                 readings_path: str | None = None, prefix: str = "voicecast", n: int = 4, replace_voices: bool = False):
        self.out = pathlib.Path(out)
        self.captions_path = captions_path
        self.client = client
        self.lines_path = lines_path
        self.readings_path = readings_path
        self.prefix = prefix
        self.n = n
        self.replace_voices = replace_voices
        self.store = Store(out)
        self.wake = threading.Event()
        self.quit = threading.Event()
        self.thread: threading.Thread | None = None

    # ---------------------------------------------------------------- 起動・停止

    def captions(self) -> dict[str, Any]:
        return read_json(self.captions_path)

    def start(self) -> None:
        self.recover()
        self.thread = threading.Thread(target=self._loop, name="voicecast-worker", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.quit.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=5)

    def recover(self) -> None:
        """サーバーを止めた途中の作業は「失敗・もう一度」にする（待ちの作業はそのまま再開する）。"""
        with self.store.tx() as state:
            for job in state["jobs"]:
                if job["status"] == "running":
                    self._fail(state, job, "サーバーが止まった途中の作業です。もう一度を押してください")
            for ident, p in state["people"].items():
                if p.get("flow") and p.get("status") in ("submitted", "working") and not active_job(state, ident):
                    p["status"] = "failed"
                    p["flow"]["error"] = "サーバーが止まった途中の作業です。もう一度を押してください"
                    p["flow"]["failed_job"] = p["flow"].get("failed_job") or {"kind": "design", "args": {"caption": p["flow"]["caption"]}}

    def _fail(self, state: dict[str, Any], job: dict[str, Any], message: str) -> None:
        job.update(status="failed", error=message, finished=now())
        p = person(state, job["id"])
        if job.get("quiet"):
            log(p, "cleanup_failed", error=message)
            return
        if p.get("flow"):
            p["status"] = "failed"
            p["flow"]["error"] = message
            p["flow"]["failed_job"] = {"kind": job["kind"], "args": job["args"]}
        log(p, "failed", job=job["kind"], error=message)

    # ---------------------------------------------------------------- 作業列

    def _loop(self) -> None:
        while not self.quit.is_set():
            job = self._next()
            if job is None:
                self.wake.wait(1.0)
                self.wake.clear()
                continue
            try:
                getattr(self, "_do_" + job["kind"])(job)
            except VoicecastError as exc:
                self._finish_failed(job, str(exc))
            except Exception as exc:  # noqa: BLE001  作業列は止めない
                traceback.print_exc()
                self._finish_failed(job, f"{type(exc).__name__}: {exc}")

    def _next(self) -> dict[str, Any] | None:
        if stopped(self.out):
            return None
        with self.store.tx() as state:
            if any(j["status"] == "running" for j in state["jobs"]):
                return None
            job = next((j for j in state["jobs"] if j["status"] == "queued"), None)
            if job is None:
                return None
            job.update(status="running", started=now())
            if not job.get("quiet"):
                person(state, job["id"])["status"] = "working"
            return dict(job)

    def _finish_failed(self, job: dict[str, Any], message: str) -> None:
        with self.store.tx() as state:
            live = next(j for j in state["jobs"] if j["jid"] == job["jid"])
            self._fail(state, live, message)

    def _progress(self, job: dict[str, Any], text: str) -> None:
        with self.store.tx() as state:
            next(j for j in state["jobs"] if j["jid"] == job["jid"])["progress"] = text

    def _done(self, job: dict[str, Any]) -> None:
        with self.store.tx() as state:
            live = next(j for j in state["jobs"] if j["jid"] == job["jid"])
            live.update(status="done", finished=now(), progress="")

    def enqueue_wake(self) -> None:
        self.wake.set()

    # ---------------------------------------------------------------- 作業の中身

    def _character(self, ident: str, flow: dict[str, Any]) -> dict[str, Any]:
        return {"id": ident, "caption": flow["caption"], "ref_text": flow["ref_text"]}

    def _cleanup(self, ident: str) -> None:
        """前の仮の声を消す（失敗しても作業は続ける）。"""
        with self.store.tx() as state:
            ids = list((person(state, ident).get("flow") or {}).get("cleanup") or [])
        for voice_id in ids:
            try:
                self.client.delete_voice(voice_id)
            except VoicecastError:
                pass
        if ids:
            with self.store.tx() as state:
                flow = person(state, ident).get("flow") or {}
                flow["cleanup"] = [v for v in flow.get("cleanup", []) if v not in ids]

    def _do_cleanup(self, job: dict[str, Any]) -> None:
        self._cleanup(job["id"])
        self._done(job)

    def _do_design(self, job: dict[str, Any]) -> None:
        ident, rnd = job["id"], job["args"]["round"]
        self._cleanup(ident)
        with self.store.tx(write=False) as state:
            flow = dict(person(state, ident)["flow"])
        folder = self.out / safe_name(ident) / f"round-{rnd}"
        meta_path = folder / "gen.json"
        meta = read_json(meta_path, default={})
        rows: list[dict[str, Any]] = []
        for k in range(1, self.n + 1):
            self._progress(job, f"候補 {k}/{self.n} を作っています")
            seed = (SEEDS[(k - 1) % len(SEEDS)] + 7919 * (rnd - 1) + 104729 * ((k - 1) // len(SEEDS))) % 2147483647
            wav = folder / f"cand-{k}.wav"
            row = meta.get(str(k))
            if not (row and row.get("status") == "ok" and wav.exists()):  # 途中から再開するとき、作った分は飛ばす
                reply = self.client.cast({"stage": "design", "character": self._character(ident, flow),
                                          "candidates": 1, "seeds": [seed]})
                got = reply["candidates"][0]
                if got.get("status") != "ok":
                    row = {"k": k, "seed": seed, "status": "failed", "error": str(got.get("error") or "作れなかった")}
                else:
                    self.client.download_asset(got["asset_id"], wav)
                    row = {"k": k, "seed": got.get("seed", seed), "status": "ok", "asset_id": got["asset_id"],
                           "sec": got.get("sec"), "f0": got.get("f0_median_hz"), "cer": got.get("cer"),
                           "checked": bool(got.get("checked")), "violations": got.get("violations") or [],
                           "asr_text": (got.get("asr") or {}).get("text")}
                meta[str(k)] = row
                write_json(meta_path, meta)
            row = {**row, "k": k, "wav": str(wav.relative_to(self.out))}
            rows.append(row)
        good = [r for r in rows if r["status"] == "ok"]
        if not good:
            raise VoicecastError("候補を 1 本も作れませんでした: " + "; ".join(r.get("error", "") for r in rows)[:300])
        best = voice_cast.pick_best([{**r, "cer": r.get("cer"), "sec": r.get("sec") or 0.0} for r in good])
        recommended = best["k"]
        reason = voice_cast.why_chosen(best, len(good))
        with self.store.tx() as state:
            p = person(state, ident)
            p["flow"].update(phase="pick", round=rnd, candidates=rows, recommended=recommended, reason=reason, picked=recommended,
                             trial=None, error=None, failed_job=None)
            p["status"] = "review"
            log(p, "design", round=rnd, caption=flow["caption"], recommended=recommended, reason=reason,
                candidates=[{k: r.get(k) for k in ("k", "seed", "status", "sec", "f0", "cer", "violations", "wav")} for r in rows])
            live = next(j for j in state["jobs"] if j["jid"] == job["jid"])
            live.update(status="done", finished=now(), progress="")

    def _lines_for(self, ident: str, ref_text: str) -> list[dict[str, str]]:
        lines = []
        if self.lines_path:
            mine = [i for i in load_lines(self.lines_path) if i["speaker"] == ident]
            step = max(1, len(mine) // TRIAL_LINES)
            lines = mine[::step][:TRIAL_LINES]
        return lines or [{"key": f"{ident}/ref", "speaker": ident, "text": ref_text}]

    def _do_trial(self, job: dict[str, Any]) -> None:
        ident = job["id"]
        with self.store.tx(write=False) as state:
            flow = dict(person(state, ident)["flow"])
        picked = next((r for r in flow["candidates"] if r["k"] == flow["picked"] and r["status"] == "ok"), None)
        if picked is None:
            raise VoicecastError("選んだ見本がありません")
        self._cleanup(ident)
        name = f"{self.prefix}-{ident}-trial"
        self._progress(job, "仮の声を登録しています")
        for voice in self.client.voices():
            if voice.get("name") == name:  # 前の試しの仮の声（この画面が作った名前）だけを消す
                self.client.delete_voice(voice["voice_id"])
        reply = self.client.cast({"stage": "preset", "character": self._character(ident, flow), "asset_id": picked["asset_id"],
                                  "voice_name": name, "seed": picked.get("seed")})
        voice_id = reply["voice_id"]
        with self.store.tx() as state:  # 作った仮の声を覚える（途中で止まっても消せる）
            f = person(state, ident)["flow"]
            f["cleanup"] = [*f.get("cleanup", []), voice_id]
            trial_n = f["trial_n"] = f.get("trial_n", 0) + 1
        readings = voice_cast.load_readings(read_json(self.readings_path)) if self.readings_path else []
        lines = self._lines_for(ident, flow["ref_text"])
        folder = self.out / ident / f"round-{flow['round']}" / f"trial-{trial_n}"
        results = []
        for n, item in enumerate(lines, 1):
            self._progress(job, f"台詞 {n}/{len(lines)} を読んでいます")
            spoken = voice_cast.apply_readings(item["text"], readings)
            got = self.client.cast({"stage": "synth", "voice_id": voice_id, "attempts": 3, "lines": [{"key": item["key"], "text": spoken}]})["lines"][0]
            row = {"key": item["key"], "text": item["text"], "status": got["status"], "cer": got.get("cer"),
                   "added_ratio": got.get("added_ratio"), "asr_text": got.get("asr_text"), "reason": got.get("reason")}
            if got["status"] in ("ok", "unchecked") and got.get("asset_id"):
                target = folder / f"line-{n}.wav"
                self.client.download_asset(got["asset_id"], target)
                row["wav"] = str(target.relative_to(self.out))
            results.append(row)
        with self.store.tx() as state:
            p = person(state, ident)
            p["flow"].update(phase="trial", trial={"n": trial_n, "voice_id": voice_id, "voice_name": name, "lines": results,
                                                   "candidate": picked["k"]}, error=None, failed_job=None)
            p["status"] = "review"
            log(p, "trial", round=flow["round"], candidate=picked["k"], trial=trial_n, lines=results)
            live = next(j for j in state["jobs"] if j["jid"] == job["jid"])
            live.update(status="done", finished=now(), progress="")

    def _do_adopt(self, job: dict[str, Any]) -> None:
        ident = job["id"]
        with self.store.tx(write=False) as state:
            p = person(state, ident)
            flow, adopted_before = dict(p["flow"]), (p.get("current") or {}).get("voice_name")
        trial = flow.get("trial") or {}
        picked = next((r for r in flow["candidates"] if r["k"] == trial.get("candidate")), None)
        if picked is None:
            raise VoicecastError("試した見本がありません")
        name = f"{self.prefix}-{ident}"
        self._progress(job, "本採用の声を登録しています")
        self._cleanup(ident)
        preset_file = self.out / "presets" / f"{ident}.json"
        for voice in self.client.voices():
            if voice.get("name") != name:
                continue
            if not (self.replace_voices or preset_file.exists() or adopted_before == name):
                raise VoicecastError(f"同名の声があります: {name}（この画面で作った声ではないので消しません。--replace-voices で置き換えを許せます）")
            self.client.delete_voice(voice["voice_id"])
        character = self._character(ident, flow)
        reply = self.client.cast({"stage": "preset", "character": character, "asset_id": picked["asset_id"],
                                  "voice_name": name, "seed": picked.get("seed")})
        wav = self.out / picked["wav"]
        chosen = self.out / ident / "chosen.wav"
        shutil.copyfile(wav, chosen)
        captions = self.captions()
        c = captions[ident]
        gender, age = flow.get("gender") or c.get("gender"), flow.get("age") if flow.get("age") is not None else c.get("age")
        record = voice_cast.preset_record({**character, "name": c.get("name"), "gender": gender, "age": age},
                                          voice_id=reply["voice_id"], voice_name=name, reference_audio=f"{ident}/chosen.wav",
                                          seed=picked.get("seed"))
        write_json(preset_file, record)
        index = read_json(self.out / "index.json", default={})
        index[ident] = {"name": c.get("name", ident), "caption": flow["caption"], "ref_text": flow["ref_text"],
                        "candidates": flow["candidates"], "chosen": str(wav.relative_to(self.out / ident)), "seed": picked.get("seed"),
                        "reason": flow.get("reason")}
        write_json(self.out / "index.json", index)
        c.update(caption=flow["caption"], gender=gender, age=age)
        c.pop("redo", None)
        write_json(self.captions_path, captions)
        audio = {"ref": str(wav.relative_to(self.out)), "lines": [{"t": r["text"], "a": r["wav"]} for r in trial.get("lines", []) if r.get("wav")]}
        with self.store.tx() as state:
            p = person(state, ident)
            p["current"] = {"gender": gender, "age": age, "caption": flow["caption"], "voice_id": reply["voice_id"],
                            "voice_name": name, "audio": audio, "round": flow["round"], "candidate": picked["k"]}
            p["flow"].update(phase="decided", error=None, failed_job=None)
            p["status"] = "done"
            log(p, "adopt", round=flow["round"], candidate=picked["k"], voice_name=name, voice_id=reply["voice_id"], caption=flow["caption"])
            live = next(j for j in state["jobs"] if j["jid"] == job["jid"])
            live.update(status="done", finished=now(), progress="")

    # ---------------------------------------------------------------- ボタン

    def act(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        action, ident = str(body.get("action") or ""), str(body.get("id") or "")
        handler = getattr(self, "_act_" + action, None)
        if handler is None or ident not in self.captions():
            return 400, {"ok": False, "error": "bad_request"}
        try:
            with self.store.tx() as state:
                p = person(state, ident)
                result = handler(state, p, ident, body)
        except VoicecastError as exc:
            return 409, {"ok": False, "error": str(exc)}
        self.wake.set()
        return 200, {"ok": True, **(result or {})}

    @staticmethod
    def _need(p: dict[str, Any], statuses: tuple[str, ...], phases: tuple[str, ...] | None = None) -> dict[str, Any]:
        flow = p.get("flow") or {}
        if p.get("status") not in statuses or (phases is not None and flow.get("phase") not in phases):
            raise VoicecastError(f"今は受け付けられません（状態: {p.get('status')}）")
        return flow

    def _act_design(self, state, p, ident, body):  # 候補を作る／作り直す
        flow = self._need(p, ("ready", "review"), ("caption", "pick", "trial"))
        caption = str(body.get("caption") or flow["caption"]).strip()
        if not caption or len(caption) > 1500:
            raise VoicecastError("説明文は 1〜1500 字です")
        if flow.get("trial"):
            flow["cleanup"] = [*flow.get("cleanup", []), flow["trial"]["voice_id"]]
            flow["trial"] = None
        flow["caption"] = caption
        flow["round_next"] = flow["round"] + 1
        p["prev_status"] = p["status"]
        p["status"] = "submitted"
        new_job(state, "design", ident, {"round": flow["round"] + 1, "caption": caption})
        log(p, "design_request", round=flow["round"] + 1, caption=caption)

    def _act_pick(self, state, p, ident, body):  # 見本を選ぶ
        flow = self._need(p, ("review",), ("pick",))
        k = body.get("k")
        if not any(r["k"] == k and r["status"] == "ok" for r in flow["candidates"]):
            raise VoicecastError("その候補はありません")
        flow["picked"] = k
        log(p, "pick", round=flow["round"], candidate=k)

    def _act_trial(self, state, p, ident, body):  # 参照音声で試す
        flow = self._need(p, ("review",), ("pick",))
        if flow.get("picked") is None:
            raise VoicecastError("先に見本を選んでください")
        p["status"] = "submitted"
        new_job(state, "trial", ident, {"candidate": flow["picked"]})

    def _act_adopt(self, state, p, ident, body):  # 採用
        self._need(p, ("review",), ("trial",))
        p["status"] = "submitted"
        new_job(state, "adopt", ident)

    def _act_another(self, state, p, ident, body):  # 別の候補にする
        flow = self._need(p, ("review",), ("trial",))
        flow.update(phase="pick", picked=None, cleanup=[*flow.get("cleanup", []), flow["trial"]["voice_id"]], trial=None)
        new_job(state, "cleanup", ident, quiet=True)
        log(p, "another", round=flow["round"])

    def _act_redo(self, state, p, ident, body):  # 作り直す（注文を足せる）
        flow = self._need(p, ("review",), ("pick", "trial"))
        if flow.get("trial"):
            flow["cleanup"] = [*flow.get("cleanup", []), flow["trial"]["voice_id"]]
            new_job(state, "cleanup", ident, quiet=True)
        note = str(body.get("note") or "")[:500]
        flow.update(phase="caption", caption=append_note(flow["caption"], note), trial=None, picked=None)
        p["status"] = "ready"
        log(p, "redo", note=note)

    def _act_stop(self, state, p, ident, body):  # 声づくりをやめる（未着手へ戻す）
        flow = self._need(p, ("ready", "review", "failed"))
        if flow.get("trial"):
            flow["cleanup"] = [*flow.get("cleanup", []), flow["trial"]["voice_id"]]
            new_job(state, "cleanup", ident, quiet=True)
        p.update(status=None, request=None, flow=None)
        log(p, "stop")

    def _act_retry(self, state, p, ident, body):  # 失敗をもう一度
        flow = self._need(p, ("failed",))
        failed = flow.get("failed_job") or {}
        if failed.get("kind") not in ("design", "trial", "adopt"):
            raise VoicecastError("もう一度できる作業がありません")
        args = dict(failed.get("args") or {})
        flow.update(error=None, failed_job=None)
        p["status"] = "submitted"
        new_job(state, failed["kind"], ident, args)
        log(p, "retry", job=failed["kind"])

    def _act_cancel(self, state, p, ident, body):  # 待ちの作業を取り消す
        job = active_job(state, ident)
        if job is None or job["status"] != "queued":
            raise VoicecastError("取り消せる待ちの作業がありません")
        job.update(status="cancelled", finished=now())
        flow = p.get("flow") or {}
        p["status"] = p.pop("prev_status", None) or ("review" if flow.get("candidates") else "ready")
        if p["status"] not in ("ready", "review"):
            p["status"] = "review" if flow.get("candidates") else "ready"
        log(p, "cancel", job=job["kind"])

    def _act_reopen(self, state, p, ident, body):  # 採用・一致をやり直す
        self._need(p, ("done", "ok"))
        p.update(status=None, request=None)
        p["flow"] = None
        log(p, "reopen")

    def _act_accept_image(self, state, p, ident, body):  # 画像の結果を採用
        self._need(p, ("review",))
        req = p.get("request") or {}
        if req.get("fix") != "image":
            raise VoicecastError("画像の直しではありません")
        p["current"] = {**(p.get("current") or {}), "gender": req.get("gender"), "age": req.get("age"),
                        "image": (p.get("result") or {}).get("image")}
        p["status"] = "done"
        log(p, "accept_image")

    def _act_redo_image(self, state, p, ident, body):  # 画像をもう一度
        self._need(p, ("review",))
        req = dict(p.get("request") or {})
        if req.get("fix") != "image":
            raise VoicecastError("画像の直しではありません")
        note = str(body.get("note") or "")[:500]
        req.update(note=note or req.get("note", ""))
        p.update(status="submitted", request=req)
        log(p, "redo_image", note=note)

    def save(self, items: Any) -> dict[str, Any]:
        from vc_state import accept_drafts
        if not isinstance(items, list):
            raise VoicecastError("items が配列ではありません")
        with self.store.tx() as state:
            accepted, skipped = accept_drafts(state, items, self.captions())
        return {"ok": True, "accepted": accepted, "skipped": skipped}
