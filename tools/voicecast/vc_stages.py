"""voicecast の段: design / score / preset / synth / apply。

出力フォルダの形（すべて再開できる。済みのものは飛ばす）:
  <out>/<id>/cand-N.wav, gen.json      design の候補と、生成の記録（seed・asset_id・ASR の検査）
  <out>/index.json                     score の結果（候補ごとの採点と選んだ 1 本）。<id>/chosen.wav も
  <out>/presets/<id>.json              preset の結果（人物のプリセット）
  <out>/wav/<key>.wav, log.jsonl       synth の結果（1 行 1 件）
  <out>/_previous/                     apply が下げた古い結果
"""

from __future__ import annotations

import pathlib
import shutil
from typing import Any

from vc_common import (SonicClient, VoicecastError, append_jsonl, now_stamp, read_json, read_jsonl, safe_name,
                    stopped, voice_cast, write_json)

SEEDS = [1101, 2202, 3303, 4404, 5505, 6606]


def _ids(captions: dict[str, Any], only: list[str] | None) -> list[str]:
    ids = [safe_name(i) for i in (only or list(captions))]
    missing = [i for i in ids if i not in captions]
    if missing:
        raise VoicecastError("captions.json に無い人物です: " + ", ".join(missing))
    return ids


# ---------------------------------------------------------------- design

def design(client: SonicClient, captions_path: str, out: pathlib.Path, *, n: int = 3, only: list[str] | None = None) -> dict[str, Any]:
    if not 1 <= n <= len(SEEDS):
        raise VoicecastError(f"--n は 1〜{len(SEEDS)} です")
    captions = read_json(captions_path)
    made = failed = 0
    for ident in _ids(captions, only):
        c = captions[ident]
        folder = out / ident
        meta_path = folder / "gen.json"
        meta = read_json(meta_path, default={})
        todo = [k for k in range(1, n + 1) if not (folder / f"cand-{k}.wav").exists()]
        if not todo:
            continue
        if stopped(out):
            print("STOP")
            break
        reply = client.cast({
            "stage": "design",
            "character": {"id": ident, "caption": c["caption"], "ref_text": c["ref_text"]},
            "candidates": len(todo), "seeds": [SEEDS[k - 1] for k in todo],
        })
        for k, row in zip(todo, reply["candidates"]):
            if row.get("status") != "ok":
                failed += 1
                meta[str(k)] = {"seed": SEEDS[k - 1], "status": "failed", "error": row.get("error")}
                continue
            client.download_asset(row["asset_id"], folder / f"cand-{k}.wav")
            meta[str(k)] = {"seed": row["seed"], "asset_id": row["asset_id"], "status": "ok",
                            "checked": row.get("checked", False), "asr": row.get("asr")}
            made += 1
        write_json(meta_path, meta)
        print(f"{ident}: 候補 {len(todo)} 本（成功 {sum(1 for k in todo if meta[str(k)]['status'] == 'ok')}）")
    return {"made": made, "failed": failed}


# ---------------------------------------------------------------- score

def score(captions_path: str, out: pathlib.Path, *, only: list[str] | None = None) -> dict[str, Any]:
    """候補を測って 1 本選ぶ（ネットワークは使わない）。ASR の検査は design が記録した gen.json から読む。"""
    captions = read_json(captions_path)
    index = read_json(out / "index.json", default={})
    chosen = 0
    for ident in _ids(captions, only):
        c = captions[ident]
        folder = out / ident
        files = sorted(folder.glob("cand-*.wav"), key=lambda p: int(p.stem.split("-")[1]))
        if not files:
            continue
        meta = read_json(folder / "gen.json", default={})
        rows = []
        for path in files:
            samples, rate = voice_cast.read_wav(path)
            row = voice_cast.candidate_row(path.name, voice_cast.measure(samples, rate), voice_cast.f0_median(samples, rate), c["caption"], None)
            info = meta.get(path.stem.split("-")[1]) or {}
            if info.get("asr"):
                row.update(asr=info["asr"], cer=info["asr"]["cer"], checked=True)
            row["seed"] = info.get("seed")
            rows.append(row)
        best = voice_cast.pick_best(rows)
        shutil.copyfile(folder / best["file"], folder / "chosen.wav")
        index[ident] = {"name": c.get("name", ident), "caption": c["caption"], "ref_text": c["ref_text"], "candidates": rows,
                        "chosen": best["file"], "seed": best.get("seed"), "reason": voice_cast.why_chosen(best, len(rows))}
        write_json(out / "index.json", index)
        chosen += 1
        print(f"{ident}: {index[ident]['reason']}")
    return {"scored": chosen}


# ---------------------------------------------------------------- preset

def preset(client: SonicClient, captions_path: str, out: pathlib.Path, *, only: list[str] | None = None,
           prefix: str = "voicecast", replace: bool = False) -> dict[str, Any]:
    captions = read_json(captions_path)
    index = read_json(out / "index.json", default={})
    existing = {v.get("name"): v for v in client.voices()}
    made = 0
    for ident in _ids(captions, only):
        c = captions[ident]
        target = out / "presets" / f"{ident}.json"
        if ident not in index or not (out / ident / "chosen.wav").exists():
            print(f"{ident}: 選んだ見本がありません（先に score）")
            continue
        redo = replace or bool(c.get("redo"))
        if target.exists() and not redo:
            continue
        name = f"{prefix}-{ident}"
        if name in existing:
            if not redo:
                raise VoicecastError(f"同名の声があります: {name}（作り直すなら --replace。別の声と間違えて消さないため既定では止めます）")
            client.delete_voice(existing[name]["voice_id"])
        upload_id = client.upload(out / ident / "chosen.wav")
        voice = client.create_clone_voice(name, upload_id, c["ref_text"])
        record = voice_cast.preset_record(
            {"id": ident, "name": c.get("name"), "caption": c["caption"], "ref_text": c["ref_text"],
             "gender": c.get("gender"), "age": c.get("age")},
            voice_id=voice["voice_id"], voice_name=name, reference_audio=f"{ident}/chosen.wav", seed=index[ident].get("seed"))
        write_json(target, record)
        if c.get("redo"):
            c.pop("redo")
            write_json(captions_path, captions)
        made += 1
        print(f"{ident}: 声を登録 {voice['voice_id']}")
    return {"registered": made}


# ---------------------------------------------------------------- synth

def load_lines(path: str) -> list[dict[str, str]]:
    data = read_json(path)
    if isinstance(data, dict) and "lines" in data:
        data = data["lines"]
    if isinstance(data, dict):
        data = [{"key": k, **(v if isinstance(v, dict) else {"text": v})} for k, v in data.items()]
    out = []
    for item in data:
        if not isinstance(item, dict) or not item.get("key") or not item.get("speaker") or not str(item.get("text") or "").strip():
            raise VoicecastError("台詞は {key, speaker, text} の配列です: " + str(item)[:80])
        out.append({"key": str(item["key"]), "speaker": str(item["speaker"]), "text": str(item["text"])})
    return out


def synth(client: SonicClient, lines_path: str, out: pathlib.Path, *, presets: pathlib.Path | None = None,
          readings_path: str | None = None, attempts: int = 3, only: list[str] | None = None,
          redo_rejected: bool = False, chunk: int = 10, gate: dict[str, float] | None = None) -> dict[str, Any]:
    lines = load_lines(lines_path)
    presets = presets or out / "presets"
    readings = voice_cast.load_readings(read_json(readings_path)) if readings_path else []
    log_path = out / "log.jsonl"
    state: dict[str, dict[str, Any]] = {}
    for record in read_jsonl(log_path):
        state[record["key"]] = record  # 後の行が前を上書きする（再試行の結果）
    todo: dict[str, list[dict[str, str]]] = {}
    for item in lines:
        if only and item["speaker"] not in only:
            continue
        old = state.get(item["key"])
        if old and (old["status"] in ("ok", "unchecked") or (old["status"] == "rejected" and not redo_rejected)):
            continue
        todo.setdefault(item["speaker"], []).append(item)
    counts = {"ok": 0, "unchecked": 0, "rejected": 0, "error": 0}
    for speaker, items in todo.items():
        preset_file = presets / f"{safe_name(speaker)}.json"
        if not preset_file.exists():
            for item in items:
                append_jsonl(log_path, {"key": item["key"], "speaker": speaker, "text": item["text"], "status": "error", "error": "プリセットがありません（先に preset）"})
                counts["error"] += 1
            continue
        voice_id = read_json(preset_file)["voice_id"]
        for start in range(0, len(items), chunk):
            if stopped(out):
                print("STOP")
                return {**counts, "stopped": True}
            part = items[start:start + chunk]
            spoken = {i["key"]: voice_cast.apply_readings(i["text"], readings) for i in part}
            body: dict[str, Any] = {"stage": "synth", "voice_id": voice_id, "attempts": attempts,
                                    "lines": [{"key": i["key"], "text": spoken[i["key"]]} for i in part]}
            if gate:
                body["gate"] = gate
            reply = client.cast(body)
            by_key = {r["key"]: r for r in reply["lines"]}
            for item in part:
                r = by_key[item["key"]]
                record = {"key": item["key"], "speaker": speaker, "text": item["text"], "spoken_text": spoken[item["key"]],
                          "status": r["status"], "attempts": len(r.get("attempts", []))}
                for k in ("cer", "added_ratio", "len_ratio", "asr_text", "reason", "tts_text"):
                    if k in r:
                        record[k] = r[k]
                if r["status"] in ("ok", "unchecked") and r.get("asset_id"):
                    target = out / "wav" / (item["key"].replace("/", "__") + ".wav")
                    client.download_asset(r["asset_id"], target)
                    record["wav"] = str(target.relative_to(out))
                append_jsonl(log_path, record)
                counts[r["status"] if r["status"] in counts else "error"] += 1
            print(f"{speaker}: {start + len(part)}/{len(items)}")
    return counts


# ---------------------------------------------------------------- apply

def apply_review(review_path: str, captions_path: str, out: pathlib.Path) -> dict[str, Any]:
    """見直しの JSON のうち、直す方が「声」か「どちらか」の人の説明文を性別・年齢に合わせて直す。

    古い結果は <out>/_previous/ へ下げ、captions.json の該当に redo を付ける（次の preset が声を作り直す）。
    「画像」を選んだ人は声に手を付けない（立ち絵側の仕事）。
    """
    review = read_json(review_path)
    captions = read_json(captions_path)
    changed: list[str] = []
    image_only: list[str] = []
    for item in review.get("items", []):
        ident = item.get("id")
        if item.get("fix") == "image":
            image_only.append(ident)
            continue
        if item.get("fix") not in ("voice", "either") or ident not in captions:
            continue
        old = captions[ident]
        gender, age = item.get("gender") or old.get("gender"), item.get("age")
        if gender in (None, "", "人外・不明"):
            continue
        new_caption = voice_cast.retarget_caption(old["caption"], gender, int(age) if age is not None else None)
        if new_caption == old["caption"] and not item.get("note"):
            continue
        keep = pathlib.Path(out) / "_previous" / f"{now_stamp()}-{ident}"
        keep.mkdir(parents=True, exist_ok=True)
        for source in (out / ident, out / "presets" / f"{ident}.json"):
            if source.exists():
                shutil.move(str(source), str(keep / source.name))
        old.update(caption=new_caption, gender=gender, age=age, redo=True, review_note=item.get("note") or None)
        changed.append(ident)
        print(f"{ident}: {new_caption[:60]}")
    # index.json の古い採点も外す
    index = read_json(out / "index.json", default={})
    for ident in changed:
        index.pop(ident, None)
    if changed:
        write_json(out / "index.json", index)
        write_json(captions_path, captions)
    return {"changed": changed, "image_only": image_only}
