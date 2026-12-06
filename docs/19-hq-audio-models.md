# 19. 高品質の音のモデル（MOSS-SoundEffect v2.0・Irodori-TTS v4.1・MiniMax Music 3）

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

（測定の節を埋めたあと、導入判断の一覧を 4 節に書く）
