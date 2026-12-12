# 21 ACE Music v1 Flash（音楽の生成の選べる engine）

2026-12-12 に追加（0.13.0）。**ACE Music** は https://acemusic.ai 、モデルは
https://huggingface.co/ACE-Music/ACE-Music-V1-Flash （TimeDomain, Inc.）。歌入りの曲・楽器だけの曲を作る
音楽のモデルなので、`music.generate` の engine として足した。効果音（MOSS・Stable Audio 3）は変えない。
既存の ACE-Step（`music.ace-step-1.5`）は**既定のまま**で、`routing.engine` で選ぶ。

## 出所の表示（ライセンス第 3 節・必須）

重みは **ACE Music v1 Flash Community License**（上流のコードは Apache-2.0）。第 3 節の「Attribution link」が、
このモデルを使う製品に **"ACE Music" を https://acemusic.ai へのリンクで出す**ことを求める。SonicForge は次の形で満たす。

| 出す場所 | 内容 |
|---|---|
| 音楽の画面（ACE Music を選んだとき） | 「この曲は **ACE Music**（https://acemusic.ai）v1 Flash で作ります…」＋モデルの配布元（Hugging Face）へのリンク。補足文字と同じ大きさ・同じ色の常時表示（hover だけにしない） |
| 設定画面（about・credits の役） | 常に 1 行（「音楽の生成には ACE Music（acemusic.ai）を選べます」＋リンク） |
| CLI の `--help` / `--version` | 名前とアドレス |
| README・この文書・MCP のスキーマ（`schemas/generate-request.json`） | 名前とアドレス |
| `/models` の engine | `attribution`（text・url・model_url・license） |
| 生成の結果 `payload.attribution` | 同上。WAV には AI 生成の印（INFO/ICMT）を付ける（ライセンスの勧め） |

そのほかの守ること: **生成した音声で他のモデルを学習してはいけない**（Model Derivative の定義）。音楽の生成を
**主な目的とするサービス**として他人へ提供するには別のライセンスが要る（第 4 節 3。SonicForge は個人の利用）。
重みの取得は同意（`music-acemusic` の画面の同意・`--accept-term acemusic-v1-flash-community-license`）が先。

## 実行環境 `runtimes/music-acemusic-rocm`

ACE-Step の `music-rocm`（torch 2.10・Python 3.11/3.12）とは**混ぜない別の venv**。上流の docs/INSTALL.md
（Linux with an AMD GPU）が検証した組み合わせを、同じ手順で作る（`setup.py` の `_provision_acemusic`）。

1. `uv venv --python 3.14`（uv は PATH に無ければ `cache/uv-boot` へ固定の版を入れる）
2. `uv pip install -r requirements.txt`: vLLM の ROCm 版（`0.34.0rc1.dev1108+gf8b29fab4.rocm100`）。torch 2.13.0+rocm10.0.0 を連れてくる。wheel だけで 10GB 超
3. 上流のコードを commit `e8494787cf43` で取り（git）、`uv sync --inexact --no-editable`（venv の中へ閉じる）
4. Rust の実行ファイル `acemusic`（release v0.1.0 の tar.gz、SHA-256 を固定して検証）を `bin/acemusic` へ
5. smoke: `torch`・`vllm`・`acemusic` の import、`acemusic --version`、`acemusic hardware --json`（GPU は使わない）
6. 重み `lm`・`dit`・`decoder`（約 9.9GB）を `models/acemusic` へ `acemusic download`（hub の一覧の長さと SHA-256 で検証、取り直さない）

見積りは約 50GB（venv 約 20GB・重み約 10GB・uv のキャッシュの余裕）。失敗しても最後の無事な runtime は残る（staging → 入れ替え）。

### 取り直しを避ける（この PC）

環境変数 `SONICFORGE_ACEMUSIC_SEED_DIR` に、隔離して確かめた置き場（例 `/data2tb/sonic-eval/acemusic`）を渡す。
あれば `uvcache/`（uv のキャッシュ）・`repo/`（git の写し）・`dl/acemusic-linux-x86_64.tar.gz`・`models/` を使い回す
（実行ファイルは SHA-256 を、コードは commit を、重みは `acemusic download` の検証を通す）。同じファイルシステムなら
venv はキャッシュへのハードリンクで、容量が増えない。別のファイルシステムなら複製（約 20GB）。
**無ければ手順どおり取る**（別の PC では何も渡さなくてよい）。

## 担い手 `worker_packs/acemusic/worker.py`

標準ライブラリだけで書き、runtime の Python 3.14 で動く。上流の常駐 service（`acemusic service start`）を
要るときだけ起こし、HTTP（`POST /api/sessions` → `GET /events` → `GET /wav`）で曲を作らせる。

- **依頼の形**: 既存の音楽の生成と同じ（`prompt`/`description`・`lyrics`・`instrumental`・`duration_sec`・`bpm`・トップレベルの `seed`）。
  歌入りは歌詞を**必ず**渡す（空なら断る）。楽器だけは歌詞を空にして、説明に `instrumental` を添える。長さ・seed・bpm は plan へ値として入る。
  言語は歌詞から決まる（`vocal_language` は受け付けるが service へは渡さない）。説明＋歌詞は 4096 文字まで。
- **長さ**: 1〜600 秒（受付の検査は既存のまま）。10 秒未満は出来を保証しない。
- **出力**: service の WAV（48 kHz・2ch・24bit・−16 LUFS）。`loop` は既存の仕組みがそのまま後処理する。
- **起動・停止**: 初回に起動（約 135 秒）、以後は温まったまま。EOF・SIGTERM・遊休（`SONICFORGE_ACEMUSIC_IDLE_SEC`、既定 300 秒）で
  `POST /api/shutdown`→ポートが拒否するまで待つ→無理なら `acemusic service stop`。状態は `cache/acemusic/service.json`
  に書き、worker が落ちて service が残っても次の worker が引き継ぐ（止めている最中なら待つ）。
  service の設定・曲の置き場・XDG は `cache/acemusic/` の中（利用者の `~/.config` を使わない）。取り出した曲は library から消す。

## GPU の貸し借り

- ホストへの申告: 起動中の山 **28 GiB**（実測 27.8）・`exclusive-preferred`・小さい枠へ落とす道は無い（`minimum_bytes` なし）。
  residency は `sonicforge:acemusic`。ACE-Step が無く ACE Music だけの機械では、engine を選ばなくても同じ申告になる。
- 常駐: 温まった service は約 16.4 GiB を握る。`_WARM_ENGINES` に入れ、`/addon/v1/resources/residency` に（17 GiB の目安で）載せる。
  誰も使わない時間（`WARM_IDLE_SEC` 既定 180 秒）・ホストの `step-aside`（走っていないとき）で降ろす。降ろすと worker が service を止める。
  **走っている曲は切らない。**

## 実測（2026-12-12・R9700・隔離）

起動 約 135 秒・起動中の VRAM 最大 27.8 GiB。45 秒の曲 約 19 秒・生成中 最大 16.4 GiB（lm=vllm bf16、DiT・decoder は PyTorch）。
SonicForge 経由の実測は implementation-status の 0.13.0 を見る。

## 選び方

- 画面: 音楽 → エキスパート → エンジン（ACE-Step 1.5 / ACE Music v1 Flash）。未準備なら設定の「音楽（ACE Music）」で同意して入れる。
- API / MCP: `routing.engine = "music.acemusic-v1-flash"`（`sonic.generate` の `routing`）。
- 準備: `./sf.sh setup apply music-acemusic --accept-term acemusic-v1-flash-community-license`。
