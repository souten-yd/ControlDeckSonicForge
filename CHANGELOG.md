# 変更履歴

## 0.15.1 — 2027-01-01

- **ほかの Add-on から頼まれた長い読み上げが、途中から 429 で断られて失敗する不具合を直した。** 委譲された束では 1 件ごとに Host の Job ができるが、途中の件の「終わった」が進捗の間隔の門（0.5 秒）で捨てられ、Host では実行中のまま残っていた。1 人が同時に持てる 8 件を使い切ると、次の Job を作れなくなる。自分が作った Job の終わりは必ず送る。
- GPU 待ちの打ち切りの試験が 5 分待っていたのを直した（製品の動きは変わらない）。

## 0.15.0 — 2026-12-15

- GPT-SoVITSとQwen3-TTSの新規導入・実行を廃止。日本語の読み上げと声作成はIrodori-TTS。
- 英語の読み上げは独立CPUセットアップのSupertonic 3（内蔵音声・クローンなし）を明示的に導入して利用できます。日英の文字起こしは維持します。
- 保存済みの声・参照音・生成済み音声・既存モデルは自動削除しません。

## 0.14.0 — 2026-12-14

- **保存した声をまとめて削除。** 「新しい声」の横の「選択」から声にチェックを付け、件数を確認して一括削除できます。すでに作ったオーディオは残ります。一部の声だけ削除できなかった場合は、その声を選択したまま再試行できます。

## 0.13.2 — 2026-12-12

- **音楽（ACE Music）が本番で起動に失敗する不具合を直した。** SonicForge の service の unit が音声のために入れる PyTorch の割り当ての設定（`PYTORCH_*_ALLOC_CONF=expandable_segments:True`）が ACE Music の service に引き継がれ、vLLM（ROCm）の言語モデルが温めで壊れた出力を返していた（「The language model did not close the plan」）。ACE Music の service へは、この設定を渡さない。同じ環境・重みで、設定を外すと通ることを確かめた。

## 0.13.1 — 2026-12-12

- **音楽（ACE Music）の依頼が「Waiting for GPU」のまま進まない不具合を直した。**
  - 原因: GPU の申し出に下限（minimum_bytes）を付けていなかった。ControlDeck の broker は、下限の無い exclusive-preferred の申し出を、device に誰か居るだけで通さない。LLM が退いたあとも常駐の小さな部品（埋め込み・reranker・約 1 GiB）が残るので、空きが 30 GiB あっても待ち続けていた。
  - 直し: 下限＝山（28 GiB）を申告する。28 GiB が空けば、常駐の小さな部品と同居して動く（小さい枠へは落ちない）。
- **GPU の待ちに、こちらの上限を持たせた。** Host が max_wait_sec で期限切れを返さなくても、上限（max_wait_sec＋60 秒）を越えたら失敗にする。後片付けで申し出を取り消すので、借りていた LLM も戻る。これまでは、仕事が「実行中」のまま残って、後ろの音楽の依頼を塞いでいた。

## 0.13.0 — 2026-12-12

- **音楽の生成を ACE Music v1 Flash だけにした。ACE-Step を機能ごと削除した。**（利用者の決定。）歌入り・楽器だけの曲を最長 10 分まで、日本語の歌詞にも対応して作る。画面・MCP（`sonic.generate`）・ControlDeck からの音楽の依頼は、すべて ACE Music へ行く。engine を選ぶ欄は無い。設計と数字は `docs/21-ace-music.md`。
- **利用者への影響。**
  - 音楽の `routing.engine`（`music.ace-step-1.5` など）・`routing.model`（`acestep-*`）の指定は、ACE Music へ読み替える（エラーにしない）。保存済みの依頼の再実行も同じ。
  - **ACE-Step の実行環境（`music-rocm`）と重みは不要になった。** 新しい音楽の実行環境が入ると自動で消える（`runtime-state/music-rocm` 約 14GB・`models/ace-step`・`cache/ace-step`）。手で消すなら `sonic-forge purge-ace-step [--dry-run]`。
  - **更新したあと、設定の「音楽」から ACE Music を入れ直す必要がある**（実行環境の venv は約 20GB・重み約 10GB・Community License への同意が要る）。入れるまで、音楽は「準備が要る」と表示される（ジョブが落ちることはない）。
  - 環境変数 `SONICFORGE_ACESTEP_*`・`MAX_CUDA_VRAM`（ACE-Step 用）は使わなくなった。
- **出所の表示（ライセンス第 3 節）。** 音楽の画面と設定画面に、"ACE Music"（https://acemusic.ai）のリンクとモデルの配布元（https://huggingface.co/ACE-Music/ACE-Music-V1-Flash）を出す。`--help` / `--version`・README・`docs/21`・MCP のスキーマ・`/models` の `attribution`・生成の結果にも入れた。生成した WAV には AI 生成の印（INFO/ICMT）を付ける。生成した音声で他のモデルを学習してはいけない。
- 実行環境 `music-acemusic-rocm`（component `music`）: uv・Python 3.14・vLLM の ROCm 版・上流のコードを commit で固定・Rust の実行ファイルを SHA-256 で固定・重み約 10GB。`SONICFORGE_ACEMUSIC_SEED_DIR` で、取得済みのキャッシュ・重みを使い回せる。
- 担い手 `worker_packs/acemusic`: service を要るときだけ起こし（起動 約 135 秒・山 27.8 GiB）、使わない時間が続く・降ろす頼み・SIGTERM のどれでも止めて GPU を返す。broker へは起動の山 28 GiB を占有で申告し、常駐の申告と「退いてくれ」にも載せる。

## 0.12.0 — 2026-12-09

- 声づくりの主な道を ControlDeck の Project Lab「声と立ち絵」へ移した（画面は ControlDeck 本体のもの。SonicForge の画面には入口を足していない）。
- 声づくりの説明書（`docs/voicecast.md`）とスキル（`skills/voicecast/SKILL.md`）を、Project Lab を主な道にして書き直した。LLM が人物と台詞を書く流れ（ControlDeck の MCP の道具で取り込み・依頼・状況）を足し、Irodori の注意を最新にした。
- 古い見直しページ（`voicecast review`）は Project Lab へ移ったと案内を出す。ControlDeck の外で使う人のために残してあり、次の版以降に撤去を判断する。

## 0.11.2 — 2026-12-09

- 声づくりのワークフロー（`sonic.voice.cast`）が、ControlDeck の workflow executor の包み（`{input, correlation}`）を開いて読むようにした。包みのまま読んで、ControlDeck（Project Lab「声と立ち絵」）から呼ぶと必ず `invalid_voice_cast` になっていた。直に呼ぶ voicecast CLI はそのまま。

## 0.11.1 — 2026-12-09

### 直した不具合

- **空きの少ない機械で更新（provision）が `insufficient_disk_space` で止まった。** 更新のたびに、既に同じ fingerprint で入っている runtime の見積りまで空きを求めていた。これから作る runtime の分だけを数えるようにした（作り直さない物は容量を使わない）。試験は `tests/test_setup.py::test_reapply_needs_no_disk_space_for_installed_runtimes`。

## 0.11.0 — 2026-12-09

- **人物の声づくり（voicecast）を足した。** 立ち絵と設定から声の説明文を作り、Irodori で見本の声の候補を作って選び、声として登録し、台詞を ASR の関門つきで読み上げる。道具 `tools/voicecast/`、ワークフロー `sonic.voice.cast`（`/addon/v1/workflow/voice/cast`）、説明書 `docs/voicecast.md`、スキル `skills/voicecast/SKILL.md`。

## 0.10.1 — 2026-12-08

### 直した不具合

- **画面の「ここで入れる」で Irodori（`tts-irodori`）・MOSS（`sfx-moss`）を入れられなかった。** 設定の API（`/addon/v1/setup/apply`）の profile にこの名前が無く、422 で断っていた。`PROFILE_COMPONENTS` にある名前を全部受けるようにし、試験（`tests/test_setup_profiles_schema.py`）で両方がそろっていることを確かめる。

## 0.10.0 — 2026-12-08

Irodori を「説明文で使う」「見本の声で使う」の 2 通りで、従来と同じ経路（`generate`・`voice/create`・MCP）から使えるようにした版（0.8.0・0.9.0 を含めて正式版にする）。

### 足したもの・変えたもの

- **Irodori の型を VoiceDesign（600M v3）に変えた**。同じ 9 行・同じ条件で v4.1-Small と測り、説明文だけ（CER 0.042 対 0.050）・説明文＋見本の声（0.039 対 0.045）のどちらも低く、速さは同じ、VRAM と重みは小さい（docs/19 の 5.1）。MIT。版を固定。v4.1-Small も `routing.model = "v4.1-small"` で選べる。
- **説明文で使う**: `input.emotion` の日本語の説明で読む。`voice/create` に `engine: "tts.irodori"` を足し、日本語の説明文から見本を作って保存した声にできる（感情別の見本は、中立の見本を参照にして作る）。保存した声は `engine` が一覧に出る。
- **見本の声で使う**: 保存した声に加えて、呼び出しの `input.upload_id` / `reference_grant`（見本の音。書き起こしは要らない）で読める。見本の声も `voice/create`（`method: "clone"`・`engine: "tts.irodori"`）で保存できる。
- **モデルのダウンロード**: Irodori を選ぶ所（読み上げ・声づくり）に「ここで入れる」ボタンと進み具合を足した（未準備でも選べるようにした）。VoiceDesign の tokenizer（`llm-jp/llm-jp-3-150m`、ファイル 6.4MB だけ）も版固定で取る（取っていないと落ちた）。取っていないときは「設定で更新」と案内して断る。
- 実測を `speech_check` つきで確かめた（隔離した SonicForge・GPU）。

### 注意

- 0.8.0 で `tts-irodori` を入れた環境は、重みの版が変わったので、設定の「更新」で入れ直す。

詳しくは `docs/19-hq-audio-models.md` の 5 章を見てください。

## 0.9.0 — 2026-12-07

読み上げの品質を守る仕組みを足した版。

### 足したもの

- **読みの変換辞書**（`/addon/v1/readings`・設定の「読みの辞書」）
  - 表記→読みを、読み上げの前にどの engine（Qwen3-TTS・Irodori・GPT-SoVITS）にもかける。
  - 共通の辞書 `common` はいつもかかる。プロジェクトの辞書は `input.reading_dictionaries` で選ぶ。
  - 長い表記から先に、1 回だけ置き換える。
  - ChaosHead の `tts_readings.json` をそのまま取り込める。
  - 多言語の一括の読み上げにもかかる。
- **読み上げの後の検査**（部品 `speech-check`、CPU）
  - 日本語の読み上げを Haas-ja（Apache-2.0）で書き起こす。
  - fugashi＋unidic-lite で読み（かな）にそろえて、台本と比べる。
  - 結果の `speech_check` に、近さ・長さの比・判定・書き起こしを載せる。
  - 見本の文の混入・繰り返しの暴走・読み落とし・崩れは、seed を変えて作り直す（既定 2 回・最大 5 回）。作り直した中から良いものを返す。
  - 読み違いの語は辞書の候補として返る。画面から 1 押しで辞書に足せる。
  - `input.speech_check` は `auto`（既定）／`report`／`off`。
- profile `hq-audio`・`full-studio` に `speech-check` を入れた。

### 直した不具合

- **Qwen3-TTS の読み上げが止まらなくなることがあった。** 24 字の台詞が 423〜655 秒になった（上流の既定の上限は約 680 秒）。本文の長さから生成の上限を付けた（日本語 1 字 1 秒・最短 15 秒）。
- **声の見本の文が台詞の頭に混ざっていた。** 日本語の声を作るときの既定の見本の文を「はい。わかりました。」に短くした。前に作った声の混入は、検査が見本の文の終わりの後の一番静かな 20ms で切る。
- **Qwen3-TTS の声が作れないことがあった。** 感情を 1 つだけ（例 `["neutral"]`）にして声を作ると「見本が 1 本そろいませんでした（0 本）」で断られていた。

詳しくは `docs/20-readings-and-speech-check.md` を見てください。

## 0.8.0 — 2026-12-07

高品質の音の engine を 2 つ足した版（選んだときだけ使う。既定の道は変えない）。部品が増えるのでマイナーを上げた。

### 足したもの

- **効果音・環境音: MOSS-SoundEffect v2.0**（`audio.moss-sfx`、部品 `sfx-moss`、Apache-2.0）。48 kHz・0.5〜30 秒。帯域が広い（エネルギーの 95% が収まる周波数の平均 4.9 kHz。Stable Audio は 3.6 kHz）。VRAM は約 17 GB で、生成は重い（100 段）。**GPU（gfx1201）での出来はまだ確かめ中**（上流は VAE の復号を fp32 で回す）。確かめ終わるまで既定にも推奨にもしない。
- **日本語の読み上げ: Irodori-TTS v4.1-Small**（`tts.irodori`、部品 `tts-irodori`、MIT）。48 kHz。日本語の自然文で声と言い方を注文できる。保存した声（Qwen3-TTS で作った声を含む）の見本を参照にして、同じ声で読める。ChaosHead の台詞 5 本で、書き起こしの文字誤り率（CER）は平均 0.065（fast は 0.053）。
- profile `hq-audio`（上の 2 つ）。どちらも重みと上流のコードを版で固定し、ライセンスと出どころを整備の記録に残す。ROCm 専用。
- 選び方は `routing.engine`（MCP の `sonic.generate` からも指定できる）。画面ではエキスパートのエンジン選択から選ぶ。`GET /models` の各 task の `engines` に出る。

### 直した不具合

- **Stable Audio の効果音が平らに切れて歪んでいた。** 上流は復号した波形を `clamp(-1, 1)` で切って返す。重い効果音では満値を最大 5 dB 超えていた（10 本のうち 4 本で、満値に張り付いた標本が 7〜575）。その clamp だけを外し、山が -1 dBFS を超えたときだけ全体を下げる（`peak_gain_db` に残す）。超えなかった音は元と同じ。
- 音楽を小さい枠（int8）で作る道が `No module named 'optimum'` で落ちていた（#69）。

詳しくは `docs/19-hq-audio-models.md` を見てください。

## 0.7.0 — 2026-11-29

画面を作り直した版。画面の入口・操作が変わるので、マイナーを上げた。

### 刷新の要点

- **Forge UI Kit（v1.0.0）に載せ替えた。** トークン・ControlDeck ホスト橋・通信・日英の辞書・失敗と待ちの辞書・部品を共通化し、MediaForge と同じ見た目・同じ振る舞いにする土台。ControlDeck のテーマ（6 色・角丸・間隔・密度・動きの抑制）と言語・ライト/ダークの途中変更に追従する。
- **入口を目的ごとに整理した。** 作る（話す・声・文字起こし・会議・効果音・音楽。エキスパートで 会話・セリフ一括・つなげて実行）/ ライブラリ / 状況 / 設定。
- **「シンプル / 詳細」を「エキスパート」1 つにした。** 普段使うものだけを出し、詳細はエキスパートで開く。
- **待ちを分かりやすくした。** 待つ理由・順番・見込み・使用中の相手を画面が日英で示す。Add-on 内の順番待ち（`local_queue`）も区別して出す。
- 旧画面（`app.js` 4,797 行・`localization.js`・`styles.css`）を削除。

### 整理した機能

- 「声」を 1 つの概念にまとめた（ボイス・GPT-SoVITS モデル・参照サンプルを「声」の画面へ集約）。
- ライブラリに削除（1 件・まとめて）を追加。カードは何を作ったかを名乗る。
- 好みの保存先をブラウザからサーバー（`/addon/v1/ui/preferences`）へ移した。

### 直した不具合

- 書き出し先を `host.files.export`（複数形）で頼んでいた。ホストの名前は `host.file.export`。空の `suggested_name` も送っていたのを直した。
- Host への要求の時間切れが効いていなかった（`timeout=None` が「制限なし」と読まれた）。既定 10 秒、GPU の受理 120 秒、書き出し 300 秒、LLM は頼んだ秒数 +30 秒。
- 好みを localStorage に置いていて、埋め込みの枠（不透明 origin）で常に失敗していた。
- 効果音の長さの説明が実装と食い違っていた。種類「UI」の既定が 1 秒で、選ぶと必ず断られていた。
- 待ちの文が生の英語とホストの enum だった。
- 順番待ちが切れた・断られたを `worker_failed` にしていた。`resource_wait_expired` / `resource_rejected` に分けた。
- 並んでいる間の Host への問い合わせが 1 回失敗すると順番待ちごと失敗にしていた。一時的な不達は 30 回まで許す。
- 知らない task を「音楽（20 GiB・占有）」として申告していた。知らない task は断る。
- `live_v2` が `live_api` の私的関数を import していた。AI の stream が 2 実装あった。
- 試験の `load_app()` が app を読み直せず、全試験が最初の data dir を共有していた。
- 配布物に `frontend/` を丸ごと入れていた。ビルド済みの 6 ファイルだけにした。

### 互換性

- Add-on の API（`/addon/v1/...`）と契約（schemas）は変わらない。呼び出し側の変更は不要。
- 旧画面の「シンプル / 詳細」の保存値は引き継がない（初回はシンプル相当で始まる）。
- 画面の URL・操作の位置が変わる。旧 `app.js` などを直接参照している外部の仕組みがあれば壊れる。
- 効果音の長さは契約どおり 0.1〜120 秒。
