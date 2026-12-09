"""describe: 立ち絵と人物の設定から、Irodori VoiceDesign 用の声の説明文（caption）と見本の文（ref_text）を作る。

VLM は ControlDeck の LLM ゲートウェイ（OpenAI 互換 /chat/completions）。URL と鍵と型は環境変数:
  VOICECAST_LLM_URL（例 http://127.0.0.1:8765/v1）/ VOICECAST_LLM_KEY / VOICECAST_LLM_MODEL
手元のモデルだけを使う前提で、URL が手元でなければ断る（画像・台本をクラウドへ送る道を作らない）。
性別・年齢は設定（利用者の入力）が正で、LLM の返した説明文の先頭の一文を設定に合わせて直す。
"""

from __future__ import annotations

import base64
import json
import mimetypes
import pathlib
import re
import urllib.error
import urllib.request
from typing import Any, Callable

from vc_common import VoicecastError, env, read_json, require_local, safe_name, voice_cast, write_json

SYSTEM = """あなたは日本語の声の演出家です。登場人物の設定（と立ち絵）から、音声合成 Irodori VoiceDesign に渡す
「声の説明文（caption）」と、見本として読ませる短い台詞（ref_text）を作ります。出力は JSON オブジェクト 1 つだけ:
{"caption": "...", "ref_text": "..."}

caption の書き方:
- 最初の一文は「43歳の男性。」「14歳の女の子。」のように、歳と性別だけを言う（指定された値をそのまま使う）。
- 続けて 2〜4 文で、声の高さ・太さ・質感（かすれ・息・張り）、話す速さと間、感情が動いたときの変わり方、性格が声に出る所を書く。
- 全体で 80〜220 字。日本語の自然文。英語・記号・固有名詞・効果音の語（「ガッ」など）は入れない。
- 立ち絵が付いていれば、見た目から受ける声の印象（体格・年齢感・雰囲気）を反映する。設定と食い違うときは設定を優先する。

ref_text の書き方:
- その人物らしい自然な台詞 1〜2 文、15〜40 字。読みの割れる固有名詞・数字・英字・難しい漢字は避ける。
- 句読点は「、」「。」だけ。かぎ括弧や記号は付けない。
"""


def _data_uri(path: pathlib.Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "image/png"
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()


def build_messages(character: dict[str, Any], portrait: pathlib.Path | None) -> list[dict[str, Any]]:
    facts = {
        "名前": character.get("name"), "性別": character.get("gender"), "年齢": character.get("age"),
        "性格": character.get("personality"), "話し方": character.get("speech_style"),
        "立場・役割": character.get("role"), "メモ": character.get("note"),
    }
    text = "人物の設定:\n" + "\n".join(f"- {k}: {v}" for k, v in facts.items() if v not in (None, ""))
    if character.get("ref_text"):
        text += f"\n見本の文は次を使う（ref_text に入れる）: {character['ref_text']}"
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    if portrait is not None:
        content.append({"type": "image_url", "image_url": {"url": _data_uri(portrait)}})
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}]


def parse_reply(reply: str) -> dict[str, str]:
    """返事から {"caption", "ref_text"} を取り出す（コードフェンス・前置きは許す）。"""
    match = re.search(r"\{.*\}", reply, re.S)
    if not match:
        raise VoicecastError("LLM の返事に JSON がありません: " + reply[:120])
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise VoicecastError("LLM の返事の JSON が読めません: " + reply[:120]) from exc
    caption, ref_text = str(value.get("caption") or "").strip(), str(value.get("ref_text") or "").strip()
    if not caption or not ref_text:
        raise VoicecastError("LLM の返事に caption と ref_text が揃っていません")
    return {"caption": caption, "ref_text": ref_text}


def normalize(character: dict[str, Any], reply: dict[str, str]) -> dict[str, str]:
    """設定の性別・年齢を正として説明文の先頭を直し、指定された ref_text があればそれを使う。"""
    caption = reply["caption"]
    gender, age = character.get("gender"), character.get("age")
    if gender:
        caption = voice_cast.retarget_caption(caption, str(gender), int(age) if age not in (None, "") else None)
    elif not re.search(r"[぀-ヿ㐀-鿿]", caption):
        raise VoicecastError("説明文が日本語ではありません")
    return {"caption": caption, "ref_text": str(character.get("ref_text") or reply["ref_text"])}


def chat(url: str, key: str, model: str, messages: list[dict[str, Any]], timeout: float = 300.0) -> str:
    body = json.dumps({"model": model, "messages": messages, "temperature": 0.4, "max_tokens": 1200}).encode()
    headers = {"content-type": "application/json"}
    if key:
        headers["authorization"] = "Bearer " + key
    req = urllib.request.Request(url + "/chat/completions", body, headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        raise VoicecastError(f"LLM が {exc.code} を返しました: {exc.read().decode('utf-8', 'replace')[:300]}") from exc
    except urllib.error.URLError as exc:
        raise VoicecastError(f"LLM へつながりません: {exc.reason}") from exc
    try:
        return str(data["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError) as exc:
        raise VoicecastError("LLM の応答の形が想定と違います") from exc


def run(characters_path: str, out_path: str, *, portraits: str | None = None, only: list[str] | None = None,
        redo: bool = False, llm: Callable[[list[dict[str, Any]]], str] | None = None) -> dict[str, Any]:
    """characters.json → captions.json。済みの人物は飛ばす（再開できる）。llm は試験で差し替える。"""
    chars = read_json(characters_path)
    if isinstance(chars, dict):
        chars = [{"id": k, **v} for k, v in chars.items()]
    base = pathlib.Path(characters_path).resolve().parent
    if llm is None:
        url = require_local(env("VOICECAST_LLM_URL"), "LLM ゲートウェイ（VOICECAST_LLM_URL）")
        key, model = env("VOICECAST_LLM_KEY"), env("VOICECAST_LLM_MODEL")
        if not model:
            raise VoicecastError("VOICECAST_LLM_MODEL（手元の VLM の名前）を設定してください")

        def llm(messages: list[dict[str, Any]]) -> str:  # type: ignore[misc]
            return chat(url, key, model, messages)

    captions = read_json(out_path, default={})
    made = skipped = 0
    for character in chars:
        ident = safe_name(str(character.get("id") or ""))
        if (only and ident not in only) or (ident in captions and not redo):
            skipped += 1
            continue
        portrait = None
        raw = character.get("portrait")
        if raw:
            for root in ([pathlib.Path(portraits)] if portraits else []) + [base]:
                candidate = (root / raw).resolve()
                if candidate.is_file():
                    portrait = candidate
                    break
            if portrait is None:
                print(f"{ident}: 立ち絵が見つかりません（{raw}）。設定だけで作ります")
        result = normalize(character, parse_reply(llm(build_messages(character, portrait))))
        captions[ident] = {
            "name": character.get("name") or ident, **result,
            "gender": character.get("gender"), "age": character.get("age"),
            "group": character.get("group"), "portrait": raw, "note": character.get("note"),
            "with_portrait": portrait is not None,
        }
        write_json(out_path, captions)  # 1 人ごとに書く（途中で止まっても続きから）
        made += 1
        print(f"{ident}: {result['caption'][:50]}…")
    return {"made": made, "skipped": skipped}
