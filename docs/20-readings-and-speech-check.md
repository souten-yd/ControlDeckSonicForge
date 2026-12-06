# 20. 読みの変換辞書と、読み上げの後の検査

Status: 導入（2026-12-07、0.9.0）。2026-12-07 利用者「Irodori-TTS と、この辞書およびチェック機能を SonicForge に導入すること」。

ChaosHead の台詞づくりで、読み上げに 3 つの失敗が多かった。

1. **見本の文の混入**: Qwen3-TTS の声の複製で、声を作ったときの見本の文（「…ゆっくり休んでください」）が台詞の頭に混ざる（デモ 37 行中 7 行）。
2. **暴走**: 同じ語を繰り返して止まらない。
3. **漢字の読み違い**: 「灰の傭兵団」→「ハイノラック兵団」。

音の班は台本の側で、表記→読みの辞書（`story/rewrite/tts_readings.json`）と、書き起こしをかなにして比べる検査を回していた。この 2 つを SonicForge に入れ、どのプロジェクトからでも使えるようにした。

## 1. 読みの変換辞書（`backend/sonicforge/readings.py`）

- **かける所**: 読み上げの前。どの engine（Qwen3-TTS・Irodori・GPT-SoVITS）にも同じようにかかる。多言語の一括（`speech.localization.batch`）にもかかる。
- **辞書の数**: 複数持てる。
  - `common`（共通）はいつもかかる。
  - プロジェクトの辞書は、要求の `input.reading_dictionaries: ["chaoshead"]` で名指しする。
  - 同じ表記が両方にあれば、後に名指しした辞書が勝つ。
  - `["none"]` を渡すと辞書をかけない。比べるときに使う。
- **置き換え方**:
  - 長い表記から先に当てる。
  - 1 回の走査で置き換えるので、置き換えた読みがもう一度置き換わることはない。「灰の傭兵団」を当てたあとで「傭兵」は当たらない。
- **元の文**: 消さずに残す。job の結果には次が載る。
  - `readings_applied`: 当たった表記・読み・辞書。
  - `spoken_text`: 実際に読ませた文。
  - 生成物の出どころの文は元の文のまま。
- **置き場所**: `data_dir/readings/<id>.json`。人が読んで直せる JSON。
- **API**（`/addon/v1/readings`）:

  | 操作 | 要求 |
  |---|---|
  | 一覧 | `GET /readings` |
  | 作る | `POST /readings {id, name}` |
  | 中身を見る・消す | `GET` / `DELETE /readings/{id}` |
  | 項目を足す | `POST /readings/{id}/entries {term, reading, note}` または `{entries: [...]}`（同じ表記は置き換え） |
  | 項目を消す | `POST /readings/{id}/entries/delete {term}` |
  | 取り込む | `POST /readings/{id}/import {data, replace}`（辞書が無ければ作る） |

- **取り込める形**:
  - ChaosHead の `tts_readings.json`。`{"readings": [{term, reading, note}], "symbols": {...}}` の形で、`symbols` は読みの置き換えではないので取り込まない。
  - `[{term, reading}]`。
  - `{表記: 読み}`。
- **画面**:
  - 設定の「読みの辞書」で、作る・消す・項目の追加と削除・JSON の取り込みができる。
  - 読み上げのエキスパート設定で、プロジェクトの辞書を選べる。
- **MCP**: `sonic.generate` の input に `reading_dictionaries` を書ける。

## 2. 読み上げの後の検査（`backend/sonicforge/speech_check.py`・`worker_packs/speech_check/worker.py`）

- **部品**:
  - `speech-check`。runtime は `speech-check-cpu` で、CPU だけで動き、GPU は使わない。
  - profile `speech-check`・`hq-audio`・`full-studio` に入る。
  - ControlDeck の venv は使わず、SonicForge の中だけで閉じる。
- **流れ**:
  1. 読み上げた音を、日本語 ASR（Haas-ja）で書き起こす。
  2. 台本（辞書をかけた後の文）と書き起こしの両方を、読み（ひらがな）にそろえる。
  3. 文字の編集距離で比べる。
- **結果**: `speech_check` に次を載せる。
  - `verdict`・`similarity`・`length_ratio`。
  - `asr_text`・`expected_kana`・`heard_kana`。
  - `asr_sec`・`attempts`。
  - `dictionary_candidates`: 読み違いの語。台本の読みと、聞こえた音を添える。
- **判定**:

  | verdict | 条件 | 扱い |
  |---|---|---|
  | `contaminated` | 長さの比 > 1.3（見本の文の混入・繰り返しの暴走） | seed を変えて作り直す |
  | `truncated` | 長さの比 < 0.7（読み落とし） | 作り直す |
  | `garbled` | 近さ < 0.6（崩れ） | 作り直す |
  | `misread` | 近さ < 0.9（読み違い） | 作り直さない。読み違いの語を辞書の候補として返す（作り直しても同じ読みになるので、辞書で直す） |
  | `ok` | それ以外 | |
  | `unavailable` | 部品が無い・検査が失敗した | 音はそのまま返す |

- **作り直し**:
  - 回数は `input.speech_check: {"max_retries": n}` で決める（既定 2、最大 5）。
  - 作り直した中から、いちばん良いものを返す。順は「作り直しの理由が無い」→「近さが高い」→「長さの比が 1 に近い」。
  - 作り直しも同じ job の中で、同じ GPU の貸し出しのうちで行う。
- **モード**:
  - `"auto"`（既定）: 検査して作り直す。
  - `"report"`: 検査だけで、作り直さない。
  - `"off"`: 検査しない。
- **かからない場合**: 日本語の文だけを見る。英語の文には検査をかけない。部品が入っていなければ何もしない。
- **画面**:
  - 結果のカードに、判定・近さ・作り直しの回数・書き起こしを出す。
  - 辞書の候補は、読みを直して 1 押しで辞書に足せる。
  - 読み上げのエキスパート設定で、検査のしかたを選べる。

### 2.1 使うものとライセンス（2026-12-07 に確かめた）

| もの | 版 | ライセンス | 採否 |
|---|---|---|---|
| Haas-ja v1.0（Third Intelligence、`third-intelligence/Haas-ja-v1.0@660728d3`） | 元の重み | Apache-2.0 | 採用（変換版を使う） |
| `oboroge0/Haas-ja-v1.0-onnx-quantized@7f5ab0a4` | ONNX 量子化版。encoder は int8 で 410 MB | Apache-2.0。NOTICE に変換の旨がある | 採用。版を `MODEL_REVISIONS` で固定し、整備で取得する |
| sherpa-onnx 2.0.1 | ONNX の推論 | Apache-2.0 | 採用 |
| fugashi 1.5.2（MeCab の Python 束縛） | かなへの変換 | MIT（同梱の MeCab は BSD / LGPL / GPL の選択で、BSD を選ぶ） | 採用 |
| unidic-lite 1.0.8（UniDic 2.1.2） | 辞書 | UniDic は BSD-3-Clause / LGPL / GPL の選択で、BSD を選ぶ | 採用 |
| pykakasi | かなへの変換 | GPL-3.0 | **不採用**。同梱すると配布の条件が及ぶ |
| pyopenjtalk | かなへの変換 | MIT。ただし辞書を実行のときに取得する | 不採用。取得を整備の外に出したくない |

### 2.2 実測（本機・CPU）

- **書き起こしの速さ**: 1 行あたり 0.6〜1.9 秒（4 スレッド、台詞 1 本 3〜10 秒）。
- **メモリ**: 1 回 約 1 GiB。同時に 1 本だけ走らせる。
- **読みの比べ方の例**:
  - 「灰の傭兵団です」と「肺の傭兵団です」は近さ 1.0。読みが同じなら表記が違っても一致とみなす。
  - 「ハイノラック兵団です」は近さ 0.727 で `misread`。候補は「傭兵」（台本の読み ようへい、聞こえた音 らっくへい）。

## 3. 効果の測定（ChaosHead の台詞 50 行）

（下の 3.1 に記す）

## 4. 分かっている限り

- **ASR 自身の誤り**: 書き起こしの誤りは、読み違いと区別できない。例: 数字の読み、連濁、「一」の読み。そのため `misread` は作り直さず、候補を人が見て辞書に足す。
- **辞書の当たり方**: 辞書は表記の完全一致で当てる。活用や送り仮名の揺れは別の項目にする。
- **かなの基準**: 台本の読みは unidic-lite の読みで、固有名詞は誤る。辞書を足せば台本の側も辞書の読みになる。
