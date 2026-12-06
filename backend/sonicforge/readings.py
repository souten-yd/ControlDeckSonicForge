"""読みの変換辞書（表記 → 読み）。読み上げの前に、どの engine でも同じようにかける。

2026-12-07 利用者「読みの辞書とチェック機能を SonicForge に導入すること」。ChaosHead の台詞で
固有名詞の読み違い（「灰の傭兵団」→「ハイノラック兵団」）が多く、音の班が台本側で
表記→読みの辞書（story/rewrite/tts_readings.json）を育てていた。その仕組みを SonicForge へ
入れ、どのプロジェクトからも使えるようにする。

- 辞書は複数持てる。`common`（共通）はいつもかかる。プロジェクトの辞書は要求の
  `input.reading_dictionaries` で名指しする。同じ表記が両方にあれば、後に名指しした辞書が勝つ。
- 長い表記から先に当てる。1 回の走査で置き換えるので、置き換えた読みを別の語がもう一度
  置き換えることはない（「灰の傭兵団」を当てたあとで「傭兵」が当たらない）。
- 置き場所は data_dir/readings/<id>.json。人が読んで直せる JSON のまま持つ。
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

COMMON = "common"
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_TERM_CHARS = 120
MAX_READING_CHARS = 240
MAX_ENTRIES = 20000
MAX_DICTIONARIES_PER_REQUEST = 8

_lock = threading.Lock()


class ReadingsError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _root(data_dir: Path) -> Path:
    path = data_dir / "readings"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _path(data_dir: Path, dictionary_id: str) -> Path:
    if not ID_PATTERN.fullmatch(dictionary_id or ""):
        raise ReadingsError("invalid_dictionary_id", "辞書の id は英小文字・数字・-_ で 64 字まで")
    return _root(data_dir) / f"{dictionary_id}.json"


def _clean_entry(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    term = str(raw.get("term") or "").strip()
    reading = str(raw.get("reading") or "").strip()
    if not term or not reading:
        return None
    if len(term) > MAX_TERM_CHARS or len(reading) > MAX_READING_CHARS:
        raise ReadingsError("entry_too_long", f"長すぎる項目: {term[:20]}")
    entry = {"term": term, "reading": reading}
    note = str(raw.get("note") or "").strip()
    if note:
        entry["note"] = note[:200]
    return entry


def _read(data_dir: Path, dictionary_id: str) -> dict[str, Any] | None:
    path = _path(data_dir, dictionary_id)
    if not path.is_file():
        if dictionary_id == COMMON:
            return {"id": COMMON, "name": "共通", "entries": []}
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    entries = [e for e in (_clean_entry(item) for item in value.get("entries") or []) if e]
    return {"id": dictionary_id, "name": str(value.get("name") or dictionary_id), "entries": entries}


def _write(data_dir: Path, value: dict[str, Any]) -> None:
    path = _path(data_dir, value["id"])
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(path)


def list_dictionaries(data_dir: Path) -> list[dict[str, Any]]:
    ids = {path.stem for path in _root(data_dir).glob("*.json") if ID_PATTERN.fullmatch(path.stem)}
    ids.add(COMMON)
    result = []
    for dictionary_id in sorted(ids, key=lambda item: (item != COMMON, item)):
        value = _read(data_dir, dictionary_id)
        if value is not None:
            result.append({"id": value["id"], "name": value["name"], "count": len(value["entries"])})
    return result


def get(data_dir: Path, dictionary_id: str) -> dict[str, Any]:
    value = _read(data_dir, dictionary_id)
    if value is None:
        raise ReadingsError("dictionary_not_found", f"辞書 {dictionary_id} がありません")
    return value


def create(data_dir: Path, dictionary_id: str, name: str | None = None) -> dict[str, Any]:
    with _lock:
        if _path(data_dir, dictionary_id).is_file():
            raise ReadingsError("dictionary_exists", f"辞書 {dictionary_id} はもうあります")
        value = {"id": dictionary_id, "name": (name or dictionary_id).strip()[:80] or dictionary_id, "entries": []}
        _write(data_dir, value)
        return value


def delete(data_dir: Path, dictionary_id: str) -> None:
    if dictionary_id == COMMON:
        raise ReadingsError("cannot_delete_common", "共通の辞書は消せません（項目は消せます）")
    with _lock:
        path = _path(data_dir, dictionary_id)
        if not path.is_file():
            raise ReadingsError("dictionary_not_found", f"辞書 {dictionary_id} がありません")
        path.unlink()


def upsert_entries(data_dir: Path, dictionary_id: str, entries: list[Any]) -> dict[str, Any]:
    """項目を足す。同じ表記があれば読みを置き換える。"""
    cleaned = [e for e in (_clean_entry(item) for item in entries) if e]
    if not cleaned:
        raise ReadingsError("no_entries", "term と reading のある項目がありません")
    with _lock:
        value = get(data_dir, dictionary_id)
        by_term = {entry["term"]: entry for entry in value["entries"]}
        for entry in cleaned:
            by_term[entry["term"]] = entry
        if len(by_term) > MAX_ENTRIES:
            raise ReadingsError("too_many_entries", f"1 つの辞書は {MAX_ENTRIES} 項目まで")
        value["entries"] = sorted(by_term.values(), key=lambda item: item["term"])
        _write(data_dir, value)
        return value


def remove_entry(data_dir: Path, dictionary_id: str, term: str) -> dict[str, Any]:
    with _lock:
        value = get(data_dir, dictionary_id)
        kept = [entry for entry in value["entries"] if entry["term"] != term]
        if len(kept) == len(value["entries"]):
            raise ReadingsError("entry_not_found", f"「{term}」はありません")
        value["entries"] = kept
        _write(data_dir, value)
        return value


def parse_import(data: Any) -> list[dict[str, str]]:
    """取り込める形を読む。

    - ChaosHead の tts_readings.json: {"readings": [{"term", "reading", "note"?}], "symbols": {...}}
      （symbols は読みの置き換えではないので取り込まない）
    - 項目の配列: [{"term", "reading"}]
    - 表記 → 読みの辞書: {"灰梟": "はいふくろう"}
    """
    if isinstance(data, str):
        data = json.loads(data)
    if isinstance(data, dict) and isinstance(data.get("readings"), list):
        items = data["readings"]
    elif isinstance(data, dict) and isinstance(data.get("entries"), list):
        items = data["entries"]
    elif isinstance(data, list):
        items = data
    elif isinstance(data, dict) and all(isinstance(v, str) for v in data.values()):
        items = [{"term": key, "reading": value} for key, value in data.items()]
    else:
        raise ReadingsError("unsupported_import", "readings の配列か、表記→読みの辞書を渡してください")
    entries = [e for e in (_clean_entry(item) for item in items) if e]
    if not entries:
        raise ReadingsError("no_entries", "term と reading のある項目がありません")
    return entries


def import_entries(data_dir: Path, dictionary_id: str, data: Any, *, replace: bool = False) -> dict[str, Any]:
    entries = parse_import(data)
    if replace:
        with _lock:
            value = get(data_dir, dictionary_id)
            value["entries"] = []
            _write(data_dir, value)
    value = upsert_entries(data_dir, dictionary_id, entries)
    return {"id": value["id"], "imported": len(entries), "count": len(value["entries"])}


def resolve_ids(requested: Any) -> list[str]:
    """要求の `input.reading_dictionaries` から、かける辞書の順を決める（共通がいつも先頭）。

    `["none"]` は辞書をかけない（比べるときのため）。
    """
    if requested in (None, ""):
        requested = []
    if not isinstance(requested, list) or any(not isinstance(item, str) for item in requested):
        raise ReadingsError("invalid_reading_dictionaries", "reading_dictionaries は辞書 id の配列")
    if requested == ["none"]:
        return []
    if len(requested) > MAX_DICTIONARIES_PER_REQUEST:
        raise ReadingsError("too_many_dictionaries", f"辞書は {MAX_DICTIONARIES_PER_REQUEST} 個まで")
    ids = [COMMON]
    for item in requested:
        if not ID_PATTERN.fullmatch(item):
            raise ReadingsError("invalid_dictionary_id", f"辞書の id が正しくありません: {item[:40]}")
        if item not in ids:
            ids.append(item)
    return ids


def apply(data_dir: Path, text: str, dictionary_ids: list[str]) -> tuple[str, list[dict[str, str]]]:
    """辞書をかけた文と、当たった項目（表記・読み・辞書）を返す。無い辞書は飛ばす。"""
    mapping: dict[str, tuple[str, str]] = {}
    for dictionary_id in dictionary_ids:
        value = _read(data_dir, dictionary_id)
        if value is None:
            continue
        for entry in value["entries"]:
            mapping[entry["term"]] = (entry["reading"], dictionary_id)
    return apply_mapping(text, mapping)


def apply_mapping(text: str, mapping: dict[str, tuple[str, str]]) -> tuple[str, list[dict[str, str]]]:
    if not mapping or not text:
        return text, []
    terms = sorted(mapping, key=lambda term: (-len(term), term))
    pattern = re.compile("|".join(re.escape(term) for term in terms))
    hits: dict[str, dict[str, str]] = {}

    def replace(match: re.Match) -> str:
        term = match.group(0)
        reading, dictionary_id = mapping[term]
        hits.setdefault(term, {"term": term, "reading": reading, "dictionary": dictionary_id})
        return reading

    return pattern.sub(replace, text), list(hits.values())
