# 21. 人物の声づくり（voicecast）

Status: 導入（2026-12-09）。0.12.0 で主な道を ControlDeck の Project Lab「声と立ち絵」へ移した。あるゲームの制作で回した「Irodori-TTS で登場人物の声を作る流れ」を、どのプロジェクトでも使える形にした。

## 0. 主な道: ControlDeck の Project Lab「声と立ち絵」

声の確認・採用・全台詞の作り直し・ASR の自動評価・プリセットの保管は、ControlDeck の Project Lab「声と立ち絵」（`/project-lab/<プロジェクト>/cast`）で行う。データはプロジェクトの `.controldeck/cast/` に置かれる。形・API・保存の仕様は ControlDeck 側の `docs/project-lab-cast.md` が正本で、ここには写さない。

**入口**: ControlDeck の Project Lab の「…」メニューの「声と立ち絵」。画面は ControlDeck 本体の機能で、SonicForge の画面からは開かない（SonicForge は声を作る担い手として、ワークフロー `sonic.voice.cast` と声の保管を受け持つ）。使うには SonicForge が入っていて動いていること（部品 `tts-irodori`・`speech-check`）が前提。

### 流れ（LLM が人物を決め、人が画面で聞いて選ぶ）

1. **ストーリーの概略**を利用者が渡す。
2. **LLM が人物を決める**: 概略から登場人物を規定し、`cast.json`（人物の台帳）と台詞の一覧（`lines`）をプロジェクトに書く。人物は id・名前・役・性格・話し方・正解の性別と年齢・声の説明文（caption）・見本の台詞（ref_text）を持つ。LLM が書いたものには `source: {"by":"llm","model":"…"}` を付ける。形は `docs/project-lab-cast.md` の cast.json と台詞の一覧。
3. **取り込み**: 画面の「人物を取り込む」、または MCP の道具 `control_deck.project_cast_import`。
4. **声を作る依頼**: 画面で「受け付ける」、または `control_deck.project_cast_request`。作業は 1 本の列で順に回る（GPU は 1 枚）。
5. **人が聞いて採用**: 候補 4 本（数値のおすすめつき）を聞き、「この声で試す」→ 台詞で試作 →「採用」／「別の候補」／「作り直す」。
6. **台詞をまとめて作る**: 採用すると、その人物の全台詞を採用した声で読み直す作業が自動で積まれる。進み具合と要確認の行は画面に出る。
7. **ASR の自動評価**: 全台詞は SonicForge の関門（誤り率・付け足しの比・長さ）を通す。通らない行は句読点だけ変えて最大 3 回読み直し、それでも落ちた行は「要確認」で残す。

### LLM から使う道（ControlDeck の MCP の道具）

| 道具 | 内容 |
|---|---|
| `control_deck.project_cast_import` | `{relative_path}`。プロジェクト内の cast.json を検証して取り込む。誤りがあれば 1 件も取り込まず全部返す。Irodori の注意は warnings |
| `control_deck.project_cast_status` | `{person_id?, status?, stale_lines?, limit?}`。人物ごとの状態・声の版・台詞の合格/要確認・台詞が古いか・作業列・`sonicforge_ready`（読み取り専用） |
| `control_deck.project_cast_request` | `{person_id, fix: voice\|image\|both, gender?, age?, note?, caption?, ref_text?, image_prompt?}`。画面の「受け付ける」と同じ。採用は画面で人だけ |
| `control_deck.project_cast_lines` | `{action: plan\|start, mode: rebuild\|review\|asr, person_ids?, expect_people, expect_rows}`。先に plan で見積り、同じ人数・行数で start。person_ids を省いた rebuild は台詞が古い人だけ |

道具は ControlDeck が持つ（別の担当が整備中。名前と引数は ControlDeck の `docs/project-lab-cast.md` と MCP の道具一覧を正とする）。人の確認（候補を聞いて採用する）は道具では代われない。LLM は採用を決めず、確認待ちの件数を利用者へ知らせる。

### 手元のモデルだけを使う

声の説明文・立ち絵の指示文・VLM は手元のモデルだけで書く（ControlDeck 側でクラウドへ出ない作りになっている）。画像・台本・声をクラウドへ送らない。

### 使いどころの分け方

| 使いたい場面 | 道 |
|---|---|
| ControlDeck を使えて、画面で聞いて直したい | Project Lab「声と立ち絵」（主な道） |
| LLM に人物と台詞を書かせて流し込みたい | cast.json を書かせて取り込み、MCP の道具で回す |
| ControlDeck の外・スクリプトで一括・試験 | この文書 1 章以降の CLI（`tools/voicecast`） |

## 0.1 Irodori の注意（画面・CLI・LLM が書く文に共通）

1. **日本語専用**。声の説明文・読む文・台詞は日本語の自然文。英語の説明文は渡さない。
2. **caption の先頭に歳と性別**（「43歳の男性。…」）。Irodori は説明文の性別を外すことがあるので、先頭にはっきり書く。性別・年齢は設定が正。
3. **ref_text は 15〜40 字**の台詞。短すぎ・長すぎると候補の長さが 4〜10 秒に入らない。
4. **同じ文・同じ声・同じ seed は毎回同じ音**。候補の作り直しは seed を変える。台詞の再試行は言葉を変えず**句読点だけ**変える。clone は要求の seed でなく声の seed を使う。
5. **〈〉で囲んだ独白・鳴き声・記号の多い行は止まらずに喋りやすい**。読ませる台詞から外す（`kind` を `monologue`・`cry` にする）。数字・固有名詞は読みの辞書（readings）で直す。
6. **透かし（SilentCipher）は入らない**。上流はなりすましなどの悪用を禁止している。**実在の人の声を参照に使わない**。
7. 1 本ずつ・GPU 1 枚。Irodori と画像生成・音楽生成は同時に回さない。

## 0.2 CLI の部品（ControlDeck の外で使う道）

立ち絵と設定 → 声の説明文 → 見本の声の候補 → 採点して 1 本 → SonicForge の声として登録 → 台詞の読み上げ（ASR の関門つき）→ 人の見直し → 直し、までを段ごとに回す。段は独立していて、途中から再開できる。

| 部品 | 場所 |
|---|---|
| 道具（CLI） | `tools/voicecast/voicecast.py`（標準ライブラリだけ） |
| 判定の部品（測り方・関門・説明文の直し方） | `backend/sonicforge/voice_cast.py`（道具と API が同じものを使う） |
| ワークフロー | `POST /addon/v1/workflow/voice/cast`（executor `sonic.voice.cast`）。Project Lab もこれを呼ぶ。契約は `schemas/voice-cast-request.json`・`voice-cast-result.json` |
| Claude Code のスキル | `skills/voicecast/SKILL.md` |

## 1. 必要な環境（CLI）

- SonicForge が動いていて、部品 `tts-irodori`（声の生成）が入っていること。**日本語専用**（Irodori の制約）。
- 検査（ASR の誤り率・付け足しの比）には部品 `speech-check` が要る。無くても動くが、読み上げは **unchecked**（確かめていない）と記録し、選別では未検査の候補を最後に回す。
- 道具は Python 3.11 以上の標準ライブラリだけ。pip は要らない。numpy も要らない（F0 は素朴な自己相関で測る）。
- `describe` だけ、手元の VLM を載せた OpenAI 互換のゲートウェイ（ControlDeck の LLM ゲートウェイ）が要る。

環境変数:

| 名前 | 内容 |
|---|---|
| `VOICECAST_SONIC_URL` | SonicForge の URL。**必須**（既定値は無い。常駐の本番へうっかり書き込まないため） |
| `VOICECAST_SONIC_TOKEN` | あれば `Authorization: Bearer` で送る。ControlDeck 経由のときの短命の鍵 |
| `VOICECAST_LLM_URL` | `describe` の LLM ゲートウェイ（例 `http://127.0.0.1:8765/v1`） |
| `VOICECAST_LLM_KEY` / `VOICECAST_LLM_MODEL` | その鍵と、手元の VLM の名前 |

**手元の URL だけを受け付ける。** ループバック・私設アドレス・`.local` / `.lan` / `.internal` / `.ts.net`・ドットの無い名前・Tailscale（100.64.0.0/10）以外は、SonicForge も LLM も断る。画像・台本・声をクラウドへ送る道は作っていない。

生成物は `--out`（リポジトリの外のフォルダ）へ。出力フォルダに `STOP` というファイルを置くと、次の 1 件の前で止まる。

## 2. 流れ

```bash
export VOICECAST_SONIC_URL=http://127.0.0.1:<port>   # 検証用の SonicForge。本番へ向けない
V=tools/voicecast/voicecast.py

python3 $V describe characters.json --out work/captions.json --portraits portraits/   # 1
python3 $V design   work/captions.json --out work --n 3                                  # 2
python3 $V score    work/captions.json --out work                                        # 3
python3 $V preset   work/captions.json --out work                                        # 4
python3 $V synth    lines.json --out work --readings readings.json                       # 5
python3 $V review   work/captions.json --out work --characters characters.json           # 6
python3 $V apply    work/review/saves/latest.json work/captions.json --out work         # 7 → 2 へ戻る
```

どの段も `--only ID [ID...]` で人物を絞れる。済みのものは飛ばす（再開）。

### 1. describe — 説明文を作る

入力 `characters.json`（架空の例）:

```json
[
  {"id": "mina", "name": "ミナ", "gender": "女", "age": 28,
   "personality": "明るく世話焼き", "speech_style": "早口で語尾が弾む",
   "role": "船の通信士", "portrait": "mina.png", "group": "乗組員",
   "note": "任意のメモ", "ref_text": "任意。指定すると見本の文はこれを使う"}
]
```

出力 `captions.json`:

```json
{"mina": {"name": "ミナ", "caption": "28歳の女性。明るく通る中音域で…。", "ref_text": "こんにちは。今日もよろしくお願いします。",
          "gender": "女", "age": 28, "group": "乗組員", "portrait": "mina.png", "with_portrait": true}}
```

- 説明文の最初の一文は「28歳の女性。」の形で、**性別・年齢は設定が正**（LLM の返事の先頭を設定に合わせて直す）。以後の性別の食い違いの検査はここを読む。
- 立ち絵は data URI で VLM へ渡す。見つからなければ設定だけで作り、`with_portrait: false` と記録する。
- 人物ごとに書き出す。途中で止まっても続きから（`--redo` で作り直し）。

### 2. design — 見本の声の候補

`captions.json` の caption だけから、見本の文（ref_text）を読ませた候補を seed 違いで N 本（1〜6、seed は 1101・2202・…の固定）。出力:

```
work/<id>/cand-1.wav …   work/<id>/gen.json  {"1": {"seed", "asset_id", "status", "checked", "asr": {cer, len_ratio, added_ratio, text}}}
```

SonicForge 側では `speech_check: report` で ASR の検査を同時に取る（作り直しは道具が決める）。足りない候補だけを作る。

### 3. score — 1 本を選ぶ（ネットワークを使わない）

候補ごとに測る: 長さ・先頭と末尾の無音・途中の長い無音・音割れ・RMS・F0（声の高さ）。違反の条件:

| 違反 | 条件 |
|---|---|
| 性別の高さ | 説明文が男性で F0 ≥ 230 Hz、女性で F0 < 160 Hz（子ども・中性は見ない） |
| 長さ | 4〜10 秒の外 |
| 音割れ | \|x\| ≥ 0.999 の割合 ≥ 0.1% |
| 先頭無音 | ≥ 0.8 秒 |
| 途中無音 | ≥ 1.5 秒 |

選び方: 違反の少ない順 → ASR のかな誤り率の低い順（未検査は最後）→ 6.5 秒に近い順。結果は `work/index.json`、選んだ音は `work/<id>/chosen.wav`。`reason` に理由を書く。違反が残っても最良を選ぶので、`violations` を必ず見ること。

### 4. preset — 声として登録する

`chosen.wav` を SonicForge に上げ、**clone の声（engine `tts.irodori`・名前 `<prefix>-<id>`）**として登録し、人物のプリセット `work/presets/<id>.json` を書く:

```json
{"id": "mina", "name": "ミナ", "caption": "…", "ref_text": "…", "reference_audio": "mina/chosen.wav",
 "voice_id": "voice:…", "voice_name": "voicecast-mina", "engine": "tts.irodori", "gender": "女", "age": 28, "seed": 1101}
```

同名の声が既にあってプリセットが無いときは止まる（別の声を消さないため）。作り直すなら `--replace`。`apply` が付けた `redo` は自動で置き換える。見本の音は voicecast 自身が作った合成音声なので、`rights_confirmed` は道具が付ける。

### 5. synth — 台詞を読み上げる

入力 `lines.json`: `[{"key": "scene1/001", "speaker": "mina", "text": "…"}]`。`speaker` は人物 id。読み替えの辞書 `--readings`: `{"表記": "読み"}` または `[{"term", "reading"}]`（長い表記から先に、1 回の走査で置き換える。元の文は `text`、読ませた文は `spoken_text` に残る）。

1 行ごとに最大 `--attempts` 回（既定 3）読み上げ、ASR の関門を通す:

- **混入・暴走**: 付け足しの比 > 1.12（元の文に無い声が足された。読みの置き換えは数えない）
- **別の文**: かなの誤り率 > 0.4
- **止まらない**: 1 かなあたり 0.7 秒超（6 かな以下の台詞は声のある長さが 4 秒以内なら見ない）
- 通らなければ、**言葉は変えず句読点だけ**変えて再試行（同じ文・同じ声では毎回同じ音が返るため）。いちばん良い結果を残す。
- 全部通らない行は `rejected`。**音は採らない**（`wav` を作らない）。`--redo-rejected` で作り直す。`--max-cer` / `--max-added` で関門を動かせる。

`work/log.jsonl`（1 行 1 件）の `status`:

| status | 意味 |
|---|---|
| `ok` | 関門を通った。`work/wav/<key>.wav`（key の `/` は `__`） |
| `unchecked` | speech-check が無く確かめていない。音はある。**通ったとは言わない** |
| `rejected` | 関門に通らない。`reason` に理由 |
| `error` | 生成できなかった・プリセットが無い。再実行で作り直す |

### 6. review — 見直しページ（Project Lab へ移った）

**この段は Project Lab「声と立ち絵」へ移った。ControlDeck を使えるなら画面で聞いて直す（0 章）。** 以下は ControlDeck の外で使う人のために残している古い道で、実行すると案内を出す。次の版以降に撤去を判断する。


`review` が `work/review/`（`index.html`・`data.json`・立ち絵・見本・台詞の音）を作り、`http://127.0.0.1:8803/` で配る（`--host` / `--port`。`--no-serve` で作るだけ）。人物ごとに立ち絵・見本・台詞を再生し、性別・年齢・**直す方**（一致／画像／声／どちらか）・メモを選んで「保存して渡す」を押すと `work/review/saves/latest.json`（と日付つき）に書く。ブラウザの localStorage にも下書きが残る。保存の形:

```json
{"version": 1, "savedAt": "…", "items": [
  {"id": "mina", "name": "ミナ", "group": "乗組員", "gender": "男", "age": 35, "fix": "voice", "note": "もっと低く",
   "voiceGender": "女", "voiceAge": 28, "profileAge": "28"}]}
```

### 7. apply — 声を直す

`fix` が `voice` / `either` の人の caption の最初の一文を、見直しの性別・年齢に合わせて書き換える（声質・話し方は保つ）。古い `work/<id>/` とプリセットは `work/_previous/<時刻>-<id>/` へ下げ、`captions.json` に `redo: true` と `review_note` を付ける。そのあと **2 → 3 → 4 をその人だけやり直す**（`--only`）。`fix: image` の人は声に手を付けない（立ち絵側の仕事）。

## 3. ワークフロー `sonic.voice.cast`

道具の段と同じ判定を、1 回の HTTP で回す入口。**同期**で結果そのものを返す（仕事の参照ではない）。1 回で 1 人物（design / preset / cast）か最大 20 行（synth）。長い仕事を刻んで再開するのは道具の役目。

```jsonc
// 候補を作って採点し、登録まで
{"stage": "cast", "character": {"id": "mina", "caption": "28歳の女性。…", "ref_text": "こんにちは。"},
 "candidates": 3, "voice_name": "voicecast-mina"}
// → {"stage":"cast","candidates":[{index,seed,asset_id,sec,f0_median_hz,violations,cer,checked,status}…],
//    "chosen":"cand-2.wav","chosen_asset_id":"asset:…","reason":"…","violations":[],"preset":{…},"voice_id":"voice:…","partial":false}

// 台詞を読み上げて関門を通す
{"stage": "synth", "voice_id": "voice:…", "attempts": 3, "gate": {"max_cer": 0.4, "max_added": 1.12},
 "lines": [{"key": "a/1", "text": "…"}], "reading_dictionaries": ["common"]}
// → {"stage":"synth","lines":[{key,status,asset_id,cer,added_ratio,asr_text,attempts:[…]}],"ok_count":1,"rejected_count":0,"partial":false}
```

| stage | 動き |
|---|---|
| `design` | 候補を作って採点し 1 本選ぶ（登録しない） |
| `preset` | `asset_id` の見本を声として登録する |
| `cast` | design ＋ preset |
| `synth` | 登録済みの声で台詞を読み上げ、関門を通す |

断る入口: 知らない stage・不正な id・日本語でない caption（`unsupported_language`）・候補数 1〜6 の外・見つからない声（`voice_not_found`）・行数 1〜50 の外。1 本も候補を作れなければ `cast` は 502 `voice_design_failed`。

## 4. 判定の根拠（制作での実測）

- 付け足しの比は「元のかな＋元に無い所へ足されたかな」÷「元のかな」。長さの比だと、読みの違い（灯を「ひ」でなく「あかり」）でも伸びて正しい声を暴走と誤判定した（Irodori 全台詞で 10 件）。
- 短い台詞（「読め。」2 かなで 1.8 秒）は前後の無音だけで 1 かな 0.7 秒を超える。声のある長さで見る。
- 同じ文・同じ声は毎回同じ音が返るので、再試行は句読点で変える。clone は要求の seed を使わず声の seed を使う。
- F0 の性別検査は「説明文の性別を Irodori が外した案を落とす」ためのもので、声の高さを測り切る道具ではない（素朴な自己相関）。

## 5. つまずき

- `VOICECAST_SONIC_URL が未設定`: 意図どおり。検証用のインスタンスの URL を渡す。
- `手元のものだけを受け付けます`: URL がクラウドを指している。ゲートウェイは ControlDeck の手元の LLM ゲートウェイを使う。
- 候補が全部 `unchecked`: speech-check が入っていない（設定の「機能の準備」から）。入れるまで選別は ASR を使わない。
- 候補の長さが 4〜10 秒に入らない: ref_text が短すぎ・長すぎる。15〜40 字の台詞にする。
- 同名の声があると言われる: `preset --replace`。プリセットを手で消したときに起きる。
- 台詞が `rejected` ばかり: 辞書で読みを直す（`--readings`）か、`--max-cer` を少し緩める。〈〉で囲んだ独白・鳴き声は止まらず喋りやすいので、読ませる前に外す。
- GPU が他の仕事と取り合う: `STOP` を置いて止め、空いてから同じコマンドで再開する。

## 6. まだ実機で確かめていない点

試験は fake の worker と、speech-check の差し替えで行った（`tests/test_voice_cast.py`）。次は未確認（`docs/implementation-status.md`）:

- 本物の Irodori・ASR・GPU での、候補の生成と採点の結果（F0 の閾値・長さの範囲が他の人物でも合うか）。
- ControlDeck 経由（鍵つき・workflow executor として Host から呼ぶ）での動作。同期で長く返すため、Host の時間切れに当たらないか。
- 実際の VLM（`describe`）の返事の質。
- 古い見直しページの実ブラウザでの表示（JS の構文確認と配信・保存の試験だけ。Project Lab へ移ったので優先しない）。
