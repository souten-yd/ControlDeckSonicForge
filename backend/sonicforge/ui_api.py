"""画面だけが使う口。好みの保存と、素材の削除。

どちらも公開の契約（agent tool・workflow executor・schemas）には足していない。
画面の都合で変わりうるので、契約の凍結の外に置く。
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .db import AppPreference, Asset, LocalizationLine, Provenance
from .host.client import HostApiError

# 画面が覚えておく値。名前と型をここで決め、知らない項目は受け取らない。
# 何でも入る入れ物にすると、古い画面が書いた値を新しい画面が誤って読む。
PREFERENCE_DEFAULTS: dict[str, Any] = {
    "expert": False,
    "purpose": "speak",
    "locale": "",
    "localization_batch": "",
}
DELETE_MAX = 200


class UiPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expert: bool | None = None
    purpose: str | None = Field(default=None, max_length=40, pattern=r"^[a-z][a-z0-9_-]*$")
    locale: str | None = Field(default=None, pattern=r"^(|ja|en)$")
    localization_batch: str | None = Field(default=None, max_length=120)


class AssetDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_ids: list[str] = Field(min_length=1, max_length=DELETE_MAX)


def create_ui_router(base) -> APIRouter:
    router = APIRouter(prefix="/addon/v1", tags=["ui"])

    async def preference_key(request: Request) -> str:
        """誰の好みか。ControlDeck の中なら利用者ごと、単体表示なら 1 つ。

        埋め込みの枠は不透明 origin で動くので、ブラウザ側（localStorage）には
        何も残せない。ここが唯一の置き場になる。Host に確かめられないときは
        単体表示と同じ扱いに落とす——好みが読めないだけで画面を止めない。
        """
        subject = "local"
        if base._host_headers_present(request):
            try:
                identity = await base.host_client.authenticate(request.headers)
                # subject は「利用者:画面」の形。画面ごとに分けず、利用者で 1 つにする。
                subject = (identity.subject or "local").split(":", 1)[0] or "local"
            except HostApiError:
                subject = "local"
        return "ui:" + hashlib.sha256(subject.encode("utf-8")).hexdigest()[:32]

    def read(key: str) -> dict[str, Any]:
        with base.session_factory() as session:
            row = session.get(AppPreference, key)
            stored = dict(row.value or {}) if row is not None else {}
        value = dict(PREFERENCE_DEFAULTS)
        for name, default in PREFERENCE_DEFAULTS.items():
            if isinstance(stored.get(name), type(default)):
                value[name] = stored[name]
        return value

    @router.get("/ui/preferences")
    async def get_preferences(request: Request):
        return read(await preference_key(request))

    @router.put("/ui/preferences")
    async def put_preferences(body: UiPreferences, request: Request):
        key = await preference_key(request)
        value = read(key)
        value.update(body.model_dump(exclude_none=True))
        with base.session_factory() as session:
            row = session.get(AppPreference, key)
            if row is None:
                session.add(AppPreference(key=key, value=value))
            else:
                row.value = value
            session.commit()
        return value

    def delete_assets(asset_ids: list[str]) -> dict[str, Any]:
        """素材を消す。取り消せない。

        ライブラリは増える一方だった——消す口が無く、試しに作ったものも残り
        続けた。ファイル・素材の行・（ほかから使われていなければ）生成の記録を
        消し、セリフ一括の表が指している先も外す。外さないと、表には「生成
        済み」と出るのに再生すると 404 になる。
        """
        root = base.settings.data_dir.resolve()
        deleted: list[str] = []
        missing: list[str] = []
        files: list[Path] = []
        wanted = list(dict.fromkeys(asset_ids))
        with base.session_factory() as session:
            for asset_id in wanted:
                row = session.get(Asset, asset_id)
                if row is None:
                    missing.append(asset_id)
                    continue
                target = (root / row.relative_path).resolve()
                # data_dir の外を指す行があっても、外のファイルには触らない。
                if target.is_relative_to(root) and target.is_file():
                    files.append(target)
                provenance_id = row.provenance_id
                session.delete(row)
                session.flush()
                if provenance_id and session.query(Asset).filter(Asset.provenance_id == provenance_id).count() == 0:
                    provenance = session.get(Provenance, provenance_id)
                    if provenance is not None:
                        session.delete(provenance)
                deleted.append(asset_id)
            if deleted:
                gone = set(deleted)
                for line in session.query(LocalizationLine).all():
                    outputs = dict(line.outputs or {})
                    kept = {locale: value for locale, value in outputs.items() if value not in gone}
                    if kept != outputs:
                        line.outputs = kept
                        line.status = "pending"
            session.commit()
        # 行を消し終えてからファイルを消す。逆だと、途中で落ちたときに
        # 「一覧にあるのに中身が無い」素材が残る。
        for target in files:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
        return {"deleted": deleted, "missing": missing}

    @router.delete("/assets/{asset_id}")
    async def delete_asset(asset_id: str):
        result = delete_assets([asset_id])
        if not result["deleted"]:
            raise HTTPException(status_code=404, detail={"code": "asset_not_found", "message": "asset not found"})
        return result

    @router.post("/assets/delete")
    async def delete_asset_batch(body: AssetDeleteRequest):
        return delete_assets(body.asset_ids)

    return router
