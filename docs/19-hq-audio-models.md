# 19. 高品質の音のモデル（MOSS-SoundEffect v2.0・Irodori-TTS v4.1 ほか）

Status: 評価中（2026-12-07）。既定の道（Qwen3-TTS・Stable Audio 3 Small-SFX・ACE-Step 1.5）は変えない。新しいモデルは選んだときだけ使う。

## 1. 何を足したか

| 部品（setup の component / profile） | engine id | task | runtime | 重み（版を固定） |
|---|---|---|---|---|
| `sfx-moss` | `audio.moss-sfx` | `audio.sfx.generate`・`audio.ambience.generate` | `sfx-moss-rocm` | `OpenMOSS-Team/MOSS-SoundEffect-v2.0@517659da` |
| `tts-irodori` | `tts.irodori` | `speech.tts.synthesize` | `tts-irodori-rocm` | `Aratako/Irodori-TTS-v4.1-Small@2b28324d`・`Aratako/Semantic-DACVAE-Japanese-32dim@47376ee2` |
| profile `hq-audio` | 上の 2 つをまとめて入れる | | | |

- 版の固定は `backend/sonicforge/setup.py` の `MODEL_REVISIONS`。整備（prefetch）は固定した版を取りに行き、違う版の snapshot が返ったら使わない。上流のコードも git の commit で固定する（`MOSS_SFX_SOURCE`・`IRODORI_SOURCE`・`DACVAE_SOURCE`）。
- ライセンスは `MODEL_LICENSES` に持ち、整備の記録（`/setup/status` の detail.models[].license・source）と生成物の出どころ（`model_license_id`・`model_revision`）に残す。どちらも許諾型（Apache-2.0・MIT）なので同意の手続き（accepted_terms）は要らない。
- どちらも ROCm 専用（CPU では setup が断る）。`transformers` の版が衝突する（MOSS は 4.57、Irodori は 5.x）ので venv を分けた。
- 選び方: HTTP / MCP の `sonic.generate` で `routing: {"engine": "audio.moss-sfx"}` または `{"engine": "tts.irodori"}`。画面はエキスパートのエンジン選択。`GET /models` の各 task の `engines` に出る。

### 1.1 engine ごとの決まり

- **MOSS-SoundEffect**: 長さ 0.5〜30 秒（学習の上限。上流は常に 30 秒ぶんを作って切り出すので、短くしても速くならない）。指示文は英語・中国語で学習されている。日本語の指示文は SonicForge の既存の正規化（`prompting.normalize_sfx_prompt`）が英語へ直して渡す。DiT は bf16。上流の `torch.compile` + CUDA Graph は ROCm で確かめていないので既定で切る（`TORCHDYNAMO_DISABLE=1`、`SONICFORGE_MOSS_COMPILE=1` で戻す）。単発の効果音は後ろの無音を落とす（環境音は落とさない）。
- **Irodori-TTS**: 日本語専用（英語の文は断る）。`input.emotion`（または `style`）に日本語の自然文を書くと声と言い方の注文（caption）になる。英語の注文文（Qwen3 の preset）は渡さない。`voice_id` の声に見本の音があれば、それを参照にして同じ声で読む（Qwen3-TTS で作った声もそのまま使える。感情別の見本があればその感情の見本）。DiT は bf16、codec は CPU の fp32。上流は SilentCipher の透かしを入れるが、SilentCipher を入れていないので透かしは入らない（結果の `watermarked` に出る）。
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
