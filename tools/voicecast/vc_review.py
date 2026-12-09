"""review: 声と立ち絵の見直しページを作って配る。

人物ごとに立ち絵・見本の声・台詞を再生し、性別・年齢・直す方（一致／画像／声／どちらか）・メモを選んで保存すると、
<review>/saves/ に JSON が書かれる（apply がそれを読む）。ページは 1 つの静的 HTML で、保存の口だけ小さなサーバーが持つ。
既定は 127.0.0.1 だけで待つ（手元の別の端末で見るなら --host を明示）。
"""

from __future__ import annotations

import functools
import html
import http.server
import json
import pathlib
import shutil
import time
from typing import Any

from vc_common import VoicecastError, read_json, read_jsonl, safe_name, voice_cast, write_json

HERE = pathlib.Path(__file__).resolve().parent
MAX_SAVE_BYTES = 1_000_000


def build(captions_path: str, out: pathlib.Path, review_dir: pathlib.Path, *, characters_path: str | None = None,
          portraits: str | None = None, title: str = "声と立ち絵の見直し", max_lines: int = 3) -> dict[str, Any]:
    captions = read_json(captions_path)
    chars: dict[str, dict[str, Any]] = {}
    if characters_path:
        raw = read_json(characters_path)
        chars = {str(c["id"]): c for c in raw} if isinstance(raw, list) else {k: {"id": k, **v} for k, v in raw.items()}
    base = pathlib.Path(characters_path).resolve().parent if characters_path else pathlib.Path(captions_path).resolve().parent
    index = read_json(out / "index.json", default={})
    log = read_jsonl(out / "log.jsonl")
    ok_lines: dict[str, list[dict[str, Any]]] = {}
    for rec in log:
        if rec.get("status") in ("ok", "unchecked") and rec.get("wav"):
            ok_lines.setdefault(rec["speaker"], []).append(rec)
    for sub in ("img", "audio"):
        (review_dir / sub).mkdir(parents=True, exist_ok=True)
    items = []
    for ident, c in captions.items():
        safe_name(ident)
        ch = chars.get(ident, {})
        gender, age = voice_cast.parse_gender_age(c.get("caption", ""))
        img = ""
        raw_portrait = c.get("portrait") or ch.get("portrait")
        if raw_portrait:
            for root in ([pathlib.Path(portraits)] if portraits else []) + [base]:
                source = (root / raw_portrait).resolve()
                if source.is_file():
                    img = f"img/{ident}{source.suffix.lower()}"
                    shutil.copyfile(source, review_dir / img)
                    break
        ref = ""
        chosen = out / ident / "chosen.wav"
        if ident in index and chosen.exists():
            ref = f"audio/{ident}.wav"
            shutil.copyfile(chosen, review_dir / ref)
        lines = []
        for n, rec in enumerate(ok_lines.get(ident, [])[:max_lines]):
            source = out / rec["wav"]
            if source.exists():
                dest = f"audio/{ident}-line{n + 1}.wav"
                shutil.copyfile(source, review_dir / dest)
                lines.append({"t": rec["text"], "a": dest})
        items.append({
            "id": ident, "name": c.get("name") or ident, "group": c.get("group") or ch.get("group") or "",
            "role": ch.get("role") or "", "profileAge": str(c.get("age") if c.get("age") is not None else ch.get("age", "")),
            "look": ch.get("appearance") or ch.get("look") or "", "img": img, "voiced": bool(ref),
            "caption": c.get("caption", ""), "voiceHead": c.get("caption", "").split("。")[0],
            "voiceGender": gender, "voiceAge": age, "ref": ref, "refText": c.get("ref_text", ""), "lines": lines,
        })
    write_json(review_dir / "data.json", {"title": title, "items": items})
    page = (HERE / "review.html").read_text(encoding="utf-8").replace("__TITLE__", html.escape(title))
    (review_dir / "index.html").write_text(page, encoding="utf-8")
    (review_dir / "saves").mkdir(exist_ok=True)
    return {"people": len(items), "voiced": sum(1 for i in items if i["voiced"])}


def make_handler(review_dir: pathlib.Path):
    saves = review_dir / "saves"

    class Handler(http.server.SimpleHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            if self.path.split("?")[0] not in ("/save", "/review/save"):
                return self.send_error(404)
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= MAX_SAVE_BYTES:
                return self.send_error(413)
            try:
                value = json.loads(self.rfile.read(length))
                assert isinstance(value.get("items"), list)
            except Exception:  # noqa: BLE001
                return self.send_error(400)
            body = json.dumps(value, ensure_ascii=False, indent=1)
            name = time.strftime("review-%Y%m%d-%H%M%S.json")
            saves.mkdir(exist_ok=True)
            (saves / name).write_text(body, encoding="utf-8")
            (saves / "latest.json").write_text(body, encoding="utf-8")
            reply = json.dumps({"ok": True, "file": name}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def log_message(self, *args):  # 静かにする
            pass

    return functools.partial(Handler, directory=str(review_dir))


def serve(review_dir: pathlib.Path, host: str = "127.0.0.1", port: int = 8803) -> None:
    server = http.server.ThreadingHTTPServer((host, port), make_handler(review_dir))
    print(f"見直しページ: http://{host}:{port}/ （保存先 {review_dir / 'saves'}。止めるのは Ctrl-C）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
