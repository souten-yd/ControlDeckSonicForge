---
name: voicecast
description: 登場人物の声を Irodori-TTS（SonicForge）で作る。主な道は ControlDeck の Project Lab「声と立ち絵」（LLM が人物と台詞を書いて取り込み、人が画面で聞いて採用、全台詞を作り直して ASR で評価）。ControlDeck の外では tools/voicecast の CLI。「キャラの声を作る」「声のプリセット」「台詞を読み上げて確かめる」と頼まれたときに使う。
---

# voicecast: 登場人物の声づくり

説明書は `docs/voicecast.md`（0 章が主な道、1 章以降が CLI）。標準ライブラリだけで動く CLI は `tools/voicecast/voicecast.py`（pip・モデルの取得はしない）。

## 最初に確かめる（必須）

SonicForge が入っていて動いていること、部品 `tts-irodori`（声の生成）と `speech-check`（ASR の検査）が入っていることを確かめる。ControlDeck の道具（`sonic.capabilities`）か、設定の「機能の準備」で見る。**無い・動いていないときは、この流れを使わず、利用者へ SonicForge（と該当の部品）を入れるよう案内して止まる。** `speech-check` だけ無いときは、読み上げが `unchecked`（確かめていない）になると伝え、利用者が進めると言ったときだけ続ける。

## どの道を使うか

- **ControlDeck を使える → Project Lab「声と立ち絵」（`/project-lab/<プロジェクト>/cast`）**。Project Lab の「…」メニューの「声と立ち絵」から開く。データはプロジェクトの `.controldeck/cast/`。形・API は ControlDeck の `docs/project-lab-cast.md`。
- ControlDeck の外・スクリプト・試験 → 下の CLI。

## 主な道の流れ（LLM がやること・人がやること）

1. 利用者からストーリーの概略を受ける。
2. **あなた（LLM）が人物を規定する**: プロジェクトに `cast.json`（人物の台帳）と台詞の一覧（`lines`）を書く。各人物は `id`（英数字・`_.-`）・`name`・`role`・`personality`・`speech_style`・`gender`（男/女/中性）・`age`・`caption`・`ref_text`。台詞は `{id, speaker, text, kind}`（`kind` は line / monologue / cry）。`source: {"by":"llm","model":"<自分のモデル名>"}` を付ける。
3. **取り込む**: ControlDeck の MCP の道具 `control_deck.project_cast_import`（プロジェクト内の相対パス 1 つ）。状況は `control_deck.project_cast_status`。
4. **声を作る依頼**: `control_deck.project_cast_request`。台詞の状況と作り直しは `control_deck.project_cast_lines`。（`project_cast_lines` は `action: plan` で人数・行数を見積り、その値を `expect_people`・`expect_rows` に入れて `start`。SonicForge が使えないと書く道具は一覧に出ない。無い・動かないときは、利用者に画面の「人物を取り込む」「受け付ける」を頼む。）
5. **人が画面で聞いて採用する**（候補 4 本）。**採用を代わりに決めない。** 確認待ちの件数を利用者へ知らせる。
6. 採用の後、全台詞が自動で作り直され、ASR の関門で評価される。要確認の行は画面に残る。報告では ok／要確認／外した行の件数を言い、通ったと言えるのは関門を通った行だけ。

## caption・ref_text・台詞を書くときの Irodori の決まり

- **日本語だけ**。英語の説明文は渡さない。
- **caption の先頭に歳と性別**: 「43歳の男性。低くかすれた声で…」。性別・年齢は設定が正で、先頭と矛盾させない。Irodori は性別を外すことがある。
- **ref_text は 15〜40 字**の自然な台詞（短い・長いと候補が 4〜10 秒に入らない）。
- 同じ文・同じ声・同じ seed は同じ音。直すなら言葉でなく**句読点**を変える。読みを間違える語は読みの辞書へ。
- **〈〉で囲んだ独白・鳴き声・記号の多い行は止まらず喋りやすい**。`kind` を monologue / cry にして読ませる対象から外す。
- **透かしは入らない。実在の人の声を参照に使わない**。実在の作品の人物・声を写さない。
- 1 本ずつ・GPU 1 枚（画像生成・音楽生成と同時に回さない）。

## CLI（ControlDeck の外）

```bash
export VOICECAST_SONIC_URL=http://127.0.0.1:<port>   # 検証用のインスタンス。常駐の本番へ向けない（既定値は無い）
V=tools/voicecast/voicecast.py
python3 $V describe characters.json --out work/captions.json --portraits portraits/   # 手元の VLM
python3 $V design   work/captions.json --out work --n 3
python3 $V score    work/captions.json --out work
python3 $V preset   work/captions.json --out work
python3 $V synth    lines.json --out work --readings readings.json
python3 $V apply    <見直しの JSON> work/captions.json --out work
```

- 見直し（`review`）は Project Lab へ移った。古いページは残してあるが案内が出る。見直しの JSON は手で書いても `apply` は読める。
- 再開できる。止めるのは出力フォルダに `STOP`。人物を絞るのは `--only ID...`。手元の URL だけが通る。
- 結果の読み方: `score` の `violations`（残る違反は報告する）。`log.jsonl` の `status` は `ok`／`unchecked`（確かめていない・通ったと言わない）／`rejected`（音は採らない）／`error`。関門を緩めたら緩めたと報告する。

## ワークフロー（API で 1 回で回すとき）

`POST /addon/v1/workflow/voice/cast`（executor `sonic.voice.cast`）。`stage` は design / preset / cast / synth。同期で、1 回で 1 人物か最大 20 行。Project Lab もこれを呼ぶ。契約は `schemas/voice-cast-request.json`。

## 守ること

- 本番の SonicForge・ControlDeck の本番データへ書かない（検証用のインスタンスで）。`preset --replace` は声を消すので、対象の名前を確かめてから。
- 秘密（鍵）を表示・保存しない。生成物（音・台本・立ち絵）と実在の作品の人物を公開リポジトリへ入れない。手元のモデルだけで扱う（クラウドの LLM・TTS へ画像・台本・声を送らない）。
- 本物の Irodori・ASR で確かめていないことは、確かめていないと書く。
