---
name: voicecast
description: 登場人物の声を Irodori-TTS（SonicForge）で作る。立ち絵と設定から声の説明文を作り、見本の声を選んで登録し、台詞を ASR の関門つきで読み上げ、見直しページで人が直す。「キャラの声を作る」「声のプリセット」「台詞を読み上げて確かめる」と頼まれたときに使う。
---

# voicecast: 登場人物の声づくり

道具は `tools/voicecast/voicecast.py`（SonicForge のリポジトリ）。説明書は `docs/voicecast.md`。標準ライブラリだけで動く（pip・モデルの取得はしない）。

## 始める前に

1. **SonicForge の URL を確かめる**: `VOICECAST_SONIC_URL` に検証用のインスタンスを入れる。**常駐の本番へ向けない**（既定値は無い）。鍵があれば `VOICECAST_SONIC_TOKEN`。
2. 部品を確かめる: Irodori（`tts-irodori`）は必須。`speech-check` が無いと読み上げは `unchecked`（確かめていない）になる。無ければ利用者に入れてもらうか、unchecked のまま進めると伝える。
3. 出力フォルダ（`--out`）は**リポジトリの外**。声の音・台本・立ち絵をリポジトリへ入れない。
4. 手元の URL（ループバック・私設・.local・Tailscale）だけが通る。クラウドの LLM・TTS へ画像・台本・声を送らない。機密の人物・台本は手元のモデルだけで扱う。

## 手順

```bash
V=tools/voicecast/voicecast.py
python3 $V describe characters.json --out work/captions.json --portraits portraits/   # 手元の VLM（VOICECAST_LLM_URL/KEY/MODEL）
python3 $V design   work/captions.json --out work --n 3
python3 $V score    work/captions.json --out work
python3 $V preset   work/captions.json --out work
python3 $V synth    lines.json --out work --readings readings.json
python3 $V review   work/captions.json --out work --characters characters.json
python3 $V apply    work/review/saves/latest.json work/captions.json --out work
```

- 入力の形: `characters.json` は `[{id, name, gender("男"/"女"/"中性"), age, personality, speech_style, role, portrait, group, note, ref_text?}]`。`lines.json` は `[{key, speaker, text}]`。`speaker` は人物 id。形の例は `docs/voicecast.md`。
- すべて再開できる。止めたいときは出力フォルダに `STOP` を置く。人物だけを絞るのは `--only ID...`。
- **性別・年齢は設定が正**。caption の先頭は「28歳の女性。」の形。

## 結果の読み方（報告に必ず入れる）

- `score` の `reason` と `violations`: 違反が残る候補を選ぶことがある。性別の高さ・長さ・無音・音割れ。残っていれば「違反あり」と言う。
- `synth` の `log.jsonl` の `status`: `ok`（関門を通った）/ `unchecked`（確かめていない・通ったとは言わない）/ `rejected`（通らない・音は採らない）/ `error`。件数を言う。
- `rejected` は読み（辞書 `--readings`）を直すか、`--redo-rejected`。関門を緩めた（`--max-cer` など）なら、緩めたと報告する。
- 本物の Irodori・ASR で確かめていないことは、確かめていないと書く。

## 見直しの回し方

1. `review` でページを配る（既定は 127.0.0.1:8803。別の端末で見るなら `--host` を明示）。
2. 利用者が性別・年齢・直す方（一致／画像／声／どちらか）・メモを選んで「保存して渡す」。
3. `apply` が「声」「どちらか」の人の caption を直し、古い結果を `_previous/` へ下げる。そのあと `design → score → preset` をその人だけ `--only` でやり直す。`preset` は `redo` の声を置き換える。
4. 「画像」の人は声に手を付けない（立ち絵側の仕事として利用者へ返す）。

## ワークフロー（API で 1 回で回すとき）

`POST /addon/v1/workflow/voice/cast`（executor `sonic.voice.cast`）。`stage` は `design` / `preset` / `cast` / `synth`。同期で結果を返し、1 回で 1 人物か最大 20 行。契約は `schemas/voice-cast-request.json`。長い仕事は道具で刻む。

## 守ること

- 本番の SonicForge・ControlDeck の本番データへ書かない。`preset --replace` は声を消すので、対象の名前を確かめてから。
- 秘密（鍵）を表示・保存しない。生成物（音・台本）を公開リポジトリへ入れない。
