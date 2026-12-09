"""voicecast の共通部品: 設定（環境変数）・手元かどうかの確認・JSON の読み書き・SonicForge の HTTP クライアント。

標準ライブラリだけで動く。声・台本・画像を外のクラウドへ送る道は作らない
（URL が手元のもの――ループバック・私設アドレス・.local/.lan/.internal・ドットの無い名前・Tailscale――でなければ断る）。
"""

from __future__ import annotations

import ipaddress
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

# backend の純粋な部品（判定の正本）を使う。重い依存は無い。
_BACKEND = pathlib.Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
from sonicforge import voice_cast  # noqa: E402,F401

LOCAL_SUFFIXES = (".local", ".lan", ".internal", ".home.arpa", ".ts.net")
CGNAT = ipaddress.ip_network("100.64.0.0/10")


class VoicecastError(RuntimeError):
    """利用者へそのまま見せてよい失敗。"""


def is_local_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host == "localhost" or "." not in host or host.endswith(LOCAL_SUFFIXES)
    return ip.is_loopback or ip.is_private or ip.is_link_local or ip in CGNAT


def require_local(url: str, what: str) -> str:
    if not url:
        raise VoicecastError(f"{what} の URL が未設定です（環境変数）")
    if not is_local_url(url):
        raise VoicecastError(
            f"{what} の URL は手元のものだけを受け付けます（声・画像・台本を外のクラウドへ送らないため）: {urllib.parse.urlparse(url).hostname}"
        )
    return url.rstrip("/")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# ---------------------------------------------------------------- ファイル

def read_json(path: str | os.PathLike, default: Any = None) -> Any:
    p = pathlib.Path(path)
    if not p.exists():
        if default is not None:
            return default
        raise VoicecastError(f"ファイルがありません: {p}")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise VoicecastError(f"JSON として読めません: {p}（{exc}）") from exc


def write_json(path: str | os.PathLike, data: Any) -> None:
    """途中で止まっても壊れた JSON を残さないよう、書いてから置き換える。"""
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".tmp-{uuid.uuid4().hex[:6]}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(p)


def append_jsonl(path: pathlib.Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # 書きかけの最終行は読み飛ばす（再開で作り直される）
    return out


def stopped(out: pathlib.Path) -> bool:
    """出力フォルダに STOP というファイルがあれば、次の 1 件の前で止まる。"""
    return (out / "STOP").exists()


def safe_name(value: str) -> str:
    """id をファイル名にする前の確認。パスの区切りや .. を許さない。"""
    import re
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value) or value in (".", ".."):
        raise VoicecastError(f"id は英数字・_ . - の 1〜64 文字にしてください: {value!r}")
    return value


# ---------------------------------------------------------------- SonicForge の HTTP

class SonicClient:
    """SonicForge の API を HTTP で呼ぶ。URL と鍵は環境変数（VOICECAST_SONIC_URL / VOICECAST_SONIC_TOKEN）。

    本番（常駐）の SonicForge へうっかり書き込まないよう、URL に既定値は持たない。
    """

    def __init__(self, base: str | None = None, token: str | None = None, timeout: float = 3600.0):
        self.base = require_local(base or env("VOICECAST_SONIC_URL"), "SonicForge（VOICECAST_SONIC_URL）")
        self.token = token if token is not None else env("VOICECAST_SONIC_TOKEN")
        self.timeout = timeout

    # 試験ではここだけ差し替える。
    def _send(self, method: str, path: str, body: bytes | None, headers: dict[str, str]) -> tuple[int, bytes]:
        req = urllib.request.Request(self.base + path, body, headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except urllib.error.URLError as exc:
            raise VoicecastError(f"SonicForge へつながりません（{self.base}）: {exc.reason}") from exc

    def request(self, method: str, path: str, body: bytes | None = None, content_type: str | None = None) -> bytes:
        headers = {}
        if content_type:
            headers["content-type"] = content_type
        if self.token:
            headers["authorization"] = "Bearer " + self.token
        status, data = self._send(method, path, body, headers)
        if status >= 400:
            raise VoicecastError(f"SonicForge が {status} を返しました（{path}）: {data.decode('utf-8', 'replace')[:400]}")
        return data

    def post_json(self, path: str, value: dict[str, Any]) -> dict[str, Any]:
        data = self.request("POST", path, json.dumps(value, ensure_ascii=False).encode(), "application/json")
        return json.loads(data)

    def get_json(self, path: str) -> dict[str, Any]:
        return json.loads(self.request("GET", path))

    # ---- 呼び出し
    def cast(self, value: dict[str, Any]) -> dict[str, Any]:
        return self.post_json("/addon/v1/workflow/voice/cast", value)

    def download_asset(self, asset_id: str, target: pathlib.Path) -> None:
        data = self.request("GET", f"/addon/v1/assets/{urllib.parse.quote(asset_id, safe='')}/download")
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(target)

    def upload(self, path: pathlib.Path) -> str:
        boundary = "----voicecast" + uuid.uuid4().hex
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="ref.wav"\r\nContent-Type: audio/wav\r\n\r\n'
        ).encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        out = json.loads(self.request("POST", "/addon/v1/uploads", body, f"multipart/form-data; boundary={boundary}"))
        upload_id = out.get("upload_id") or out.get("id")
        if not upload_id:
            raise VoicecastError("アップロードの応答に upload_id がありません")
        return str(upload_id)

    def voices(self) -> list[dict[str, Any]]:
        return self.post_json("/addon/v1/agent/voice/list", {}).get("voices", [])

    def create_clone_voice(self, name: str, upload_id: str, reference_text: str) -> dict[str, Any]:
        # 見本は voicecast 自身が Irodori で作った合成音声。複製してよい権利は作った側（利用者）にある。
        return self.post_json("/addon/v1/agent/voice/create", {
            "name": name, "method": "clone", "languages": ["ja"], "upload_id": upload_id,
            "reference_text": reference_text, "rights_confirmed": True, "engine": "tts.irodori",
        })

    def delete_voice(self, voice_id: str) -> None:
        self.post_json("/addon/v1/agent/voice/delete", {"voice_id": voice_id})


def now_stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")
