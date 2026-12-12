# 19. 高品質の音のモデル（MOSS-SoundEffect v2.0・Irodori-TTS v4.1 ほか）

> **0.13.0（2026-12-12）: ACE-Step は削除した。音楽の engine は ACE Music v1 Flash だけ**（[docs/21-ace-music.md](21-ace-music.md)）。以下の ACE-Step の記述は、選んだ当時の調査の記録として残す。

Status: 評価中（2026-12-07）。既定の道（Qwen3-TTS・Stable Audio 3 Small-SFX）は変えない。新しいモデルは選んだときだけ使う。

## 1. 何を足したか

| 部品（setup の component / profile） | engine id | task | runtime | 重み（版を固定） |
|---|---|---|---|---|
| `sfx-moss` | `audio.moss-sfx` | `audio.sfx.generate`・`audio.ambience.generate` | `sfx-moss-rocm` | `OpenMOSS-Team/MOSS-SoundEffect-v2.0@517659da` |
| `tts-irodori` | `tts.irodori` | `speech.tts.synthesize` | `tts-irodori-rocm` | 既定 `Aratako/Irodori-TTS-600M-v3-VoiceDesign@e863a3a9`（0.10.0 で v4.1-Small から変更。2.2）・`Aratako/Semantic-DACVAE-Japanese-32dim@47376ee2`・tokenizer `llm-jp/llm-jp-3-150m@b112feef`（ファイルだけ）。選べる別の型 `Aratako/Irodori-TTS-v4.1-Small@2b28324d` |
| profile `hq-audio` | 上の 2 つをまとめて入れる | | | |

- 版の固定は `backend/sonicforge/setup.py` の `MODEL_REVISIONS`。整備（prefetch）は固定した版を取りに行き、違う版の snapshot が返ったら使わない。上流のコードも git の commit で固定する（`MOSS_SFX_SOURCE`・`IRODORI_SOURCE`・`DACVAE_SOURCE`）。
- ライセンスは `MODEL_LICENSES` に持ち、整備の記録（`/setup/status` の detail.models[].license・source）と生成物の出どころ（`model_license_id`・`model_revision`）に残す。どちらも許諾型（Apache-2.0・MIT）なので同意の手続き（accepted_terms）は要らない。
- どちらも ROCm 専用（CPU では setup が断る）。`transformers` の版が衝突する（MOSS は 4.57、Irodori は 5.x）ので venv を分けた。
- 選び方: HTTP / MCP の `sonic.generate` で `routing: {"engine": "audio.moss-sfx"}` または `{"engine": "tts.irodori"}`。画面はエキスパートのエンジン選択。`GET /models` の各 task の `engines` に出る。

### 1.1 engine ごとの決まり

- **MOSS-SoundEffect**: 長さ 0.5〜30 秒（学習の上限。上流は常に 30 秒ぶんを作って切り出すので、短くしても速くならない）。指示文は英語・中国語で学習されている。日本語の指示文は SonicForge の既存の正規化（`prompting.normalize_sfx_prompt`）が英語へ直して渡す。DiT は bf16。上流の `torch.compile` + CUDA Graph は ROCm で確かめていないので既定で切る（`TORCHDYNAMO_DISABLE=1`、`SONICFORGE_MOSS_COMPILE=1` で戻す）。単発の効果音は後ろの無音を落とす（環境音は落とさない）。
- **Irodori-TTS**: 日本語専用（英語の文は断る）。使い方は 2 つで、詳しくは 5 章。`input.emotion`（または `style`）に日本語の自然文を書くと声と言い方の注文（caption）になる。英語の注文文（Qwen3 の preset）は渡さない。`voice_id` の声に見本の音があれば、それを参照にして同じ声で読む（Qwen3-TTS で作った声もそのまま使える。感情別の見本があればその感情の見本）。DiT は bf16、codec は CPU の fp32。上流は SilentCipher の透かしを入れるが、SilentCipher を入れていないので透かしは入らない（結果の `watermarked` に出る）。
- **gfx1201**: fp32 の大きな matmul（M > 2^19）が黙って壊れる。どちらも推論の重い部分は bf16 で回す。

## 2. 調べ（公式→コミュニティ、2026-12-07）

| 候補 | ライセンス | 重み | ROCm | 調べて分かったこと |
|---|---|---|---|---|
| MOSS-SoundEffect v2.0（OpenMOSS） | Apache-2.0（重み・コードとも） | 11.2 GB（DiT＋umT5 の文の符号器＋VAE） | 公式の記載なし・報告なし。本機で CPU と GPU の出来を突き合わせて確かめる | Python 3.12 以上。transformers 4.57・diffusers 0.37。常に 30 秒ぶんを作って切り出す（短くしても速くならない）。推奨 100 段・CFG 4.0・sigma_shift 5.0。指示文は英語・中国語。学習データの出どころの問い（GitHub issue #218）は未回答 |
| Irodori-TTS v4.1-Small（Aratako） | MIT（重み・コードとも）。上流は悪用（なりすまし等）の禁止を明記 | 約 1 GB（DiT）＋ codec 0.3 GB | 作者が AMD での推論を確認済みと明記 | 日本語専用。transformers 5.x（4.x の部品と同居できない）。注文文（caption）は日本語の自然文。参照音での声の複製あり。上流は SilentCipher の透かしを任意で入れる |
| MiniMax Music 3（HF 公開の重み） | 独自の COMMUNITY LICENSE。商用では画面への表示義務、年商 2,000 万ドル超は別の許可、AUP 11 で機械生成の表示 | 約 57 GB | CUDA 専用の記載 | **見送り**（司令塔の判断 12/07）。32 GB に載らず、表示義務がゲームの画面に及ぶ |
| Stable Audio 3 Medium（Stability） | Stability Community License（gated） | 10.45 GB | 既存の Small と同じ系統 | 10 GB を超えるので今回は試さない（司令塔の条件「10 GB 以下なら」） |
| ACE-Step 1.5 の設定（turbo / sft、LM 0.6B / 1.7B） | MIT | sft の DiT 4.8 GB（turbo と同じ大きさ） | 本番で稼働中 | turbo は 8 段に蒸留され CFG を使わない。sft / base は 32〜100 段と CFG が要る。新しい模型の代わりに、既存の ACE-Step の設定で上がるかを測る |

参考: 公式の model card・GitHub の README と issue（2026-12-07 に読んだ版）。

## 3. 測ったこと（2026-12-07、途中）

試聴の材料・測定の表・聞き比べのページは SonicForge の外（`ControlDeck/output/sonicforge-hq-audition/`、`index.html` と `measurements.md`）。道具（`tools/`）で作り直せる。測定は ffmpeg の ebur128（LUFS・真のピーク）、50ms 窓で -60 dBFS 未満の割合（無音）、|x| ≥ 0.999 が 3 サンプル以上続く連（クリップ）。台詞は kotoba-whisper v2.0 で書き起こし、台本の読み（ひらがな）との文字誤り率（CER）を出す。

### 3.1 CPU で確かめたこと（GPU を使わずに済む範囲）

- **Irodori**: CPU の fp32 で 1 文 4.6 秒の音を 19 秒（読み込み 4.7 秒）。参照音での複製も通る（上流の読み込みが torchcodec を要る問題は worker で soundfile に差し替えて解消）。開発用の SonicForge 経由（`routing.engine = tts.irodori`）でも通る。ChaosHead の 5 人の台詞（注文文だけ）: 平均 CER 0.065（kai 0.000・victor 0.016・mira 0.031・leon 0.122・elena 0.155。誤りの多くは数字と固有名詞の表記）。文の間に完全な無音の間が入る（無音の割合 0.22、前後の無音はほぼ 0）。
- **MOSS**: CPU で 2 段・8 段とも通る（8 段・5 秒で 71 秒）。重みの読み込み 8〜13 秒。100 段（既定）は CPU で 1 本約 9.6 分（上流は常に 30 秒ぶんを作るので、短い効果音でも同じ）。出力が ±1 を超えることがあり（CPU 100 段の base_artillery で満値に張り付いた標本 10）、書き出し前に -1 dBFS の上限で下げるようにした（`peak_gain_db` に下げた量を残す）。
- **MOSS（CPU・100 段・10 本）**: 1 本 9〜10 分。平均 -10.6 LUFS（Stable Audio より約 6 dB 大きい）。復号の最後が飽和に近く、ほとんどの音で山が満値に届く（-1 dBFS の上限で 1 dB 下げた）。帯域は広い（エネルギーの 95% が収まる周波数の平均 4.9 kHz。Stable Audio 3.6 kHz・手続き生成 2.4 kHz）。120 Hz 未満の割合は 0.29 で、Stable Audio（0.41）・手続き生成（0.54）より低い＝「重さ」は相対的に軽い。
- **MOSS の VAE の復号は fp32**: 上流は復号を `autocast("cuda", float32)` で回す。30 秒・48 kHz の復号は gfx1201 の fp32 GEMM 破損の条件（M > 2^19）に入りうる。GPU と CPU の突き合わせ（3.2 の 1）で確かめるまで、GPU の出力は信じない。
- **MOSS の GPU（1 回だけ、途中で止めた）**: process 全体で 16.5 GB を握った（rocm-smi）。VAE の復号で MIOpen が最大 2.58 GB の作業域を求め、初回は解法の探索に時間がかかる。見積り（`jobs.MOSS_SFX_PEAK_BYTES`）を 18 GiB に直した。
- **Stable Audio 3 Small-SFX（今の既定・CPU）**: 10 件で 1 件 9〜15 秒。**真のピークが 0 dBTP を超えるものが 4 件・クリップの連が計 67**。原因は上流の `generate` の最後の `clamp(-1, 1)`。重い効果音では満値を最大 5 dB 超えていて（base_destroy 5.0 dB・rail_fire 3.6 dB・missile_launch 1.6 dB・base_artillery 1.5 dB）、超えた所が平らに切れていた（16bit の満値に張り付いた標本 7〜575）。**既定の道の不具合なので直した**: その clamp だけを外し、山が -1 dBFS を超えたときだけ全体を下げる。同じ seed で作り直すと、超えなかった 6 本は元と同じ（相関 1.0）、超えた 4 本は切れずに収まった（クリップの連 0、真のピーク最大 -0.9 dBTP）。手続き生成の今の素材にはクリップが無い。

### 3.2 GPU で測ること（音の班の BGM のあと）

- MOSS の GPU（bf16）と CPU を同じ seed・段数で作って波形の相関を見る（gfx1201 の破損の確かめ）。そのあと 10 件 ×（100 段・50 段）。VRAM の山と生成の秒を測り、`jobs.MOSS_SFX_PEAK_BYTES`（今は仮の 10 GiB）を実測へ直す。
- Irodori の GPU（注文文だけ・Qwen3 の声の見本を参照）と Qwen3-TTS（同じ声）。`jobs.IRODORI_PEAK_BYTES`（仮の 4 GiB）を実測へ直す。
- ACE-Step 1.5: turbo＋LM 0.6B（今の既定）・turbo＋LM 1.7B・sft 50 段＋CFG 7.0 を 3 曲で。

### 3.3 GPU で測ったこと（2026-12-07 朝、途中で打ち切り）

- **MOSS の GPU は正しく動く**: 同じ seed・段数で GPU（bf16＋VAE fp32）と CPU を作り、波形の相関は 0.956〜0.999。gfx1201 の fp32 GEMM 破損は出ていない。
- **MOSS の GPU の重さ**: VRAM の山 16.66 GiB（`torch.cuda.max_memory_allocated`。見積り 18 GiB で足りる）。1 本 約 102〜149 秒。段数にほとんど依らない（VAE の fp32 の復号が大半）。50 段と 100 段は波形の相関 0.999 で、時間もほぼ同じ。段を減らしても速くならない。
- **打ち切ったもの**: 台詞の比べ（Qwen3 と Irodori の声の複製・3 seed）と BGM の設定替え（ACE-Step sft）は、利用者の新しい指示（読みの辞書と検査の導入、docs/20）を先にするため止めた。まだ測っていない。

## 4. 導入判断の一覧（2026-12-07 04:00 時点）

聞き比べの場所: ControlDeck の `output/sonicforge-hq-audition/index.html`（自動では鳴らない）と `measurements.md`。GPU の測定は音の班の制作が終わるまで止めている。

| 候補 | ライセンス | VRAM | 速さ | 測定 | 判断 |
|---|---|---|---|---|---|
| **Stable Audio の clamp の直し**（既定の効果音） | — | 変わらない | 変わらない（CPU 1 本 9 秒） | 満値を超えた 4/10 本が切れずに -1 dBFS に収まる。クリップの連 67 → 0。超えなかった音は元と同じ | **推し（0.8.0 に入れた）**。ChaosHead の効果音を作り直すなら入れ替え後に |
| **Irodori-TTS v4.1-Small**（日本語の台詞） | MIT（悪用の禁止を上流が明記） | GPU 未測（仮 4 GiB。重みは約 1 GB） | CPU で 1 本 20〜41 秒（fast 24 段は約 40% 速い） | 5 本の CER 平均 0.065（fast 0.053）。クリップ 0。文の間に完全な無音の間 | **推し（選べる道として）**。日本語の注文文で声を作れる。既定の Qwen3-TTS は変えない。Qwen3 の声の複製で読ませた比べは GPU 待ち |
| **MOSS-SoundEffect v2.0**（効果音・環境音） | Apache-2.0（学習データの出どころの問い #218 は未回答） | 約 17 GB（1 回の観測） | CPU で 1 本 9〜10 分（常に 30 秒ぶんを作る）。GPU 未測 | 帯域が広い（95% 帯域 4.9 kHz）・音が大きい（-10.6 LUFS）・低域の割合は低い（0.29） | **保留→選べる道として可**。GPU（gfx1201）で正しく動くことは確かめた（CPU との相関 0.956〜0.999、3.3）。1 本 100〜150 秒・16.7 GiB で他の生成と並べにくいので、既定にはしない |
| ACE-Step 1.5 の設定替え（turbo＋LM 1.7B・sft 50 段） | MIT | 未測（20 GB 帯） | 未測 | 未測（sft の重み 4.8 GB は取得済み） | **GPU 待ち**。音の班と同じ VRAM 帯なので、制作が終わってから |
| MiniMax Music 3 | 独自（商用で画面への表示義務・年商 2,000 万ドル超は別許可・機械生成の表示） | 57 GB | — | — | **見送り**（CUDA 専用・32 GB に載らない・表示義務がゲームの画面に及ぶ） |
| Stable Audio 3 Medium | Stability Community（gated） | 重み 10.45 GB | — | — | **見送り**（条件の 10 GB を超える） |

## 5. Irodori の 2 つの使い方と型の選定（0.10.0、2026-12-08）

2026-12-08 利用者「Irodori の機能を SonicForge に実装して。説明文、もしくは見本の声で使う方法を実装して、従来と同じ経路で使えることを確認して。モデルのダウンロードを機能ページにつけて」。

### 5.1 型の選定（同じ 9 行・同じ条件・GPU・seed 1234・40 段）

試験の台詞は ChaosHead の 9 行（3 人 × 3 行。`/data1tb/tts-eval/testset/testset.json`）。採点は同じ ASR（Haas-ja）で書き起こし、読み（かな）の文字誤り率（CER）。caption は人物ごとの日本語の説明文。見本は同じ人物の参照音（Qwen3 の今の声）。速さと VRAM は SonicForge の runtime（`tts-irodori-rocm`、torch 2.10・ROCm 7.2.1・bf16、GPU は R9700 で他の作業と共有）で測った。

| 型 | 使い方 | CER（9 行の平均） | 生成の速さ（9 行の合計秒 / 音の合計秒） | VRAM の山（torch） | 重み |
|---|---|---|---|---|---|
| v4.1-Small | 説明文だけ | 0.050 | 63.7 / 96.3（0.66） | 1.79 GiB | 2.9 GB |
| v4.1-Small | 説明文＋見本の声 | 0.045 | 75.7 / 100.6（0.75） | 1.88 GiB | |
| **VoiceDesign 600M v3（既定）** | 説明文だけ | **0.042** | 66.6 / 96.7（0.69） | 1.51 GiB | 2.3 GB |
| **VoiceDesign 600M v3（既定）** | 説明文＋見本の声 | **0.039** | 72.7 / 97.2（0.75） | 1.66 GiB | |

- 参考（前回の評価・同じ条件）: VoiceDesign の説明文だけ 0.047、説明文＋見本 0.035。Qwen3 の読み方を変えた比べ A-qwen3kana 0.120、B-qwen3dict 0.051。**同じ seed でも 9 行のうち 7 行は両方の型で CER が同じ**で、差は 2 行（leon 系の 1 行・elena 系の 1 行）の読み違いから出ている。n=9 の差は有意とまでは言えない。
- **決め方**: 両方の使い方で VoiceDesign が低い（0.042 対 0.050、0.039 対 0.045）。速さは同じ（RTF 0.66〜0.75）、VRAM は VoiceDesign の方が小さく、重みも小さい。「説明文で声を作る」ことに専用の学習をされた型で、見本の声も受けられる（上流の README: text・reference speech・caption の 3 本立て）。**見本の声で読むのに優れる別の型は見つからなかった**ので、部品は 1 つの型（VoiceDesign）だけを取る。v4.1-Small は `routing.model = "v4.1-small"` で選べる（部品は取らないので別に取得が要る）。
- **ライセンスと版**: どちらも MIT（Hugging Face のカードの license 欄）。VoiceDesign `e863a3a93e652e09afeff3e84823a206a0a60314`、v4.1-Small `2b28324dc263ed5e6638b3cf3dd94c82ead07b4b`、codec `47376ee24834d7a05a48ebabfe3cde29b3c5e214`（MIT）、tokenizer `llm-jp/llm-jp-3-150m@b112feef602fff752e4dac4c30af6a2c2fa41c7a`（Apache-2.0。ファイル 3 つ・約 6.4MB だけ）。上流のコードは MIT で commit `f01c08cd` に固定のまま（VoiceDesign もこの commit で動く）。
- **取りこぼしていた依存**: VoiceDesign は文と注文文の tokenizer を `llm-jp/llm-jp-3-150m` から名前で読む。取っていないと「huggingface.co に繋げない」で落ちた（実測）。setup が版を固定して tokenizer のファイルだけを取り、worker は名前を固定の写しへ向けて外へ取りに行かない（`HF_HUB_OFFLINE=1`）。
- 注意: 型を変えたので、0.8.0 で `tts-irodori` を入れた環境は、設定の「更新」で新しい重みを取り直す（部品の指紋に重みの版が入っているため、実行環境ごと作り直しになる）。取っていないまま使うと `model_not_downloaded: ... Open Settings and run Update` と案内して断る。

### 5.2 (a) 説明文で使う

- **読む**: `/addon/v1/agent/generate`（MCP `sonic.generate`）で `routing: {"engine": "tts.irodori"}`、`input.emotion` に日本語の声と言い方の説明（caption）。声（voice_id）も見本も無ければ説明文だけで読む。保存した声に日本語の説明（`recipe.design_instruction`）があれば先頭に付け、`input.emotion` の言い方を後ろに足す（実測で「説明文＋見本」が最良なので、見本があっても説明文は外さない。英語の説明は渡さない）。
- **説明文から声を作って保存する**: `/addon/v1/agent/voice/create`（MCP `sonic.voice.create`）で `method: "design"`・`engine: "tts.irodori"`・`languages: ["ja"]`・`description`（日本語の説明文）。Qwen3 の design と同じ手順で、(1) 説明文だけから中立の見本を 1 本作る（本文 `sample_text`・`seed` で再現する）、(2) 感情別（`emotions`）の見本は、その見本を参照にして感情の注文文を足して作る、(3) 見本を保存して以後は「説明文＋見本」で読む。保存した声は `engine: "tts.irodori"`（一覧にも出る）で、作った型（`model`）で読み続ける。ChaosHead は各キャラクターの見本の声をこの道で作る。

### 5.3 (b) 見本の声で使う

- **保存した声**: 見本の音を持つ声（Qwen3 で作った声・Irodori で作った声・複製の声）の `voice_id` を渡す。感情別の見本があれば `input.emotion` の言い方でその感情の見本を使う。
- **見本の音を渡す**: `input.upload_id`（`/addon/v1/uploads` で取り込んだ音）または `input.reference_grant`（ControlDeck の grant）。保存した声より優先。説明文（`input.emotion`）は併用できる。結果の `reference_source` は `request`（渡した見本）か `voice`（保存した声の見本）。
- **見本の声を保存する**: `voice/create` で `method: "clone"`・`engine: "tts.irodori"`・`rights_confirmed: true`・`upload_id` か `reference_grant`。Irodori は見本の書き起こしを使わないので `reference_text` は要らない（Qwen3 は従来どおり必須）。人の声は使ってよいものだけ。

### 5.4 画面（Forge UI）

- 読み上げ（エキスパートのエンジン）で Irodori を**選べる**（未準備でも無効にしない）。選ぶと「準備が必要」の案内に「ここで入れる」ボタンが出て、押すと部品 `tts-irodori`（実行環境＋重み＋tokenizer の取得）をそのまま入れ、進み具合（ジョブの進捗）をその場に出す。設定の部品の一覧にも従来どおり並ぶ（エキスパート）。効果音の MOSS も同じ案内から入れられる。
- 声づくり（シート）の「作り方: 言葉で作る」と「複製」のエンジン選択に Irodori が加わった（エキスパート。日本語専用なので言語は日本語に固定される）。読み上げの Irodori には「見本の声（任意）」（音の取り込み）が出る。

### 5.5 従来と同じ経路で使えることの確認（2026-12-08）

隔離した SonicForge（ポート 9148、捨てるデータ置き場。本番の 9140 には触れていない）に、GPU で Irodori を載せて HTTP から通した。

| 確認 | 手順 | 結果 |
|---|---|---|
| (a) 説明文で読む | `agent/generate`・`routing.engine=tts.irodori`・`input.emotion`=説明文・seed 1234 | 成功。5.56 秒の音、`model=voicedesign-v3`、caption が反映、読み込み 6.0 秒＋生成 5.3 秒、VRAM の山 1.60 GiB。`speech_check` が付き、similarity 1.0・verdict ok |
| (a') 説明文から声を作る | `agent/voice/create`・`method=design`・`engine=tts.irodori`・`emotions=[neutral, anger]` | 26 秒で `anchored: true`・`engine: tts.irodori`・感情の見本 2 本を保存 |
| (a'') その声で読む | `agent/generate`・`voice_id`（中立／`emotion: anger`） | 成功（見本を参照・`reference_source=voice`・caption＝保存した説明文）。中立 similarity 1.0、anger 0.926（「退路」を「パイル」と聞き違え。model の読み違いを検査が見つけている） |
| (b) 見本の音を渡す | `/uploads` で見本を取り込み → `generate`（`input.upload_id`、説明文なし／あり） | 成功（`reference_source=request`）。説明文なし 0.861・あり 0.889（どちらも「北境」を「北京」と読む。検査が `misread` と判定） |
| (b') 見本の声を保存して読む | `voice/create`（`method=clone`・`engine=tts.irodori`・書き起こし無し）→ `generate` | 成功（`reference_source=voice`）。similarity 0.861 |
| 従来の経路 | 同じ SonicForge で engine 指定なしの `generate`（Qwen3-TTS、Ono_Anna） | 成功（既定は変わらない） |

- MCP の `sonic.generate` の `routing.engine = tts.irodori` は、本物の HTTP と同じ入口（`agent/generate`）に同じ形の入力で通っている。入力の形は試験（`tests/test_irodori_voices.py`）でも確かめた。
- 手順の再現: 隔離の data に `runtime-state/tts-irodori-rocm`（実行環境）と `models/huggingface`（重み）を置き、`SONICFORGE_PORT=9148 SONICFORGE_DATA_DIR=<捨てる場所> .venv/bin/python -m sonicforge serve`。重みの取得は setup と同じ `_prefetch_models`（版固定・ライセンスの記録つき）で行った（VoiceDesign 2.3GB＋codec 0.4GB＋tokenizer 6MB を取得）。部品を実行環境から作り直す setup 全体（約 8GB の実行環境）は、重くなるので走らせていない。
