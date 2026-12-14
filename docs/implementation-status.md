# SonicForge Implementation Status

Last updated: 2026-09-05

This file separates **code availability** from **executed evidence**. `IMPLEMENTED` means the path exists on `impl/full-platform-baseline`; it does not mean real models, AMD/ROCm, existing M5 hardware/client, browser E2E or the current full test suite have passed. Anything not actually executed remains `NOT TESTED`.

## Japanese Irodori and English Supertonic speech synthesis (candidate)

- The two retired worker packs have been removed from distribution. Irodori handles Japanese synthesis and voice creation; the independently installed, license-gated CPU Supertonic 3 handles English with its built-in voice only. Whisper remains Japanese/English in its own setup runtime. See [routing, licensing and storage safety](22-irodori-only-speech.md).
- PASS: isolated real CPU runs from the HTTP job entry point generated a Japanese WAV via a legacy Qwen engine hint (48 kHz, 3.64 s). An authorized clone with a synthetic reference and no transcript also generated a valid WAV (48 kHz, 2.92 s). These Japanese checks were performed before adding the separate English engine. No GPU worker or live voice data was changed.
- PASS: the independent English installer validated eight fixed asset hashes against an isolated, read-only archive replay. A fresh SDK venv produced valid PCM16 44.1 kHz mono. The opt-in real HTTP regression synthesized one English Auto and one explicit English request from that isolated environment. On Ryzen 7 9700X with four CPU threads, the same 6.478-second sample completed via HTTP in 1.492 s cold and 0.736 s warm. Direct and live requests do not substitute stock speech for a saved voice. The remote download was not exercised by that archive-replay test.
- PASS: isolated Chromium UI tests: 187 checks for the initial retirement and 85 after adding English (including explicit switch to built-in, saved-voice protection and Japanese Irodori). Covered keeping and identifying unsupported legacy voices. The dedicated live worker and setup suites passed 17 and 19 checks respectively after adding English.
- NOT TESTED: production deployment/cleanup and local real GPU Irodori for this candidate. Historical files are not removed automatically.

## Saved voices: multi-select deletion (2026-12-14)

- Create → Voices now has a Select button next to New voice. The user can select saved voice settings by name, cancel, or confirm deletion of exactly the selected count. Existing generated audio is retained. The existing individual voice deletion route handles each selection; after a partial failure the failed selections can be retried without repeating successful deletions.
- PASS: `./sf.sh ui-build`, `./sf.sh ui-check`, and `scripts/ui_e2e.mjs --only voices` against an isolated fake-worker SonicForge instance (48 checks; 1280px and 320px, Japanese and English, light and dark). Synthetic fixture checks included keyboard selection, cancel/escape without deletion, a simulated per-voice API failure followed by retry, actual persistence of deletion, and retention of the unselected voice.
- NOT TESTED: signed release, production, embedded Host, and real speech engines. No production data was used or changed.

## v0.6.2 installed managed-state recovery acceptance (2026-09-05)

- Release PR #34 passed manual batched validation run `33955427519` at exact head
  `b062bf7b8dc0838f44def5c29d638d05f6598b6f` and merged as
  `d31db271bd62acb8a352ebba2fa118243695ebcb`. The `v0.6.2` tag targets that
  merge and tag-triggered run `33955611063` passed.
- The published linux-x86_64 artifact is 30,170,000 bytes with SHA-256
  `01a06a18563cf02e83f308616759a8e3e74897dfb0346462115e29cdf0c64ee6`.
  The publisher signature and signed feature/version/platform/architecture
  context passed before publication and again after a clean GitHub download;
  the downloaded SHA-256 sidecar matched. A one-byte artifact append was
  rejected by the verifier, and the extracted frozen executable passed
  read-only `doctor` with both embedded manifests reporting `0.6.2`.
- ControlDeck's generic Feature updater switched the installed service from
  0.6.1 to 0.6.2. The effective `current` target and running `ExecStart` both
  resolved to the 0.6.2 version directory. After restarting ControlDeck, both
  ControlDeck and `cdapp-feature-sonic-forge.service` were active; Feature
  status was managed/enabled/healthy at 0.6.2 and SonicForge reported core,
  Speech Essentials, GPT-SoVITS, Game Audio and Music as `ok`.
- The managed SQLite database passed `integrity_check` after the update and
  retained 127 jobs, 62 assets, 2 voices, 10 meeting sessions and 12 meeting
  segments. Exactly one legacy-import marker and one pre-import backup remained,
  showing that the 0.6.2 restart did not repeat the import. All five setup
  components reported `available` through the installed API.
- The oldest recovered asset
  `asset:0842d874-0479-48e4-8f47-bd7fb3e8720d` was fetched again through the
  installed API. It is a 4.320 s, 24 kHz, 16-bit mono WAV, 207,404 bytes; its
  SHA-256 `9a79ae5b58dbf3d0f53c5c7285563376779fc54897799a63bf05c75cc8008389`
  matched the stored value.
- A real installed Google Chrome run at 390 x 800 CSS pixels in Japanese and
  English showed five available setup rows with zero setup buttons, 127 activity
  rows, 62 asset cards and the two recovered voices, with no horizontal overflow.
  The only console error was the existing `/favicon.ico` HTTP 404; no page
  exception occurred. With setup/job/asset API URLs blocked, a fresh load showed
  five unavailable rows, zero setup buttons, explicit errors and no false empty
  history. Unblocking recovered 62/127 items; blocking again retained those items
  and the five available setup states while displaying refresh errors. An
  authenticated parent-ControlDeck iframe run remains NOT TESTED.

## Managed-state recovery and truthful loading UI (2026-09-05)

- PR #33 passed batched validation run `33955252609` at exact head
  `4b6d1f1669513f1c91939ede357dab53c42b9b7b` and merged as
  `7e6f01b7c9e3cebdcc5e8f650ff05ba036fedeee`. A focused post-merge run passed
  all 30 legacy-migration/core tests. Release metadata was set to `0.6.2`;
  signed-bundle publication and installed acceptance were NOT TESTED at that
  release-candidate stage.
- The installed 0.6.1 backend was healthy and reported all five setup components as
  available while its API still held 77 jobs and 45 assets. The reported apparent
  loss was a UI-state defect: initial/failed API reads used the same empty values as
  an authoritative zero-result response, and an unavailable setup response rendered
  every component as needing setup.
- A separate pre-Feature data root, `/data1tb/ControlDeck/data/sonicforge`, still held
  50 jobs, 17 assets, 2 voices, 8 meeting sessions and 9 meeting segments. A staged
  rehearsal imported these without ID collisions, retained the five current setup
  records, reached 127 jobs / 62 assets / 2 voices / 10 meetings / 12 segments, passed
  SQLite `integrity_check`, and made an idempotent second run with no changes.
- The same verified migration was applied to the installed managed data after stopping
  the service. It copied 18 referenced files, created a 278,528-byte pre-import DB
  backup, retained the old root unchanged and restored the service to healthy. The
  oldest restored asset was fetched through the installed content API as a 24 kHz,
  16-bit mono WAV; its SHA-256 was
  `9a79ae5b58dbf3d0f53c5c7285563376779fc54897799a63bf05c75cc8008389`, matching its
  database record.
- The candidate UI now distinguishes loading, failed refresh and authoritative empty
  state. A real headless Chrome run at 390 px in Japanese and English forced setup,
  job and asset endpoints to HTTP 503. It displayed unavailable/error copy with no
  setup buttons and no false empty-history message, recovered to five available setup
  components, 127 job rows and 62 asset cards, then retained those rows/cards through
  another forced failure. Both locales had zero document/body horizontal overflow and
  no page exception. Authenticated parent-ControlDeck iframe acceptance is NOT TESTED.
- Focused migration/core tests passed 30 tests. Full `./sf.sh test` passed 138 tests
  with the existing Starlette/httpx deprecation and subprocess event-loop cleanup
  warnings.

## v0.6.1 installed acceptance (2026-09-05)

- PR #30 passed batched validation run `33951884076` at exact head
  `ea41b2d1704887b785da0ab29ad136d8bc4a7605` and merged as
  `5fa1204d5f8d0d60bd26d6ad5e2c0ad544562c67`. The v0.6.1 tag targets that
  merge and tag-triggered run `33951948913` passed. The final published artifact
  is 30,149,321 bytes with SHA-256
  `70df162c7cf48a31fc19011a8d1a66ec5ed33fed9093dd232bfe37954ceda0f0`;
  a fresh GitHub download passed both publisher-signature/context verification
  and its SHA-256 sidecar.
- ControlDeck's generic Feature updater switched SonicForge from 0.6.0 to 0.6.1.
  The effective `current` target and running process both resolved to the 0.6.1
  version directory. ControlDeck and `cdapp-feature-sonic-forge.service` remained
  active after a ControlDeck restart; SonicForge health was `healthy` with core,
  Speech Essentials, GPT-SoVITS, Game Audio and Music all `ok`.
- With the persisted preference set to GPT-SoVITS and request routing omitted,
  job `job:605a3264-446f-4fb8-bbba-16bed0f73d6f` produced
  `asset:4ea25653-6c67-4167-9eae-1fe4915d7d75`: a 4.680 s, 32 kHz, mono WAV,
  299,564 bytes, SHA-256
  `fac3f3201fae5a0a5f96aaa6653a94ae5023803739a54397c1411d2d017fb7f8`.
  Provenance identifies `tts.gpt-sovits`, clone mode and the selected reference
  voice. Semantic listening was `not_checked`.
- After switching and persisting Qwen3-TTS, another routing-omitted request
  (`job:866e2652-c0c0-41a9-af46-8959cbb05f5c`) produced
  `asset:4df88337-8c2e-4189-9a9f-b56ec96b25a7`: a 6.160 s, 24 kHz, mono WAV,
  295,724 bytes, SHA-256
  `f898487505e2e54839e72516e6ef2a5e68ae0643c136b9b4f4ef0456664537df`.
  Provenance identifies `tts.qwen3`; semantic listening was `not_checked`.
- The installed 0.6.1 UI passed a real headless Chrome check at 485 CSS pixels in
  Japanese and English. GPT-SoVITS showed reference-sample/voice-clone controls,
  hid Qwen style controls and listed the registered clone; Qwen restored its
  built-in Voice and style controls. Settings listed custom local audio,
  `あみたろ（ITA・よふかし）` and `ずんだもん`; no checked page/API errors or
  horizontal overflow occurred. A missing-consent production install request was
  rejected with HTTP 400. No third-party terms were accepted and neither catalog
  sample was installed during acceptance. The temporary rights-confirmed reference
  voice was deleted and the final saved preference is Qwen3-TTS.
- A fresh Host health observation before and after ControlDeck restart reported
  the navigation, embedded workspace (`mobile: embedded`) and Settings
  contributions as available. An authenticated parent-ControlDeck 320 px iframe
  browser run remains NOT TESTED because no reusable authenticated browser session
  was available; the direct installed Add-on browser path above was tested.

## GPT-SoVITS sample selection merge and 0.6.1 release candidate (2026-09-05)

- PR #29 was accepted at exact head
  `2771c5eb45269d7d8c06bc6a4dd7e0b582e0544d`: local `./sf.sh test` passed 134
  tests and batched validation run `33951668235` passed. It merged as
  `82f38d4c61b973756baff4684156f9db29982981` with no review findings or merge
  conflict.
- A fresh post-merge `main` run of `./sf.sh test` passed the same 134 tests. The
  two warnings were the existing Starlette/httpx deprecation and subprocess
  transport cleanup warning.
- Release metadata is set to `0.6.1`. The actual 30,150,025-byte Linux x86_64
  candidate bundle has SHA-256
  `55dd60ed9089fca362dd4e7ab4706749562100cb7c4712e0d2d12ca83c3af191`.
  The repository-external production publisher key signed it and
  `verify_release.py` accepted its identity and context; same-name artifact
  tampering, signed-manifest tampering and a wrong feature id were rejected.
  The focused release suite passed 7 tests. Its packaged binary passed read-only
  `doctor`, clean test-mode Speech Essentials provisioning, served version 0.6.1
  as healthy, and listed both sample catalog entries. Publication, installation
  into ControlDeck, installed-browser checks and installed-runtime GPT-SoVITS
  inference remain NOT TESTED at this release-candidate stage.

## GPT-SoVITS sample selection and engine-specific UI candidate (2026-09-05)

- The GPT-SoVITS Studio surface now exposes reference samples for zero-shot voice
  cloning instead of Qwen speaker/style controls. Switching back to Qwen restores its
  saved/logical voices, Voice Design entry and style controls. A real headless Chrome
  run at a 485 CSS-pixel document width checked both states in Japanese and English:
  GPT displayed the selected `ずんだもん` sample and hid Qwen style controls; Qwen
  restored `Voice` / `ボイス` and its style controls. There were no page exceptions,
  visible API errors or horizontal overflow; the only 404 was Chrome's unsolicited
  `/favicon.ico` request.
- Settings lists a custom local sample, `あみたろ（ITA・よふかし）`, and
  `ずんだもん`. Amitaro remains a local-file import because its publisher forbids
  tools from hotlinking voice files; the UI links the official corpus and terms and
  pre-fills the exact reference transcript. The Zundamon option uses the official
  `zunzun999/zundamon-speech-webui` reference at commit
  `cf5104f20781e3e81be499cd0c872b9801be1c51`, SHA-256
  `b41e3f0d539c2c294fdbf03349b8b07127bad9576e52936d45c190c7eec07b02`.
- A real source-service install rejected missing terms consent, then downloaded the
  pinned 1,999,242-byte Zundamon WAV, normalized its 6.942 s / 96 kHz mono source to
  SonicForge's 48 kHz mono voice storage, registered it and persisted it as the
  selected GPT-SoVITS reference. A routing-unspecified fake-worker TTS job
  `job:73b135dd-417b-4048-9c13-905186454704` then succeeded with that stored default.
  Real GPT-SoVITS inference with the catalog sample remains NOT TESTED until the release
  is installed over the production runtime.
- `./sf.sh test` passed 134 tests. `node --check frontend/app.js`, Python `compileall`
  and `git diff --check` passed. The two existing warnings were the Starlette/httpx
  deprecation and subprocess transport cleanup warning.

## GPT-SoVITS engine selection and R9700 evidence (2026-09-05)

- PR #27 was accepted at exact head
  `605fcca6e611d15a42babe9202ea9159b8213b3d`: local `./sf.sh test` passed 133
  tests, the current ControlDeck Host's nine directly related contract modules
  passed 101 tests, and batched validation run `33949545513` passed. It merged as
  `8d0b5ce7355a61c83a1f8e9e8220b6da448f46c2`.
- A post-merge `main` smoke generated GPT-SoVITS job
  `job:3cefe251-6f3b-47a7-9be5-34463f155317` and persisted
  `asset:f716acec-69fa-418a-9c59-7ab012743b53`: 3.900 s, 32 kHz, mono WAV,
  SHA-256 `479f9f87f98c2805f2ec3f514b74c06c9556f91ad32625e8d702b4015fde6f14`.
  The temporary reference voice was deleted and the saved engine was restored to
  Qwen3-TTS afterward.

- The fixed comparison sentence was generated three times per engine on the R9700
  (`gfx1201`) after stopping the LLM workload. GPT-SoVITS used upstream
  `RVC-Boss/GPT-SoVITS` commit `48b1a0169a28582a8984402f82cf438d3bfa6aca`, the
  `lj1995/GPT-SoVITS` weights at revision
  `336b2ec4e8d4ac74740798dd40af44e74659ecaf`, and bfloat16. Its third run generated
  5.360 s of audio in 1.522 s, for a 3.522 realtime ratio. Peak allocated VRAM was
  1,612,531,200 bytes; 14 `rocm-smi` samples had 99.5% median and 100% maximum GPU
  use. Runs one and two were 9.682 s / 5.360 s / 0.554 and 1.506 s / 5.360 s /
  3.559 respectively.
- Style-Bert-VITS2 2.5.0 was measured in a separate venv with the
  `litagin/style_bert_vits2_jvnv` `jvnv-F1-jp_e160_s14000.safetensors` checkpoint
  at revision `205830ca1d49e666ddfbf2a755f0108e9cade4dd`. The corrected run used
  bfloat16 for both BERT and VITS, including floating-point parameters and buffers,
  and explicitly converted BERT/style inputs to the same dtype as the VITS weights.
  The audit found 329,600,508 bfloat16 BERT elements, 73,250,993 bfloat16 VITS
  elements and no Conv/Linear input-to-weight dtype mismatch. Runs one through three
  were 11.593 s / 4.551 s / 0.393, 10.228 s / 4.598 s / 0.450 and 9.928 s /
  4.505 s / 0.454 (generation / audio / realtime ratio). The selected third run
  allocated a peak 1,070,458,880 bytes of VRAM; 635 `rocm-smi` samples had 100%
  median and maximum GPU use. Its 397,356-byte final WAV is 4.504671 s, 44.1 kHz,
  mono, with SHA-256
  `8fba0ea2b51cbb61a347885e82a4f0ab46c481b1b34f424a59e2cf1d3590e750`.
  The earlier fp32 0.439 result is superseded and is not used for the decision.
- The exact GPT-SoVITS evaluation environment was also re-audited. Its pipeline
  precision and every floating-point parameter/buffer in T2S (77,606,402 elements),
  VITS (99,912,321), BERT (325,545,608), CNHuBERT (94,371,712) and SV (53,588,064)
  were bfloat16. The existing 3.522 realtime-ratio measurement is therefore valid
  and did not require rerunning.
- GPT-SoVITS exceeded both the Qwen3-TTS comparison ratio of 0.56 and the corrected
  Style-Bert-VITS2 ratio of 0.454, so it remains the selected optional engine.
  Style-Bert-VITS2 was not added to the product runtime. GPT-SoVITS now
  has its own atomically provisioned `speech-gpt-sovits-rocm` venv and fixed,
  digest-checked upstream/model preparation. Advanced routing offers
  `tts.qwen3` and `tts.gpt-sovits`; automatic routing remains Qwen3-TTS so a
  built-in voice still works without GPT-SoVITS reference audio.
- Settings now has a separate `gpt-sovits` one-click setup profile. A production
  apply on the R9700 rebuilt only the separate `speech-gpt-sovits-rocm` runtime
  and converged with fingerprint
  `75fd677464a6e73878b90d56f91e7ed603a2d15c073a72dda15394ee998f4ad6` and model
  patch revision 2; the existing `speech-rocm` runtime was not replaced. The
  fixed upstream preparer was also applied to a fresh source archive and changed
  all five targeted `weights_only=False` occurrences on the inference/model-pack
  paths to `weights_only=True`; the three installed
  upstream checkpoint files loaded successfully with that safe mode.
- The selected TTS engine and GPT-SoVITS model are persisted in SonicForge's own
  database and applied when callers omit routing, including localization and live
  pipeline TTS paths. A branch service restart retained the GPT-SoVITS choice.
  A browser-driven switch then persisted GPT-SoVITS, switched back to Qwen3-TTS,
  and both subsequent preference reads returned the selected engine.
- Settings can register a rights-confirmed GPT-SoVITS reference sample from an
  uploaded audio file plus its exact transcript. A real 5.360 s, 32 kHz mono WAV
  was uploaded through the same API as the settings control, saved as a GPT-SoVITS
  clone voice, and used by a routing-unspecified job
  (`job:a40399cb-d9bc-441a-8e75-3c36ec201d5b`). It produced
  `asset:18a3fae5-e913-4307-a871-afe4239a5de9`, a 4.220 s, 32 kHz mono WAV with
  SHA-256 `e0da591f906550ad53d8a2d4c6212907a12005ad088c290d69f6d2394886aa55`.
  The temporary acceptance voice was deleted afterward.
- After the final worker cache/lifecycle change, a fresh GPT-SoVITS job
  (`job:7b599d63-ac30-46db-8003-06059c2a3fd5`) produced
  `asset:08b06d83-47a3-43ee-b8bd-7e40b1af6af0`: 3.460 s, 32 kHz, mono WAV,
  SHA-256 `856057e4d8e9d4356eb0e5b0367aa392c9a4dfc45f6711bf424e805b09911be1`.
  Its provenance reports `tts.gpt-sovits` and model revision
  `336b2ec4e8d4ac74740798dd40af44e74659ecaf`; its temporary sample voice was
  deleted and the saved preference was restored to Qwen3-TTS afterward.
- Switching the saved preference to Qwen3-TTS and again omitting request routing
  produced `asset:87a52258-8dcc-4e5c-8e03-695c980d6c49` from
  `job:53cc41c0-3b48-40e9-90ba-b1f0f5b53098`: 4.160 s, 24 kHz, mono WAV,
  SHA-256 `dc3f998a044a435c3577618638d5a84781a69ec00fa2c336de586fc38ac7b47d`.
- The model-management HTTP path accepted a 2,129,558-byte test ZIP, recorded its
  SHA-256 `b2e8eaa90aa23e190a0a20ea96d5d04d3c0c5d279abe755c27bb7a90ab442263`,
  extracted and activated `gpt-sovits:narrator-ja`, switched back to the built-in
  model, deleted the custom model, and returned only the built-in model afterward.
  The test weights were deliberately not sent to a worker.
- A real SonicForge `speech.tts.synthesize` job through `tts.gpt-sovits`
  (`job:a22eb244-dcf3-41b6-9197-311a74a53871`) succeeded after the final runtime
  rebuild and persisted `asset:589c9060-b0a9-4b24-980c-47b66d36b01c`: 5.360 s,
  32 kHz, mono WAV, SHA-256
  `4ed9f0d3bf5b5d769828670bc61e5fa38a77547c3d7adb4633dab6fa72e00cc4`.
  Switching the same job route back to Qwen3-TTS also succeeded
  (`job:4fba585f-326b-4bbf-bb2e-6a84854b890c`) and persisted a 6.080 s, 24 kHz,
  mono WAV with SHA-256
  `8ebe1d59c9d9adc35c41cbb517824241d2cd7767da23f9cd5216471b5ad77cd4`.
- Full `./sf.sh test`: 133 passed with two warnings (the existing Starlette
  TestClient deprecation and subprocess transport cleanup warning).
- A real headless Chrome check of the branch service exercised the visible Studio
  engine selector and Settings in Japanese and English. It displayed the separate
  GPT-SoVITS setup component, model ZIP control and sample-audio form, and showed
  `Qwen3-TTS` and `GPT-SoVITS` in the Studio selector. The 500 CSS-pixel mobile
  viewport had a 485-pixel document width, so there was no horizontal overflow.
  Authenticated embedded ControlDeck browser acceptance is NOT TESTED.

## Automatic Speech Essentials Feature provisioning

- The v0.1.2 source follows MediaForge's generic Release Bundle lifecycle: `control-deck-feature.json` declares `provision_args: ["provision"]` instead of running the read-only `doctor` command as provisioning. The existing SonicForge `provision` command defaults to `speech-essentials`; Game Audio and Music remain optional and no gated terms are accepted implicitly.
- ControlDeck's unchanged generic provider runs provision and doctor against managed persistent feature data before switching/starting the staged version, then registers the Add-on only after service health passes. Existing provider tests confirm provision-before-smoke, failed-provision no-switch, failed-health rollback/Add-on restoration and SonicForge's publisher-signed catalog contract.
- Local v0.1.1 branch suite: 97 passed with the known Starlette TestClient deprecation warning. A real PyInstaller bundle exposed the expected provision/doctor/serve lifecycle; its packaged `provision` command converged Speech Essentials in isolated test-mode feature data, and the packaged service then reported `healthy` with `speech-essentials: ok` while optional packs remained missing. A repository-external disposable Ed25519 key signed that artifact and `verify_release.py` accepted its exact identity, size and digest.
- The embedded workspace and settings entry documents now inline their CSS and JavaScript, following MediaForge's self-contained initial-document pattern for ControlDeck's opaque sandbox. An authenticated real Chrome run through the live Host loaded the branch service at both 1280x800 and 320x700, displayed the desktop and mobile navigation respectively, and returned 200 for the initial frame, Bridge-authorized API calls and WebSocket connection. No page or console errors occurred; the only aborted requests were the Host's expected effective-Add-on event stream during navigation. The temporary test Add-on registration, user and service were removed and the installed v0.1.0 registration was restored afterward.
- v0.1.1 was published from merge commit `c4c1f887781da997f18f5012a56b2296f5fe3540`; a fresh download passed SHA-256 and publisher-signature verification. The first live ControlDeck Add-on update correctly retained healthy v0.1.0 but rejected v0.1.1 during provisioning: the frozen launcher was incorrectly used as `python -m venv` and reported `invalid choice: 'venv'`. v0.1.2 follows MediaForge's packaging precedent by resolving the host `python3` executable solely to build SonicForge's own isolated worker venv.
- The v0.1.2 branch suite passed 99 tests. A real frozen v0.1.2 candidate then completed production-mode Speech Essentials provisioning into ControlDeck's managed Feature data: it built the independent ROCm worker venv, installed all five pinned speech model snapshots, and converged 17 GiB of managed state. Its packaged read-only doctor passed and the packaged service reported `healthy` with `speech-essentials: ok`; Game Audio and Music remained missing as intended.
- PR #10 merged as `12b3c5acab2e4f9e0757991dbe70ff2b20b68492`. The exact merged v0.1.2 artifact is 30,001,260 bytes with SHA-256 `27458dc45398bca58ebc38fa4653a228265762f513dec2a2fd354853475c34f5`; the trusted publisher signature verified before publication and a fresh GitHub release download passed its published SHA-256 file. The live generic ControlDeck Add-on update job `654f86ecd846` succeeded from v0.1.0 to v0.1.2 with `enabled=true` and `health=healthy`; `current`, the generated systemd unit and the effective Add-on manifest all resolve to v0.1.2.
- Final authenticated real-Chrome acceptance through the live ControlDeck route `/x/sonic-forge/workspace` passed at 1280x800 and 320x700. Both rendered one SonicForge iframe, the expected desktop/mobile navigation, `serviceState=available`, and no Speech Essentials setup gate. Both initial frame requests returned 200; no external CSS/JavaScript requests, unexpected failed requests, page errors or console errors occurred. The temporary administrator was removed after its sessions were revoked; audit and Feature-job evidence were preserved.

## v0.2.0 workspace UI rebuild

- The v0.2.0 branch suite passed 101 tests. The workspace was driven headlessly through
  the Chrome DevTools Protocol across every mode, task and view, at 1440px and 390px, in
  light and dark, in Japanese and English, with **zero JavaScript exceptions**. Speech,
  SFX, a localization batch and a typed pipeline were executed end to end against a live
  service, and each produced a playable asset through the new result and library surfaces.
- Three defects were found by that run and fixed before release: `applyLocale()` replaced
  the `textContent` of labels that wrap a control and so destroyed the control (the voice
  select rendered empty); assets were rendered before their jobs were known, so fresh
  items displayed a raw asset ID; and `capabilities.py` reported a hardcoded service
  version of `0.1.0`.
- PR #12 merged as `379af838247275c0c5d31acc52c76ddc1d9d9285`. The v0.2.0 artifact is
  30,040,407 bytes with SHA-256
  `d51834272a66c5f1fd4de33f2cb195787eb6127d7c16d456304384dd4be9be8c`. Before publication
  the frozen bundle was served directly and confirmed to emit the rebuilt shell
  (`mode-simple`/`mode-advanced`, `shell-nav`, the `data-adv-template` fragments, the
  inlined localization module), to report `service.version = 0.2.0`, to expose all nine
  delivery profiles, and to serve `/settings/` as the same document with
  `data-start-view="settings"` and `<base href="../">`. `verify_release.py` accepted the
  detached publisher signature against the exact Ed25519 key in ControlDeck's trusted
  catalog (`g4c486WbOPjVYuwtkMLxqriGlolip0Tfen2E262+PC0=`).
- The live generic ControlDeck Add-on update succeeded from v0.1.2 to v0.2.0 with
  `enabled=true`, `health=healthy` and an empty error. `current` resolves to
  `versions/0.2.0`, the running service is the v0.2.0 binary, `/health` reports `healthy`
  with `speech-essentials: ok` while Game Audio and Music remain missing as intended, and
  the effective Add-on manifest is v0.2.0 and passes `deck.sh ext lint`. The 17 GiB of
  managed Speech Essentials state carried over without re-provisioning.
- Authenticated real-browser acceptance through the live ControlDeck route
  `/x/sonic-forge/workspace` is **NOT TESTED** for v0.2.0. The unauthenticated
  `/addon-frame/sonic-forge/` proxy correctly returns 401, and the operator elected to
  perform the logged-in check rather than issue a session. The Host-proxied path itself
  (proxy root derivation, Bridge session nonce header, credentialed API calls and the
  WebSocket subprotocol) is unchanged from the accepted v0.1.2 code and is covered by the
  frontend transport tests, but that is reasoning rather than executed evidence.

## v0.3.0 web capture, gated provisioning and the meeting minutes flow

- Transcription, voice-clone reference audio and typed pipeline audio inputs no longer go
  through ControlDeck's Host file picker. That picker cannot reach a microphone and is not
  the picker a phone user expects; the earlier build failed with `picker_canceled`. Each of
  those inputs is now the same component: **record in the browser** (`MediaRecorder`, opus
  in WebM with an mp4 fallback because iOS has no opus) or **pick a file** with the plain
  web input, uploaded to a new `POST /addon/v1/uploads`.
- `backend/sonicforge/uploads.py` stores every upload under a server-generated UUID name,
  caps it at 200 MiB while streaming, and normalises it with ffmpeg to 48 kHz mono
  `pcm_s16le` WAV so the workers, which read plain waveforms, can consume browser
  containers. `resolve()` matches `^upload:[0-9a-f]{32}$` and requires containment under
  the uploads directory. An unreadable file returns one fixed sentence; the ffmpeg detail
  goes to the log only, so no internal filesystem path reaches the API.
- Voice-clone reference audio is transcribed automatically by the existing ASR route, so
  the operator no longer has to type the reference text by hand. QwenTTS voice clone,
  voice design and per-request speaker customisation are now reachable from the 音声 task
  in both Simple and Advanced.
- 会議 transcribes while it records and asks the LLM for the 議事録 at the end, with a
  JA/EN simultaneous-translation toggle in the same tab.
- Game Audio provisioning failed with an unhandled `GatedRepoError` 401 on
  `stabilityai/stable-audio-3-small-sfx`, which is `gated: auto` on Hugging Face. Two
  causes were confirmed by reproducing the failure with the provisioned speech venv: no
  Hugging Face token existed anywhere on the host, and the in-app licence checkbox only
  records local acknowledgement. Setup now injects a stored token as `HF_TOKEN` /
  `HUGGING_FACE_HUB_TOKEN` and rewrites the gated failure into an instruction naming the
  model page. `GET`/`PUT /addon/v1/setup/credentials` store that token write-only at mode
  0600; it is never returned by the API and never logged.
- `error_message` now keeps the **tail** of the failure (`str(exc)[-1200:]`). The previous
  head truncation discarded the root cause, because `_run_process` already returns only
  the last 2000 characters of stderr — that is why the reported traceback was unusable.
- Music is executed evidence, not just installed. Provisioning job
  `39a152c6-36ee-4bdf-b014-d41e00995bd2` converged `music-rocm` with ACE-Step 1.5 and both
  `acestep-v15-turbo` and `acestep-5Hz-lm-0.6B`, `music.generate` reports `available`, and
  a live `music.generate` produced a 30 s 48 kHz stereo WAV measuring -19.6 dB mean and
  -1.0 dB peak, so it is real audio rather than silence.
- `python-multipart` is now a runtime dependency, because the upload route takes a
  multipart body. The PyInstaller bundle must include it.
- Two defects were found by driving the branch build in a real headless Chrome and fixed
  before release. `setMode()` did not redraw the 作るもの pull-down, so switching to 詳細
  left the simple four in the list and ローカライズ and 会議 were unreachable until a
  reload — the exact requirement that Advanced reach every feature. And 会議 defaulted its
  minutes checkbox to off, although producing the minutes at the end is the point of that
  screen; it now defaults to on. A test now pins the redraw.
- The release sweep drove the branch service at 1440x1000 and 390x844, in Japanese and
  English, through both modes, all six 作るもの and every view: **zero JavaScript
  exceptions, zero console errors and no horizontal overflow anywhere**. Browser file
  selection produced an upload and a finished ASR job, and the voice-clone dialog filled
  its reference transcript automatically from that job's text.
- The same two header changes were applied to MediaForge: the media switch moved into the
  header immediately left of 詳細 as a single compact pull-down, and the in-page duplicate
  of the title is hidden whenever the Host chrome already shows it. MediaForge's 761 tests
  pass.

## v0.4.0 host microphone capture, the one-row header and named models

- Recording never worked inside ControlDeck, and the message told the user to grant a
  permission that could not help. The add-on frame is sandboxed without
  `allow-same-origin`, so it runs on an opaque origin. A real-browser matrix settled it:

  | iframe | getUserMedia |
  | --- | --- |
  | sandbox, no `allow` (what shipped) | `SecurityError: Invalid security origin` |
  | sandbox, `allow="microphone *"` | `SecurityError: Invalid security origin` |
  | sandbox + `allow-same-origin` | OK |
  | no sandbox, `allow="microphone"` | OK |

  Adding `allow="microphone"` cannot work, because a permission is bound to an origin and
  an opaque origin cannot hold one. Granting `allow-same-origin` would work and would hand
  the add-on ControlDeck's own origin, which is the isolation the Bridge exists to keep.
- So ControlDeck grew an `audio.capture` capability with `host.audio.record.start` /
  `host.audio.record.stop`. The host opens the microphone itself and streams 16 kHz mono
  `pcm_s16le` to the frame as `audio.frame` events; it says 🎤 録音中 while it does, and
  closes the stream when the view goes away. SonicForge's record button turns those frames
  into a WAV and the meeting sends them straight down its socket. Outside ControlDeck the
  old `MediaRecorder` path is unchanged. ControlDeck's 819 backend tests give the same
  result before and after (6 pre-existing failures, unrelated).
- The header is one row. ControlDeck no longer prints the add-on's name above a frame that
  already shows it — that header now appears only when there is something to report
  (recording, busy, unhealthy) — and its top row names the current app instead of leaving
  its middle empty on a phone. SonicForge's task switch became the current task's icon in
  a fixed 56px pill: six task names could not share a phone row, so the longest was being
  cut to 「ロー…」. It is still a native `select`, so the option list is the phone's own
  picker and the label still reaches a screen reader.
- The pipeline is in Simple as well. Only the per-stage knobs, the start/stop range and
  the delivery options stay in 詳細, so Simple runs a preset on its recommended defaults.
  A voice chat preset was added: speak → transcribe → ControlDeck AI → speak, delivered as
  audio, with a conversational instruction already filled in.
- The pipeline's free-text AI instruction had never reached the model. The UI sent
  `parameters.instruction` and the runtime reads `system_prompt`, so translate and
  summarize silently ran on their defaults. Fixed, with a test.
- Model selection existed but could not be used: `routing.model` has always reached the
  workers, yet the only way to set it was to type a Hugging Face repository id from memory
  into a free-text box. `GET /addon/v1/models` now derives the selectable models per task
  from the same pinned constants the provisioner uses, and 詳細 offers them by name. On the
  live service, `openai/whisper-large-v3-turbo` transcribed correctly and a deliberately
  bogus id failed with `is not a valid model identifier`, so the override is real.
- 会議 is in Simple, and job failures no longer reach the studio as raw codes such as
  `terms_required:stability-ai-community-license`.
- Authenticated real-browser acceptance of the microphone through the live ControlDeck is
  **NOT TESTED**; it needs a logged-in session. Everything else here was driven in a real
  headless Chrome.

## v0.4.1 silence is not speech, chat takes typed text, Echo-shaped transcript

- Whisper never returns nothing. Handed silence or room tone it reaches for the phrases
  that end its training clips, which is why the operator saw "Thank you" with nobody
  talking. There was no gate of any kind in front of it: `split_on_long_silence` only ran
  for `language=auto`, and its threshold is relative to the clip's own peak, so a clip of
  pure noise still yields "speech" windows.
- Counting phrases is a losing game — this machine's room tone produced 「ごめん」, which no
  published hallucination list contains. The check is on the audio instead: speech peaks
  and noise does not, so a clip that never gets loud (`peak < 0.02`) or is uniformly tiny
  (`rms < 0.002`) has nobody speaking in it and returns empty **without loading the
  model**. Known captions are still dropped as a second layer when the audio is merely
  quiet, and `condition_on_prev_tokens=False` stops one invented phrase from becoming a
  page of them. An unsupported generate kwarg falls back rather than failing the job.
- Measured with the provisioned speech venv and the real models:

  | input | before | after |
  | --- | --- | --- |
  | 5 s digital silence | (invented) | `''` |
  | 5 s room tone | `ごめん` | `''` |
  | real Japanese speech | 今日の会議は10時から始めます | 今日の会議は10時から始めます |

- The voice chat preset refused typed text: its first stage transcribes and text cannot
  feed it (`text cannot feed speech.asr`). Chat should work whether you speak or type, so
  a stage the input cannot feed is skipped — the flow greys it out and the request starts
  where the types line up. Verified in a browser at 390 px and against `/pipelines/compile`
  (`start_index: 1`, `stage_ids: ["reply", "tts"]`).
- The meeting transcript now reads like KasaneCore's Echo: one utterance per card, with
  language, clock and state above the text and the translation italic beneath. A segment
  still being transcribed keeps its card and says so rather than collapsing. The list
  follows the newest line only when the reader is already at the bottom, so scrolling back
  through a long meeting is not yanked forward.

## v0.5.0 a conversation that keeps its models, and a meeting that stops reloading them

- `sonic-live/2` was written and never connected: `create_live_v2_router` appeared in no
  `include_router`, so `/addon/v2/live/ws` returned 404 and the only way to hold a
  conversation was the pipeline REST route, which loads and discards ASR and TTS on every
  single turn. That is the delay the operator was describing.
- Wiring it up exposed a real defect in its teardown. A disconnect cancels the session
  coroutine, and the cleanup was awaited unshielded, so it could be dropped partway and
  leave the resident ASR/TTS subprocesses alive after the session that owned them had
  gone. The release now runs shielded and finishes even when the session is cancelled.
  The test proves the residency claim: two turns on one socket leave
  `asr.process_starts` at 1 while `requests` goes to 2.
- A 会話 task in the studio drives that session. Press and hold to talk; the reply streams
  back as text and is spoken as it is generated. Audio arrives as PCM inside `AudioFrame`s,
  so it is reassembled per chunk before playing, and chunks are queued so the words cannot
  overtake each other. Blocked autoplay is reported rather than swallowed.
- **The meeting was doing the opposite of what it should.** With translation on, each
  segment called `release_llm_hold(stop_runtime=True)`, ran ASR, then `evict("asr")` before
  translating - rebuilding both models every few seconds. Whether they can coexist is the
  Broker's call, and `LiveWorkerPool._admit` already evicts a peer when admission is
  actually refused, so the meeting no longer pre-empts that decision. It still frees ASR
  once the meeting ends, where the minutes need the room. The test that pinned the old
  swap order was rewritten: it named the behaviour we deliberately removed.
- Segments now appear when they are **queued** rather than only when final, and the same
  card is rewritten in place as the text and its translation arrive, so the screen moves
  while the speaker is still talking. The default segment length is 6 seconds rather than
  20 - that length was almost the entire wait.
- The reading voice was wrong by default. `_default_speaker` only chose the Japanese voice
  when the language was explicitly `ja`, and 自動 is what the control says out of the box,
  so Japanese text was read aloud by the English male voice. The script on the page settles
  it. English keeps Ryan: Qwen3-TTS' built-in catalog has no native English female voice,
  and an accented one is a worse trade than a native male one.
- The settings button sits at the right edge while the task and mode controls stay left.

## v0.5.1 noise is told from speech by its shape, not its level

- The silence gate still let "Thank you" through on a real phone. Level alone cannot
  decide it: automatic gain lifts a device's own noise floor until a quiet room measures
  louder than a politely recorded voice, so the v0.4.1 thresholds (`peak < 0.02`,
  `rms < 0.002`) were cleared comfortably by ordinary room tone off a handset.
- What separates them is shape. Speech is syllables — it starts, stops and pauses, so its
  frame energies span a wide range; room tone, fan noise and hum sit flat. Measured as the
  p90/p10 ratio of 20 ms frame loudness, the two do not overlap at all:

  | source | peak | p90/p10 | verdict |
  | --- | --- | --- | --- |
  | digital silence | 0.000 | 0.00 | no speech |
  | room tone | 0.003 | 1.07 | no speech |
  | loud noise (handset-like) | 0.050 | 1.07 | no speech |
  | 120 Hz hum | 0.019 | 1.04 | no speech |
  | real Japanese speech | 0.291 | **663.97** | speech |

  The threshold is 3.0, so there is more than two orders of magnitude of headroom.
  Confirmed against the real model: loud noise and hum return nothing, and the Japanese
  sentence still transcribes.
- The meeting read in the wrong order. The name and segment length are touched once before
  starting, so putting them above the transcript meant scrolling past them to read what was
  just said. The transcript now leads.
- Conversation turn-taking: one press starts listening, the end of speech is found in the
  audio and commits the turn, and the session listens again once the reply has **finished
  playing** — not when it is generated, or it would hear itself. Pressing again stops. The
  microphone stays open across turns because reopening it costs a host round trip every
  exchange.
- The 会話 task was still showing the generation form, so a conversation came with a 作る
  button, an empty-prompt error and a list of recent generations. Tasks that own their
  screen now hide it, as ローカライズ and 会議 already did.

## Live mobile registry reachability repair

- The live Host still stored the pre-release managed Add-on manifest with `workspace.mobile: companion`, even though repository and public v0.1.0 manifests declare `embedded`. The effective API therefore returned `companion`; authenticated Chrome 320x720 reached `More -> Audio` but rendered the status-only companion with zero workspace iframes.
- Re-registering the current v0.1.0 `addon.json` through the authenticated generic Add-on API atomically refreshed the managed manifest while preserving enabled state, capability grants and healthy service state. The stored manifest remains mode 0600 and now reports `mobile: embedded` / `availability: available`.
- After a ControlDeck restart, authenticated Chrome 320x720 repeated `More -> Audio`, rendered one SonicForge workspace iframe and exposed its `Studio / Library / Jobs / More` navigation. Document/body width remained 320 and failed requests, HTTP errors and console errors were all zero.
- This was stale live registry state rather than a source or release-bundle code defect. Acceptance now compares the live effective contribution with the exact manifest and repeats the mobile route after Host restart.

## Embedded UI repair merge acceptance

- Generic ControlDeck PR #242 merged as `864eeaef892c7ea21a1cf5121623feadc68a5a54`.
- SonicForge PR #3 merged as `ded89ea84d4c866a3ba8fb6516e09239ca70af6c` after the dependency merge and a fresh 95-test SonicForge rerun.
- The post-merge `origin/main` smoke `tests/test_core.py::test_embedded_frontend_routes` passed. The pre-merge exact-head real Chrome evidence remains the authenticated workspace/API/mutation/WebSocket run recorded below; no code changed between that accepted PR head and its merge commit.
- The merged generic Host repair was then integrated into the active local ControlDeck checkout without discarding its parallel commits or unrelated `frontend/tsconfig.tsbuildinfo` change. After restarting `control-deck-web.service`, authenticated Chrome repeated the workspace GET, temporary voice POST/DELETE cleanup and event WebSocket against the live `127.0.0.1:8765` service with zero failed responses, CORS errors or console errors.

## Mobile full-workspace release candidate

- The `workspace` contribution now declares `mobile: embedded` instead of the status-only companion, so phone users receive the real SonicForge workspace.
- At 320x720 the embedded UI uses `Studio / Library / Jobs / More`, keeps Voices and Runtime under More, provides 48 px bottom-navigation targets, reserves Host/device safe areas, prevents iOS input zoom and keeps exactly one workspace view visible.
- Authenticated Chrome against isolated ControlDeck `127.0.0.1:18766` and exact branch SonicForge `127.0.0.1:19140` passed Japanese/English switching, Jobs/More/Runtime navigation, authoritative API reconnect and the event WebSocket with document/body `scrollWidth == 320` and zero failed responses, CORS errors or console errors. Desktop embedded regression also passed GET, temporary voice POST/DELETE cleanup and WebSocket with zero browser errors.
- The branch-wide lightweight suite remains 95 passed with only the known Starlette TestClient deprecation warning.

## v0.1.0 signed release and ControlDeck distribution

- SonicForge PR #6 merged the mobile workspace as `62532efbabc02463bad1163af6eb0c5a76c9dc3a`; the exact merged head was tagged and published as [v0.1.0](https://github.com/souten-yd/ControlDeckSonicForge/releases/tag/v0.1.0).
- The Linux x86_64 artifact is 29,970,963 bytes with SHA-256 `da4a50ffa317fc1bda3ed87a95032a50a83e61470b5e49f1354d87ca7f0efd48`. A repository-external Ed25519 publisher key signed the canonical manifest; a fresh download independently passed signature, adjacent checksum, GitHub digest and artifact digest verification, packaged `doctor`, and the release-focused 5-test suite.
- The public bundle passed generic ControlDeck fresh install/enable/uninstall in isolated data. Before Speech Essentials setup, generic ControlDeck PR #243 preserves only setup-safe UI surfaces so the full mobile workspace remains reachable while execution surfaces stay unavailable.
- ControlDeck PR #244 admitted the release to the trusted catalog without a per-release digest pin or SonicForge-specific Host path. After merge and live Host restart, the feature API returned `available=true` / `not-installed`, and authenticated Settings at 320x720 and 1280x800 displayed the verified bundle candidate with zero horizontal overflow, failed responses, HTTP errors or console errors.

## 1. Executive status

The planned v1 implementation is now **feature-complete at the code/contract level** for the requested local-first scope:

- ASR / TTS / voice profiles and clone/reference handling;
- SFX / BGM generation adapters;
- JP/EN localization batch render + partial retry;
- OpenCode/Agent typed pipelines with selectable start/end stages;
- local trusted-network unauthenticated ASR/TTS/SFX/Music;
- low-latency PTT voice chat with persistent ASR/TTS, ControlDeck streaming LLM, progressive TTS chunks and overlapped ordered audio delivery;
- simultaneous translation preset;
- continuous meeting/minutes capture with incremental durable transcript, optional translation and hierarchical summary;
- RAM-first temporary audio spooling with automatic disk fallback;
- game/web/mobile/M5 audio export profiles;
- deterministic `audio.process` pipeline stage;
- ZIP `package` pipeline delivery;
- published M5/edge API contract (`sonic-edge/1`, trusted-LAN live WebSocket and optional ControlDeck Device Relay); device firmware remains outside this repository;
- generic ControlDeck AI/media gateway, device relay, AI residency and rolling long-job credentials on separate ControlDeck PRs/branch;
- Ed25519 signed release tooling and generic Host verifier path.

Setup now prepares the heavyweight assets exposed by the selected pack instead of marking a component available while leaving an avoidable first-use model download. Speech Essentials includes the Qwen CustomVoice/Clone/VoiceDesign and ASR model snapshots, Game Audio includes Small-SFX after terms acceptance, and Music invokes the pinned ACE-Step upstream downloader for its selected DiT/LM checkpoints. Speech Essentials and Music have now been executed successfully on the target R9700. Game Audio remains **NOT TESTED** because its Stability license terms have not been accepted; SonicForge does not accept those terms implicitly.

The ControlDeck embedded workspace blank-screen defect was reproduced in Chromium 151 as missing Host cookies from the opaque sandbox iframe. The generic Host frame-auth repair and SonicForge Bridge-aware API/reconnect repair now pass real embedded-browser validation; direct service behavior remains unchanged.

The remaining promotion work is primarily **local execution/benchmarking and merge validation**, not missing architecture.

## 2. Current implementation matrix

| Area | State | Evidence / note |
|---|---|---|
| Specification / Add-on v2 boundary | COMPLETE | external-service; Host owns generic control plane, Add-on owns domain engines/assets |
| FastAPI core / health / setup | IMPLEMENTED + CLI PARITY + VENV RELOCATION PASS | durable SQLite state, setup profiles, isolated runtimes, staged atomic activation and model-prefetch metadata; `setup plan/apply/repair` use the same orchestration and require explicit known `--accept-term` values; activated console scripts point at the final runtime path |
| Durable Jobs / cancel / restart handling | IMPLEMENTED | local + Host Job projection |
| Host Job credential lifetime | IMPLEMENTED ON SONICFORGE + CONTROLDECK #240 | short-lived bearer remains internal safety TTL; active Job/lease/AI residency renews credentials so 10 minutes is not a processing limit |
| Resource Broker | REAL HOSTED + LIVE + CRASH PASS | hosted and live speech acquired/renewed/released leases; SIGKILL stopped renewal, killed the persistent ASR child and the orphaned lease expired through Host TTL reaping |
| LLM residency hold | IMPLEMENTED ON CONTROLDECK #240 | 120 s TTL + 30 s heartbeat; dead SonicForge stops heartbeat and hold expires |
| Host AI streaming | IMPLEMENTED ON CONTROLDECK #240 | provider-neutral SSE `text.generate`; reasoning/private chunks suppressed |
| Local unauthenticated media API | IMPLEMENTED, REAL JA TTS PASS | trusted-local work remains independent of Host-owned Jobs/Broker credentials; real Japanese Qwen TTS passed without user-facing authentication, while Host-managed executions still acquire Broker leases before GPU work |
| TTS | CUSTOMVOICE/CLONE/DESIGN REAL PASS | real Qwen3-TTS CustomVoice, rights-confirmed Base clone and VoiceDesign all generated assets on the R9700; hosted CustomVoice used Host Job/Broker and direct-local variants required no user-facing auth |
| ASR Japanese | REAL MODEL PASS | Kotoba-Whisper v2 transcribed the generated Japanese fixture through scoped `grant:` + Host Job/Broker in 10.057 s; recognition was usable but rendered “SonicForge” imperfectly |
| ASR multilingual/English | EN/AUTO/MIXED REAL PASS | Whisper large-v3-turbo accurately transcribed explicit `en`, single-language `auto`, and a JA+EN fixture; mixed `auto` re-runs language detection across long-silence segments and preserves continuous timestamps |
| Speech Essentials provisioning | CLEAN ROCM INSTALL PASS | isolated `speech-rocm` runtime activated only after all five model snapshots completed; exact revisions recorded in runtime metadata |
| SFX | TERMS GATE REAL PASS, MODEL NOT TESTED | real setup without acceptance failed `terms_required:stability-ai-community-license` and kept Game Audio `missing`; on 2026-08-26 the user explicitly removed Small-SFX setup/generation from this merge's required scope, so the optional pack remains missing and must be accepted separately after Hugging Face access is configured |
| Japanese SFX conditioning | IMPLEMENTED | ControlDeck LLM may normalize JP intent to English acoustic prompt; both prompts kept in provenance |
| Music/BGM | CLEAN ROCM SETUP + REAL GENERATION PASS | ACE-Step 1.5 pinned source and prepared `acestep-v15-turbo` + `acestep-5Hz-lm-0.6B`; real target generation produced a 10.000 s, 48 kHz stereo WAV without model-cache growth |
| Localization Studio | IMPLEMENTED | JP/EN lines, durable render, `pending/failed/changed/all` retry modes |
| Typed Pipeline | IMPLEMENTED | type checking, `start_at`, `stop_after`, durable execution |
| OpenCode / Agent tools | REAL MCP E2E PASS | `sonic.generate`, detached `sonic.pipeline` and opaque-grant `sonic.pack` completed through the existing ControlDeck Agent MCP; six frozen initial Agent Tools |
| `audio.process` | REAL FFMPEG PIPELINE PASS | fixed-argv ffmpeg trim/duration/gain/loudnorm/resample/channels; real 10 s ACE-Step asset was trimmed to 3.5 s, normalized, converted to 24 kHz mono and persisted with performed-check metadata |
| `package` delivery | REAL PIPELINE + HTTP PASS | canonical audio Asset plus separate ZIP Asset containing `audio/*` and canonical `manifest.json`; provenance, SHA-256 and content route verified |
| Audio delivery profiles | REAL FFMPEG SUBSET PASS | web-mobile MP3, Unity OGG and M5 16 kHz mono WAV were rendered and probed; remaining named profiles retain unit coverage |
| Low-latency PTT WebSocket | REAL TWO-TURN + DURABLE TIMING PASS | no arbitrary 60 s default; optional explicit `max_utterance_seconds` only; real direct-local turns completed with ordered audio; Relay Job persists the six required `ptt.stop`-based latency intervals |
| Persistent ASR/TTS | REAL TWO-TURN REUSE PASS | same session reused real workers; turn 2 completed materially faster without a second avoidable cold load |
| ASR/TTS crash cleanup | REAL SIGKILL PASS | killing only SonicForge terminated the persistent Whisper child immediately, stopped Broker renewal, expired the lease and auto-restarted a healthy service |
| Warm LLM+ASR+TTS coexistence | TARGET CAPACITY MEASURED, SEQUENTIAL FALLBACK PASS | current 27B llama plus speech workers do not fit the 32 GiB target together; simultaneous translation explicitly evicts/releases the prior stage and passed without deadlock/OOM |
| Progressive LLM -> TTS | UNIT OVERLAP + REAL FALLBACK CHUNK OVERLAP PASS | bounded SSE/TTS/audio overlap remains available when admitted; on the 32 GiB fallback, chunk 1 TTS began when chunk 0 playback began, though synthesis remained slower than playback and left a measured gap |
| Simultaneous translation | REAL JA->EN + EN->JA PASS | hosted ASR -> ControlDeck llama -> target TTS passed both directions; current target uses explicit sequential residency release because full overlap exceeds VRAM |
| Meeting / minutes | REAL ASR/TRANSLATION/SUMMARY PASS | real English segments persisted with Japanese translation; final summary contained Summary / Decisions / Action Items / Open Questions |
| Meeting disconnect durability | REAL DISCONNECT + RESTART PASS | three queued Whisper segments finalized after transport loss and remained available from the transcript endpoint after restart |
| RAM-first audio spool | REAL AUTO/SPILL/DISK PASS | 384,000-byte auto spool used `/dev/shm`; a 5 MiB stream crossed the 4 MiB soft limit and migrated intact to disk; explicit disk mode also passed |
| M5/edge binary protocol | MODERN + DEPLOYED COMPATIBILITY IMPLEMENTED | `sonic-edge/1` keeps sequence/sample-clock framing; deployed M5Companion protocol 2 maps `listen.*`, header-less raw PCM, `state` and `speech.*` without firmware changes |
| Existing M5/edge client server API | REAL MODEL SIMULATED-CLIENT PASS, REAL DEVICE NOT CONNECTED | exact CoreS3 protocol-2 frames completed real Whisper-large-v3-turbo -> Qwen TTS turns with paced 16 kHz PCM; physical Wi-Fi/reconnect/playback remains NOT TESTED because the device is absent |
| ControlDeck paired Device Relay | REAL PAIRING/ROTATION/REVOKE/MODEL E2E PASS | one-time code reuse returned 403; relay/device-scoped 8-hour token rotated on reconnect; removing the paired user's relay permission rejected reconnect with HTTP 403; protocol-2 CoreS3 frames completed Whisper -> Host llama -> Qwen TTS through #240 |
| Bilingual/mobile browser UX | REAL DIRECT + FULL EMBEDDED CHROME PASS | direct service rendered required JA/EN labels; the authenticated 320x720 opaque-frame workspace now exposes the full task UI with `Studio / Library / Jobs / More`, 48 px targets, one visible view, zero horizontal overflow and zero failed/CORS/console errors; desktop embedded mutation/WebSocket regression also passed |
| Wake/VAD | CLIENT/OPTIONAL ENHANCEMENT | not required for SonicForge v1 acceptance unless it changes the server contract |
| Full-duplex/AEC/barge-in | PLANNED SERVER ENHANCEMENT | intentionally not a v1 promotion blocker |
| Release signing | PUBLIC v0.1.0 BUILD/VERIFY PASS | repository-external production Ed25519 key, canonical byte-exact manifest, fresh-download signature/checksum/digest verification, packaged `doctor` and release-focused tests passed; disposable-key tamper rejection remains covered |
| ControlDeck signed Release Bundle verifier | LIVE CATALOG + GENERIC INSTALL PASS | #239 verifier/update/rollback evidence remains green; #243 keeps setup UI reachable; #244 trusts the publisher key and exposes the public v0.1.0 candidate on the live Host without a per-release digest pin |
| Current branch-wide lightweight tests | PASS WITH WARNING | current branch: 95 passed; only the known Starlette TestClient deprecation warning remains |
| Batched GitHub CI | NOT RUN | by explicit project policy, run once only after local acceptance is green |

## 3. Voice-chat execution model

Preferred warm path:

```text
live session start
  -> Host LLM residency hold (TTL + heartbeat)
  -> persistent ASR worker + Broker lease
  -> persistent TTS worker + Broker lease when capacity fits

turn
  -> mic PCM (RAM-first spool)
  -> ASR
  -> ControlDeck LLM SSE tokens
  -> stable clause chunker
  -> bounded text queue
  -> TTS chunk 0 -> ordered audio-delivery queue -> immediate WebSocket playback
  -> TTS chunk 1/2/... generated while prior audio is being delivered
  -> next turn reuses warm workers/models

session end
  -> workers stop
  -> leases release
  -> LLM hold release
```

The client-facing streaming sender is intentionally single-owner: JSON chunk events and binary audio frames are serialized by the ordered delivery stage even while LLM intake and TTS synthesis run concurrently.

If the selected GPU cannot safely hold ASR + TTS + LLM together, Broker accounting remains authoritative. SonicForge may explicitly evict one live worker and continue; it must not silently overcommit VRAM.

### Crash invariant

No live residency is permanent:

```text
SonicForge SIGKILL
 -> Linux child parent-death signal terminates persistent worker processes
 -> lease renew loops stop -> Host lease TTL reaps reservation
 -> LLM residency heartbeat stops -> 120 s hold expires
 -> next SonicForge instance starts cleanly
```

`SF受入確認` must prove this on the target machine before merge.

## 4. Long-session credentials

ControlDeck service tokens remain short-lived bearer credentials to limit exposure if leaked. They are **not** user-visible duration limits.

Active work renews a same-scope credential through one of these liveness authorities:

- active Host Job credential refresh;
- active Resource Broker lease credential refresh;
- active AI residency hold heartbeat.

A CPU-only localization/setup/meeting job may therefore run beyond 10 minutes without extending the original bearer indefinitely. Refresh stops when the Job becomes terminal or the owning process dies.

Device Relay credentials do not use a special long-lived policy. They are scoped to one Add-on relay/device, follow the normal ControlDeck maximum 8-hour TTL, and may be rotated on successful reconnect. Basic direct trusted-LAN SonicForge speech does not require a device credential at all.

## 5. RAM / SSD policy

Temporary latency-sensitive audio is ephemeral:

```text
preferred: operator SONICFORGE_SPOOL_DIR
       -> /dev/shm/sonicforge-<uid>
       -> XDG_RUNTIME_DIR
       -> persistent data/tmp/spool fallback
```

Environment controls:

```text
SONICFORGE_SPOOL_MODE=auto|memory|disk
SONICFORGE_SPOOL_DIR=<path>
SONICFORGE_SPOOL_STREAM_MB=<soft per-stream RAM threshold>
SONICFORGE_SPOOL_RAM_RESERVE_MB=<free-space reserve>
```

The thresholds decide **when to spill**, not when to stop recording. Live/meeting/local-ASR temporary input prefers the spool manager. Ordinary large durable generation work may use SonicForge disk temp so Music/SFX jobs do not opportunistically consume large amounts of RAM. Final Assets, Job state and finalized meeting transcript segments remain durable on disk because recovery value is high.

Shared-memory/zero-copy PCM IPC is deliberately deferred until profiling proves tmpfs serialization is a material bottleneck relative to ASR/TTS inference.

## 6. Meeting/minutes behavior

A meeting is not one huge PTT request.

```text
continuous PCM
 -> RAM-first chunk spool
 -> persistent ASR
 -> finalized timestamped segment -> SQLite immediately
 -> optional per-segment translation
 -> repeat without session duration limit
 -> optional bounded hierarchical final summary
```

`chunk_seconds` (default 20, configurable 5-60) is processing granularity only, not a meeting duration limit. A failed ASR chunk is recorded as failed and does not erase earlier segments.

## 7. M5 / edge client paths

SonicForge publishes the server contract only. Existing device firmware/client code is external to this repository and is not a build/merge gate here.

### Direct local

```text
existing edge client -> ws://SonicForge:9140/addon/v1/live/ws
```

Default `trusted-network` permits local/private/Tailscale peers without user-facing auth for basic ASR/TTS/PTT flows.

### Optional ControlDeck voice agent / translation

```text
existing edge client
 -> ControlDeck paired Device Relay
 -> Host mints service identity upstream
 -> SonicForge ASR
 -> ControlDeck LLM
 -> SonicForge TTS
 -> edge client
```

The device never receives an Add-on service token or browser cookie. It may keep only the device-scoped credential required by the optional Host relay path.

## 8. Validation evidence actually executed

Only evidence actually run remains credited.

Current target-machine evidence on 2026-08-26:

```text
SonicForge:
  python -m compileall -q backend worker_packs tests
  pytest -q
  87 passed; 1 warning (TestClient deprecation only)

ControlDeck combined local Host (#239 + #240):
  ./deck.sh test
  815 passed, 1 skipped, 1 warning

ControlDeck affected integration set:
  111 passed
```

Real setup/runtime evidence:

- real `game-audio` setup with an empty acceptance list terminated as `failed` with `terms_required:stability-ai-community-license`; no pack activation or model download occurred and the component remained `missing`;
- clean `speech-rocm` provisioning completed with Qwen CustomVoice, Clone Base, VoiceDesign, Kotoba-Whisper and Whisper Turbo snapshots and recorded their exact revisions;
- idempotent Speech/Music setup repaired stale staging-path venv shebangs without reinstalling; active-path `hf --help` and `accelerate --help` both executed and no managed runtime console script retained a `.staging` shebang;
- first provisioning attempt failed correctly in staging because unpinned PyPI torchaudio was ABI-incompatible with ROCm torch; `torchaudio==2.10.0` now resolves to the ROCm 7.2.1 wheel and the second clean activation passed;
- ControlDeck restarted on the combined Host changes, reported `/api/v1/health` healthy, accepted the SonicForge v2 manifest, enabled all requested capabilities and projected `sonic-forge` into the effective registry;
- real Japanese CustomVoice TTS completed through a ControlDeck Host Job and Resource Broker lease and produced a 4.320 s, 24 kHz, mono PCM WAV;
- real Kotoba-Whisper Japanese ASR consumed that WAV through a scoped `grant:` and completed through a Host Job/Broker lease in 10.057 s;
- the initial direct trusted-network TTS attempt incorrectly required a Host identity for GPU work; after removing that unconditional guard, real Japanese Qwen TTS completed without user-facing authentication as `asset:6df66bb1-32c0-4513-b852-622c10389683`; hosted executions still acquire Broker leases before worker launch;
- real English Qwen TTS produced a 13.040 s, 24 kHz mono WAV and Whisper Turbo returned the intended sentence for both explicit `en` and `auto` requests;
- the first concatenated Japanese/English `auto` run returned only English because one Whisper language decision covered the full clip; long-silence segmentation now re-runs detection per region, and the same fixture returned both JA and EN segments at 0.72–4.28 s and 4.32–16.72 s;
- real Qwen Base voice clone completed from a rights-confirmed scoped `grant:` reference as `asset:f5e6a7f3-f943-4359-a41c-6d16c7139d66`, and real VoiceDesign completed from a textual instruction as `asset:c4f59fbc-4a4f-4654-9b96-478404152d4b`;
- a direct trusted-local two-turn PTT session kept the real ASR/TTS worker processes scoped to one WebSocket: turn 1 completed in 52.266 s and turn 2 in 25.581 s with ordered audio delivery, demonstrating reuse without an avoidable second cold load;
- hosted simultaneous translation passed Japanese to English in 103.238 s (`job:d1c2d282-...`) and English to Japanese in 56.980 s (`job:6e49826c-...`), with accurate transcripts, translated text and target-language audio; the target cannot hold the current approximately 30.2 GiB llama allocation beside the speech workers, so SonicForge now releases each prior residency before the next GPU stage;
- a 660-second hosted Meeting kept the same logical scope while refreshing its short-lived Host credential; the Host Job remained active and completed without operator action;
- real Meeting disconnect testing queued three 5-second Whisper chunks, closed the WebSocket immediately, finalized all three segments, and retained them through service restart; a hosted retry persisted Japanese translation and generated all four required summary sections;
- after a forced parent SIGKILL, Whisper worker PID `1704830` disappeared immediately, service restart counter advanced, health recovered, lease `5a4b3646-cb99-47f4-a7b9-6f686615fd56` stopped renewing and reached `expired`; a crashed LLM residency hold also stopped heartbeat and allowed explicit release after TTL;
- graceful shutdown with an open Meeting WebSocket and resident Whisper worker completed in 164 ms and removed the child; queued/waiting and running cancellation requests both converged to durable `canceled` terminal state;
- RAM spool measurements wrote 384,000 bytes to `/dev/shm` in approximately 0.10 ms, transparently spilled 5 MiB to managed disk in approximately 3.16 ms, and wrote an explicit 384,000-byte disk spool in approximately 0.04 ms with no leftover acceptance files;
- clean `music-rocm` provisioning downloaded the pinned ACE-Step runtime/checkpoints into SonicForge-owned paths and activated fingerprint `09bba6cf5968a62ea1f7f449d93475a6df08563e44d05e2cf31a926495ceb525`;
- the first ACE-Step execution exposed third-party stdout pollution of the worker JSON protocol; redirecting upstream stdout to stderr fixed the boundary, and the retry produced `asset:f3fb4585-0c4c-44ff-974f-99be2bc51192` as a 10.000 s, 48 kHz stereo PCM WAV with unchanged model-cache byte size;
- after routing ACE-Step's writable project cache under SonicForge storage, a second real 10 s generation produced `asset:49ccfbc0-5c65-492c-9688-00dd8015a80e` and did not recreate a source-tree `.cache` directory;
- the real ACE-Step asset then passed the typed `audio.process` stage with trim, gain, loudness normalization, resampling and mono conversion as `asset:8112b814-0cd3-4c2c-894a-d09ef2a371e0`; package delivery produced `asset:a055cbc7-8d13-4e13-a36e-550a1c769c99`, a 155,959-byte ZIP whose SHA-256, provenance, manifest and HTTP content route were verified;
- release acceptance first exposed and fixed two real packaging defects: building with a foreign PyInstaller venv omitted runtime dependencies, and Uvicorn's string import omitted `sonicforge.bootstrap`; the corrected 29,987,441-byte onefile bundle passed `doctor`, served `setup_required`, verified against a disposable Ed25519 publisher key, rejected byte tampering, installed fresh as 0.1.0, updated side-by-side to 0.1.1 and rolled an unhealthy 0.1.2 switch back to healthy 0.1.1 through the generic ControlDeck #239 path;
- real Agent MCP execution completed `sonic.generate` (`job:81c713b8-...`, detached Host Job `f70bd8fa303f`), `sonic.pipeline` (`job:dcabcfa5-...`, detached Host Job `dda2a0410a71`) and `sonic.pack` through opaque `grant:0bc68e65-...`; direct profile exports produced valid web-mobile MP3, Unity OGG and M5 WAV assets;
- headless real Google Chrome at 320x720 rendered Japanese `スタジオ / ボイス / ライブラリ / ランタイム / 音声生成` and English `Studio / Voices / Library / Runtime / Speech` without horizontal overflow; both views reported the service as `available`;
- real execution exposed and fixed Qwen third-party stdout pollution of the JSON worker protocol and the greedy asset-content route shadowing bug.

The existing M5 client remains **NOT TESTED** in this acceptance run: no `303a:1001` USB device, `/dev/ttyACM*` device or active TCP client connection was present. The independent `m5companion-bridge.service` was running, but that is not evidence of a connected physical client.

Source inspection found that the deployed M5Companion 0.3.0 client uses protocol integer `2`, `listen.begin`/`listen.end` controls and header-less PCM rather than `sonic-edge/1`. SonicForge now negotiates that exact wire contract on `/addon/v1/live/ws`: a regression fixture passed the deployed CoreS3 hello and 16 kHz capture rate, accepted periodic `device.state`/`device.telemetry` messages and raw PCM, returned real-time-paced 16 kHz raw speaker bytes bracketed by `speech.begin`/`speech.end`, and persisted a successful durable live Job. The server also honors a different valid capture rate declared by another board.

A real service-level simulated CoreS3 then sent the same 6.0 s Japanese utterance in paced 20 ms raw frames. The direct path completed Whisper-large-v3-turbo ASR and Qwen TTS, returned 6.56 s of non-silent 16 kHz PCM (`mean_volume=-22.4 dB`, `max_volume=-4.2 dB`), and persisted `job:027d0558-...` as succeeded. In a same-socket two-turn run, speech began at 57.01 s cold and 40.32 s on turn two; this proves reuse but is not yet acceptable conversational latency on the current sequential low-VRAM route. A separate local ASR-only run processed the 6.0 s file in 8.38 s and misrecognized some Japanese technical terms. Physical-device behavior remains uncredited until the board reconnects.

The generic ControlDeck #240 Device Relay also passed real HTTP/WebSocket execution. A user-scoped service credential created a one-time pairing; its first connection returned a relay/device-scoped token with an exact 28,800-second TTL, code reuse was rejected with HTTP 403, and token reconnect returned the same device scope with a rotated credential. The relay replaced that device credential with a Host-minted Add-on service identity upstream. Exact M5Companion protocol-2 frames then completed real Whisper -> ControlDeck llama -> Qwen TTS as local `job:34a43e46-...` and Host Job `2ffd7198f8fc`; the bounded spoken response returned 8.16 s of non-silent 16 kHz PCM (`mean_volume=-22.6 dB`, `max_volume=-5.4 dB`). Speech began at 90.98 s and the turn reached idle at 99.15 s. The run exposed and fixed two low-VRAM defects: the streaming path retained ASR residency while requesting Host AI, and its first TTS request could block the bounded LLM queue while the LLM held GPU admission. ASR is now evicted before Host AI; rejected concurrent TTS admission drains the bounded stream, releases AI and retries as an explicitly recorded sequential fallback. An exact-head warm-cache confirmation completed in 47.92 s with speech beginning at 41.77 s; `job:bc694c70-...` records `delivery_overlap=false` and `sequential_fallback=true` on the TTS stage. A subsequent two-sentence fallback run (`job:30c92bb1-...`, Host Job `fce3ef1b1c8b`) began chunk 1 TTS at the same timestamp as first audio playback, proving generation/playback overlap under the target capacity constraint. The 14.24 s of audio occupied a 19.91 s speaking interval, so a 5.67 s synthesis gap remains a known latency limitation.

The exact timing-instrumented Relay run persisted local `job:e72ed662-...` and completed Host Job `b81d6485ab2c`. From `listen.end`, ASR final was 7,614.8 ms, first LLM token 16,768.6 ms, first speakable chunk 17,106.0 ms, first audio 86,105.8 ms and full response completion 116,536.3 ms. Derived intervals were ASR-to-first-token 9,153.8 ms, ASR-to-first-speakable 9,491.2 ms and speakable-to-audio 68,999.8 ms. The external client observed `speech.begin` at 86,163.9 ms, only 58.1 ms after the durable server milestone. It received 22.00 s of non-silent 16 kHz PCM (`mean_volume=-29.3 dB`, `max_volume=-5.0 dB`); the Job records `delivery_overlap=false` and `sequential_fallback=true`, and Host audit shows Broker activation/renew/release plus `ai.stream`/`ai.release`. This proves the measurement path but also confirms current first-audio latency is not conversationally acceptable on the constrained sequential route. A separate disposable-user check paired successfully, removed `workflows.run` from that actor, and proved the still-valid device credential was rejected on reconnect with HTTP 403; the user state was restored and no Host Job remained active. Physical-device relay remains NOT TESTED because the board is absent.

Release signing tests now pass as a five-test focused suite, including direct CLI invocation.

Static upstream/API inspection completed during implementation includes:

- Qwen VoiceDesign official model family uses `Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign`;
- pinned Stable Audio 3 `StableAudioModel.from_pretrained(...).generate(...)` contract matches the adapter, including Small-SFX CPU baseline;
- pinned ACE-Step exposes `AceStepHandler`, `LLMHandler`, `GenerationParams`, `GenerationConfig`, `generate_music`, and `GenerationResult.audios[*]["path"]` as used by the adapter;
- ACE-Step initialization returns explicit `(message, success)` values and SonicForge now checks them.

These are source/API consistency checks, **not target runtime evidence**.

Current new tests cover contracts for:

- trusted-network access and local unauthenticated TTS/ASR durable-job flow;
- setup model lists/prefetch intent and external-command argument rejection;
- RAM spool and disk spill;
- persistent worker process reuse/cleanup;
- PTT/live pipeline foundation;
- low-latency text chunking;
- overlapped TTS generation vs ordered audio delivery;
- Host job credential refresh, AI residency rolling credential and SSE stream parsing;
- meeting transcript durability;
- deterministic audio processing/package helpers;
- ControlDeck Gateway/device/session behavior.

They have been run as the current branch batch described above. Test coverage does not replace the remaining real acceptance items below.

## 9. Promotion / merge gates

The implementation must not be merged merely because the code is feature-complete.

Run `SF受入確認` on the target local machine and prove at least:

1. current full lightweight/static SonicForge + affected ControlDeck suites;
2. clean Speech Essentials provisioning including all exposed Qwen/ASR model prefetches;
3. real Japanese/English/mixed ASR;
4. real Qwen TTS including CustomVoice, Clone and VoiceDesign plus repeated warm turns;
5. voice-chat latency: end-of-speech -> ASR -> first LLM token -> first speakable chunk -> first audio;
6. turn 2+ has no avoidable ASR/TTS/LLM cold reload;
7. chunk N+1 TTS generation overlaps chunk N audio delivery without client frame-order corruption;
8. simultaneous JA<->EN translation text + speech;
9. long meeting capture, incremental transcript, reconnect/interruption behavior and optional summary;
10. >10-minute CPU-only hosted work survives credential rotation;
11. SIGKILL SonicForge while voice stack is warm and prove child/lease/hold cleanup;
12. Stable Audio 3 Small-SFX clean pack setup + CPU generation without first-use hidden model download (**explicitly removed by the user from this merge's required scope on 2026-08-26; remains `NOT TESTED`, not PASS**);
13. ACE-Step AMD/ROCm clean pack setup + music generation using the prepared checkpoints;
14. real ffmpeg export/audio.process and ZIP package;
15. OpenCode `sonic.generate` / `sonic.pipeline` end to end;
16. existing edge/M5 client direct live API and, if used, paired relay voice-agent path;
17. signed Release Bundle fresh install/update/failure rollback with real public key setup.

After all mandatory local gates pass, run the **single batched milestone CI**, inspect exact PR heads, then use `SF受入マージ`. For this merge only, item 12 is not mandatory by explicit user direction; this exception does not imply model compatibility, availability or license acceptance. Merge generic ControlDeck dependencies before SonicForge and run a short post-merge smoke test.

Until those checks are executed, target-hardware/model compatibility remains `NOT TESTED`, not PASS.

## 10. Merge completion — 2026-08-26

The user explicitly removed only the terms-gated Stable Audio 3 Small-SFX setup/generation from this merge's required scope. Game Audio remains `missing` and **NOT TESTED**; the merge does not claim model availability, compatibility or third-party account acceptance.

The dependency-first merge sequence completed without force or required-check bypass:

- ControlDeck #239 tested head `4ffcc538cddad43463a90d4bad1776e8bfa6406a` merged as `386899ccc90fce273b9c22a0f2050e19e935d83f`;
- ControlDeck #240 tested head `e10abfa10e7cfcb59282687648395a37860dbfc8` merged as `06d558c65db2961ab600d818d7e1604660953bbe`;
- SonicForge #1 tested head `17d5a3228898dde690e376a4f807de2c96db2110` merged as `947aceda7980cbd29a0c2451a2a6fa5249431b54`.

Exact-head and post-merge evidence:

- SonicForge head and merged `main`: 95 tests passed and `compileall` passed;
- ControlDeck #239 exact head: 803 passed, 1 skipped; #240 exact head: 798 passed, 1 skipped;
- merged ControlDeck `main` `06d558c65db2961ab600d818d7e1604660953bbe`: 815 passed, 1 skipped, including a 53-test post-dependency focused smoke;
- local SonicForge health remained `healthy`, with `core`, `speech-essentials` and `music` `ok` and the intentionally skipped `game-audio` pack `missing`;
- the single batched GitHub workflow run `32920460756` passed on merged SonicForge `main` head `947aceda7980cbd29a0c2451a2a6fa5249431b54`.

The physical M5 board remains **NOT TESTED** because no board was connected. Previously recorded real model, browser, Relay, Resource Broker, long-session, release and delivery evidence remains the acceptance evidence for the unchanged runtime code.

## 11. Stable Audio SFX and OpenCode repair — 2026-09-04

The user accepted the gated `stabilityai/stable-audio-3-small-sfx` terms with their Hugging Face account. A clean Game Audio setup then completed and activated the pinned model snapshot at revision `ae12755283df...`. The access token is required only for gated provisioning; normal generation must not receive or depend on that credential.

Real installed-service diagnosis found two generation defects after successful setup:

- Transformers attempted an optional online metadata lookup during first generation, despite the provisioned snapshot being complete. Because ordinary workers correctly receive no provisioning token, Hugging Face returned 401.
- the pinned Stable Audio implementation printed optional-acceleration diagnostics to stdout, corrupting SonicForge's JSON-lines worker protocol and reducing the visible Job error to `worker emitted invalid JSON protocol data`.

The Stable Audio worker is now explicitly cache-only after provisioning (`HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`), and all upstream imports/model loading/generation stdout is redirected to stderr. Provisioning credentials remain outside ordinary generation workers.

Exact-branch real checks against the already provisioned runtime and model cache passed:

- direct worker execution generated a 0.2 s, 44.1 kHz stereo WAV;
- the real task API completed `job:ba2a69e6-7337-4068-8cdb-bf4898931962` as `asset:c9df8d89-c3ed-4384-ae81-6eff5b58cbed` (35,324 bytes);
- real OpenCode `sonic.generate` completed `job:8c123054-65d0-4a88-9b05-ceb9020661e4` as `asset:598cdd7d-beed-4a73-88fa-076883467ea4`;
- real OpenCode `sonic.pipeline` completed `job:2c2643e5-0562-413e-971d-0bbbecd60bfe` as `asset:2dca2d7f-63e0-4393-bef8-80c57a7d7e74`;
- a Japanese OpenCode prompt completed `job:85daaaf6-55ec-4c5e-ab7d-608d4abfcc60` as `asset:acc48da5-56a7-4793-9919-8a303cc34c26`, a 0.5 s, 44.1 kHz stereo WAV (88,244 bytes), after Host text normalization;
- real OpenCode `sonic.inspect` returned provenance for the generated Japanese asset.

OpenCode inspection documentation said the tool accepts either a Job or Asset, but the published schema and endpoint accepted only `asset_id`. The schema, manifest label and endpoint now accept exactly one of `job_id` or `asset_id`; direct exact-branch endpoint execution passed for both forms. The Job-ID form remains **NOT TESTED through the installed OpenCode projection** because the installed ControlDeck manifest still exposes the old v0.5.1 asset-only schema. It requires a newly built and installed SonicForge release before that external contract can be credited.

The repair branch passed 121 tests, `compileall` and `git diff --check`. The full test batch emitted the existing Starlette/httpx deprecation and an event-loop cleanup warning in `test_trusted_local_asr_needs_no_control_deck_auth`; neither failed the run. Physical M5 behavior was not part of this repair and remains **NOT TESTED** because no board was connected.

## 12. v0.5.2 merge, release and installed acceptance — 2026-09-04

PR #19 head `3fdd7700ce1d988245917e627e5cea26cb34d974` passed local acceptance and batched CI run `33881445965`, then merged without force as `7e8e26256f106f5f84b505ee2f73a08df204ef3b`. The post-merge focused suite passed 34 tests and `compileall`; the tag-triggered CI run `33881676158` also passed on the merge commit.

Release v0.5.2 was built from merged `main` and published with the four required assets. The Linux x86_64 artifact is 30,105,668 bytes with SHA-256 `7bfa516c55b28fa2b94da30bd291e95354d079ff49fbe80b7efd6851456906d9`. A clean re-download matched the adjacent checksum and GitHub digest, verified against the registered SonicForge publisher key, and the packaged binary passed read-only `doctor`. A one-byte artifact mutation was rejected during pre-publication acceptance.

ControlDeck's generic trusted Release Bundle provider updated the managed feature side-by-side from v0.5.1 to v0.5.2. The `current` link selects `versions/0.5.2`; `cdapp-feature-sonic-forge.service` and `control-deck-web.service` remained active after a Host restart. ControlDeck reported the feature installed, managed, enabled and healthy, and the persisted effective Add-on manifest reported version 0.5.2, `mobile: embedded`, and the Job-or-Asset `sonic.inspect` contract.

Installed-runtime acceptance passed:

- direct API CPU Small-SFX generation completed `job:ed9c0821-6450-4d25-8b70-dbbca5cc9037` as `asset:63f41c8b-9b14-43e2-8b0b-e560aaa3487f` without a Hugging Face token or online metadata fetch;
- the installed standalone browser UI completed an SFX generation with no JavaScript or HTTP errors; at 320 px the simulated ControlDeck bridge state had zero horizontal overflow;
- real OpenCode `sonic.generate` completed `job:7d2adac1-26db-4228-b08d-bdc1269e09d0` as `asset:ddc4df5e-b36f-45ed-8fbb-d27bebdcc720`;
- real OpenCode `sonic.inspect(job_id)` returned that Job in terminal `succeeded` state with the same Asset, proving the updated schema was re-projected after installation.

The authenticated ControlDeck parent-page navigation was **NOT TESTED** in a real signed-in Chrome session during this release pass because no reusable browser credential was available. The persisted effective manifest, bridge-mode 320 px layout, direct installed UI and post-restart service/API paths were checked. The existing physical M5 limitation remains **NOT TESTED** and is unrelated to this release.

## 13. 歌入り音楽の歌詞欠落と、申告だけの loop — 2026-09-14

`music.generate` の `instrumental: false` は受理されジョブも成功するが、歌にならない。
worker が `GenerationParams` を組むとき `caption` / `instrumental` / `bpm` / `duration` /
`seed` / `shift` の 6 つしか渡しておらず、ACE-Step の `lyrics`（既定 `""`）が空のままだった。
空の歌詞で歌えと言われたモデルは伴奏だけを返す。長さも合っていてジョブも成功するので、
頼んだ側からは「歌を頼んだのに歌っていない」としか見えない。実測: `instrumental=false` で
作った 30 秒を聴いた利用者の判定は「歌に聞こえない。音楽だけ」。

直したもの:

- `schemas/generate-request.json` の `input` に `lyrics`（4096 文字）と
  `vocal_language`（auto/ja/en/zh/ko/es/fr/de/it/pt/ru）を追加。
- `INPUT_FIELDS["music.generate"]` に同じ 2 つを追加。
- 歌ありで歌詞が空、または歌詞ありで `instrumental` が既定 true のままという
  取り違えを要求の検証で断るようにした。黙って違うものを作らない。
- `worker_packs/acestep/worker.py` が `lyrics` と `vocal_language` を渡す。
  `auto` は ACE-Step の `unknown` へ写す。結果 payload に `has_lyrics` と
  `vocal_language` を残す。
- 音楽 GUI に歌詞欄を追加。「歌なし（BGM）」を外した時点で現れる。簡易モードは
  ひな形（サビだけ / Aメロ＋サビ / 短いループ / 空にする）から書き始められ、
  詳細モードで歌う言語を選べる。空のまま作ろうとすると送信前に止める。
- capabilities の `loop` 申告を外した。受け取る入口も繋ぎ目を作る worker も無い。
  実測: ループ前提の BGM を 30 曲頼まれて、ループにならないまま出来上がった。
- `pipeline_runtime` の SFX 段が `loop` と `category` を転送していた。どちらも
  `INPUT_FIELDS` に無いので、その段を含む pipeline は未知項目として全体が止まる。
  転送を `duration_sec` だけに絞った。

確認したこと:

- 全 206 件の pytest が成功（追加した 6 件を含む）。
- リポジトリの worker を直叩きし、日本語歌詞 + `vocal_language: "ja"` で 30 秒を生成。
  結果 payload は `has_lyrics: true` / `vocal_language: "ja"`。歌になっていることを
  利用者が耳で確認。半音格子から外れたピッチの割合は、歌詞なし 10.5% に対し
  歌詞あり 13.7〜20.5%。
- 音楽 GUI の**ブラウザ操作は NOT TESTED**。Claude in Chrome 拡張が未接続で、
  headless Chrome も CDP／`--dump-dom` の双方で応答しなかった。静的には、
  追加した 4 つの id が HTML に在ること、`app.js` が触る id に欠けが無いこと、
  ja/en の文言表に欠けが無いことを確認済み。実ブラウザでの表示・操作確認が残っている。

## 14. loop の実装、書き起こしの入口、要求の断り方 — 2026-09-14

§13 で申告だけ外した `loop` を実装した。あわせて、要求の作り方が違うだけで 500 を
返していた経路を直した。

**loop**（`backend/sonicforge/audio_loop.py`）

終わりの数秒を始まりへ重ねて渡す（cross-fade）ことで、繰り返しても切れ目が聞こえない
1 本にする。重ねる幅は既定 1.5 秒で、短い素材では全体の 1/4 で頭打ちにする。重ねた
ぶん短くなるので、実際の長さと重ね幅を結果 payload（`loop` / `loop_crossfade_sec` /
`duration_sec`）へ残す。契約の説明にも「短くなる」と書いた。

切り出しは `-ss` / `-t` で入力側に指定する。filter の `atrim` で切ってから
`acrossfade` へ渡すと**出力が 0 秒になる**（実測: 30 秒の素材から 0.0 秒）。
同じ file を 2 回入力して `[0:a][1:a]acrossfade` へ渡す形なら通る。

実測: 30.00 秒の素材 → 28.50 秒のループ素材（ffmpeg exit 0、重ね 1.50 秒）。
`audio.sfx.generate` / `audio.ambience.generate` / `music.generate` で頼める。
GUI にも「繰り返し用にする（継ぎ目なし）」を SFX と音楽の両方へ置いた。
繋ぎ目が実際に消えているかは**耳で判定するもので、端のサンプル段差では測れない**
（両端が無音に近い素材では、そのまま繰り返しても段差が出ない）。ループ点をまたぐ
6 秒を切り出して聴き比べる形で確認した。

**書き起こしの入口**

`sonic.transcribe` は `grant:` と `upload_id` しか受け取らず、自分で作った `asset:` を
渡せなかった。`sonic.inspect` は「言葉は sonic.transcribe で」と案内するのに、その
transcribe が asset を受け取らない状態だった。`asset_id` を受け取るようにし、
`speech-transcribe-request.json` の `input` に 4 つの道（asset_id / upload_id /
grant_id / audio_grant）を公開した。以前は `{"type": "object"}` としか書いておらず、
呼ぶ側は名前を当てるしかなかった。

音の在りかを 1 つも渡さない要求は入口で断る。この判定は API の入口（`_workflow_body`）
に置く。model 側へ置くと、自分で file を staging してから要求を組む局所 API
（`local_api`）まで巻き添えになる。

**断り方**

`_workflow_body` の `TaskRequest.model_validate` が失敗すると 500 が返っていた。
要求の作り方が違うだけなのに、呼ぶ側からは「SonicForge が壊れた」に見えて、直せる
場所が分からない（実測 2026-09-14: `sonic.transcribe` に `asset_id` を渡して 500、
何を渡せばよいかはどこにも出ない）。422 に理由を載せて返すようにした。batch は
その理由へ「何件目か」を足して、自分の `invalid_generation_batch` のまま返す。

確認したこと:

- 全 212 件の pytest が成功。
- 別ポートで起こした実サービスへ、4 つの誤りがそれぞれ理由つきで 422 を返すこと、
  正しい歌入りの要求と `asset_id` 指定の書き起こしが通ることを確認。
  capabilities は `loop` / `lyrics` / `vocal_language` を申告する。
- loop を fake worker で頼むと「audio is too short to loop」で断られる。fake は
  長さによらず 0.35 秒しか作らないので、これは正しい拒否である。実素材での成功は上記。
- 音楽 GUI の**ブラウザ操作は引き続き NOT TESTED**（§13 と同じ理由）。

## 15. 断りの符号を具体化する — 2026-09-14

ControlDeck は Add-on の応答本文を呼び出し側へ流さない。内部の path や例外の文面を
漏らさないための設計で、通るのは形の決まった短い符号だけである
（`app/addons/execution.py` の `_upstream_error`）。したがって**符号が具体的でないと、
何が悪いかは届かない**。実測 2026-09-14: 0.6.21 を入れた直後、OpenCode から歌詞なしで
歌を頼むと、届いたのは「拡張機能の実行に失敗しました（invalid_request）」だけだった。
歌詞が要ることは読み取れない。

要求の断りに符号を付けた。`ValueError` の頭へ `missing_lyrics: ...` のように置き、
`_validation_reason` が符号と理由へ割る。符号は `missing_lyrics` / `lyrics_ignored` /
`unsupported_vocal_language` / `invalid_asset_reference` / `invalid_grant_reference` /
`invalid_upload_reference` / `unknown_input_fields` / `missing_audio`。取り出せなければ
従来どおり `invalid_request` にする。

確認: 全 213 件の pytest が成功。

## 16. 長さの範囲を実体へ合わせる — 2026-09-14

`duration_sec` の範囲 1〜300 秒を全 task で共用していた。実体はこうである。

| 層 | 音楽 | 効果音・環境音 |
|---|---|---|
| エンジン | ACE-Step 10〜600（下限は助言） | Stable Audio 0.1〜120 |
| 契約（修正前） | 1〜300 | 1〜300 |
| GUI 詳細（修正前） | 10〜600・step 1 | 0.1〜120・step 0.1 |

食い違いの実害:

- **音楽の上限が半分しか使えなかった**。ACE-Step の上限は GPU の VRAM 段で決まり、
  この機械（AMD Radeon AI PRO R9700 / 31.86 GB → tier `unlimited`）は
  `max_duration_with_lm = 600`。契約が 300 で止めていた。
- **GUI 詳細は 600 まで入力できる**のに契約が 300 で弾く。押してから 422 になる。
- **効果音の 0.1〜0.9 秒**も同じ形で、入力欄は 0.1 から許すのに契約の下限 1 が弾く
  （実測: 0.5 秒 → 422 `input.duration_sec`）。
- 音楽の詳細欄が `step="1"` で、API は小数を受けるのに UI から入れられない。

直したもの: `DURATION_LIMITS` を task ごとに持ち、契約は和集合（0.1〜600）を公開して
正確な境目は検証が持つ。範囲外は `duration_out_of_range` で断る。GUI は音楽 step 0.2、
簡易チップに 5m / 10m を追加、効果音・音楽それぞれに粒度の注記を置いた。

**音楽の下限は締めなかった。** ACE-Step は 10〜600 と名乗るが、その下限は出力長の
下限ではなく生成トークン数の見積りに効くだけで、実測では 5 秒を頼むと 5.12 秒が返る。
既存の batch 試験も 5 秒の曲を作っている。動くものを契約で塞がず、10 秒未満は出来を
保証しないという注意を説明へ書いた。

実測（worker 直叩き、AMD Radeon AI PRO R9700）:

| 頼んだ | 実際 | 所要 |
|---|---|---|
| 600 秒（音楽） | **600.00 秒**（115.2 MB、VRAM 山 22.4 GB） | 657 秒 |
| 22.5 秒（音楽） | 22.40 秒 | — |
| 5 秒（音楽） | 5.12 秒 | — |
| 1.3 秒（効果音） | 1.30 秒 | — |

音楽が約 0.2 秒刻みに落ちるのは、1 秒を 5 個の code で表し `int(duration * 5)` で
切るため。効果音は頼んだ長さちょうどに出る。

確認: 全 216 件の pytest が成功。GUI のブラウザ操作は引き続き NOT TESTED。

## 17. 音楽 GUI のブラウザ確認 — 2026-09-14

§13〜§16 で NOT TESTED として残していた音楽 GUI のブラウザ確認を、利用者が実機の
ブラウザ（ControlDeck 組み込み、0.6.23 稼働中）で行い、**追加した項目が表示される
ことを確認した**。これで §13 の「実ブラウザでの表示確認が残っている」は解消する。

確認されたのは項目の表示である。ひな形チップを押して歌詞が入ること、空のまま
「作る」を押して送信前に止まること、ループ切り替えと歌う言語が生成要求へ乗ること、
320px 幅での崩れの有無は、**この確認の対象外であり NOT TESTED のまま**。
これらは API 側では実サービスへ叩いて確認済み（§14〜§16）で、残るのは画面からの
操作経路だけである。

なお、この確認に至るまでの検証環境の制約を記録しておく: Claude in Chrome 拡張は
未接続で、headless Chrome も CDP（`Page.navigate` 後の評価が返らない）と
`--dump-dom`（0 バイト・タイムアウト）の双方で応答しなかった。自動での画面確認は
この機械では取れていない。

## 18. ループが常に「短すぎる」と断っていた — 2026-09-14

§14 で入れたループ加工は、**一度も成功していなかった**。実機で 120 秒の曲に
ループを頼んだ利用者に `audio is too short to loop` が出た。

原因は呼び出し側の 1 行。`inspect_wav` が返すのは `duration_ms` なのに
`meta.get("duration_sec")` を読んでいたため、素材の長さが常に 0 秒と判じられ、
`loop_argv` の下限（0.5 秒）に当たって断られていた。結果 payload の
`duration_sec` も同じ誤りで、常に 0 になっていた。

**見逃した理由を記録する。** §14 の確認は `loop_argv` が組み立てる ffmpeg の
引数と、その引数を手で実行した結果（30.00 秒 → 28.50 秒）だけを見ていた。
素材の長さを呼び出し側がどう取るかは通していない。さらに fake worker で
ループを頼んだときに出た `audio is too short to loop` を「fake は 0.35 秒しか
作らないので正しい拒否」と読んだが、実際はこの不具合が出ていた。**症状を見て
先に用意した説明に合わせてしまった**のがまずい。

直したもの: `_apply_loop` が `duration_ms` を秒へ直して使う。あわせて、
引数の形ではなく**後処理を通しで試す**試験を足した（実 wav を 6 秒で作り、
4.5 秒に縮み、`loop_crossfade_sec` が 1.5 になることを見る）。修正前のコードに
当てると `audio is too short to loop` で落ちることも確認した。

確認: 全 218 件の pytest が成功。

## 19. ループの継ぎ目に穴が残っていた — 2026-09-14

0.6.24 のループ加工は長さこそ正しく縮むが、**継ぎ目に穴が残る**。120 秒のループ BGM を
聴いた利用者の判定は「めっちゃ継ぎ目が空いてる」。

測ると明らか。118.5 秒のループ素材の、ループ点前後 0.25 秒ごとの RMS（全体比）:

```
終わり -2.00s : 0.00 倍   ← 完全な無音
終わり -1.00s : 0.20 倍
頭     +0.00s : 0.58 倍
```

ACE-Step は曲の頭と尻をフェードで作る。その**無音の尻を無音の頭へ重ねていた**ので、
重ねても無音のままで穴が残る。

直したもの: 重ねる前に `silencedetect` で端の無音を見つけ、中身のある範囲だけを
重ねる。曲の途中の休符は残す（そこを削ると別の曲になる）。端の判定が外れて削りすぎた
場合は元のまま扱う。落としたぶんは `loop_trimmed_sec` として結果へ残す。

あわせて重ね方の曲線を `tri` から `qsin` にした。重ねる 2 つは無関係な波形なので、
等ゲイン（tri）だと足したときに音量が落ちる。**ただし曲線に万能解は無い**。実測、
継ぎ目前後の RMS（1.00 が平坦）:

| 素材 | tri | qsin | log |
|---|---|---|---|
| 端が静かな 30 秒 | 最小 0.13 | 0.18 | 0.34 |
| 端が大きい 60 秒 | 山 1.23 | 1.70 | 2.21 |

`log` は凹まない代わりに膨らむ。素材で最良が入れ替わるので、教科書どおりの等電力を
既定にした。効きの大きさは曲線より**端の無音を削るかどうか**のほうが桁違いに大きい
（同じ素材で最小 0.03 倍 → 0.23 倍）。

**見逃した理由を記録する。** §14 と §18 の確認は「長さが縮むこと」しか見ていない。
継ぎ目の質は別の量である。端のサンプル段差（`abs(x[0]-x[-1])`）も役に立たない——
両端が無音なら段差は出ないので、むしろ良い値が出てしまう。**見るべきは継ぎ目前後の
RMS 包絡**で、これは今回そのまま試験にした。

確認: 全 219 件の pytest が成功。

## 20. 言語を渡さないと日本語の歌詞は歌われない — 2026-09-14

音楽 GUI は動いたが、日本語だと歌が短い・おかしいという報告。同じ歌詞・同じ prompt で
30 秒を 2 本作って聴き比べたところ、**`vocal_language: "ja"` を指定したほうだけが歌った**。
指定しないほうは伴奏だけだった。

原因は経路にあった。`frontend/app.js` は `vocal_language` を**詳細モードのセレクトから
しか設定しない**。簡易モードで日本語の歌詞を書いても言語は宣言されず、ACE-Step は
`unknown` を受け取る。画面の簡易モードから頼むと必ずこれに当たっていた。

直したもの: `backend/sonicforge/vocal_language.py` を足し、歌詞の文字から言語を決める。
かな→ja、ハングル→ko、仮名の無い漢字→zh、キリル文字→ru。**ラテン文字は英語・
スペイン語などを見分けられないので決めない**——確実に分かるときだけ名乗る。判定は
要求の検証に置いたので、画面からも MCP からも同じに効く。人が選んだ値は上書きしない。

自前の計測（ピッチの続く割合）では有意な差が出なかった（35.0% 対 31.6%）。チップチューンの
旋律と歌声をピッチだけでは区別できない。**ここは耳が判定の道具である。**

「ボイスが短い」のもう一方の要因は歌詞の量と思われる。ACE-Step は渡した歌詞を一度
歌って終わるので、4 行の歌詞を 120 秒に渡せば残りは伴奏になる。契約の説明へ書いた。

## 21. 説明文を実態へ合わせる — 2026-09-14

MCP の道具一覧と契約に出る説明が、§13〜§20 の変更を反映していなかった。呼ぶ側が読むのは
この文面だけなので、実装だけ直しても届かない。

- `schemas/generate-request.json` / `generate-batch-request.json` の説明へ、歌詞・ループ・
  長さの範囲を追記。「instrumental を false にするだけでは歌わない」「重ねたぶん短くなる」
  「長さの範囲は task ごとに違う」を明示した。
- `schemas/speech-transcribe-request.json` の説明を日本語にし、音の在りかの 3 つの道と、
  自分で作った asset をそのまま渡せることを書いた。
- `addon.json` の label を実態へ。`sonic.generate` は「speech, a sound effect, ambience or
  music (with lyrics, loop)」、`sonic.transcribe` は「from an asset, an upload or a project
  file」。一覧に出るのはこの 1 行だけなので、何が頼めるかが読み取れる語にする。

確認: 全 221 件の pytest が成功。

## 22. LLM が使用中でも音楽を作れるようにする — 2026-09-14

音楽は 20 GiB を要求して device を占有する。broker は常駐 LLM へ退去を頼むが、
**退くかどうかを決めるのは LLM 側**で、使用中なら断る。結果、OpenCode が LLM を
使っている間、音楽は延々と待つ（実測: 画面に `Waiting for GPU:
device_busy_exclusive` が出たまま 9 分進まず）。

### 測ったこと

LLM が 22.9 GiB を常駐したまま（空き 11.3 GiB）30 秒の曲を作れるか:

| 構成 | 音楽が使う VRAM | 結果 |
|---|---|---|
| 既定（fp32・送り出し無し） | 約 21 GiB | 同居不可 |
| 送り出しのみ | 約 10 GiB で頭打ち | **OOM** |
| int8 のみ | 約 11.6 GiB で頭打ち | **OOM** |
| **int8 + 送り出し** | **8.47 GiB** | **成功**（132 秒） |

単独ではどちらも僅かに足りず、併用して初めて収まる。

DiT の内訳（ROCm では既定が float32 なので、保存 4.5 GB に対しメモリ上は 9.58 GB）:

```
decoder 線形 6.30 GB / encoder 線形 2.43 GB / tokenizer 0.42 / detokenizer 0.42
```

量子化の範囲と代償（同じ seed・同じ prompt・30 秒）:

| 範囲 | DiT | 生成時間 |
|---|---|---|
| 既定（量子化なし） | 9.58 GB | 147 秒 |
| decoder のみ（採用） | 4.86 GB | 147 秒 |
| 全部（tokenizer 含む） | 2.3 GB | **344 秒** |

全部に広げると 1/4 まで落ちるが 2.3 倍遅い。ACE-Step 自身の量子化も `decoder.*`
だけなので、そこに合わせた。

### 直したもの

- 音楽の資源要求へ `minimum_bytes`（10 GiB）を申告。これが無いと broker は
  「20 GiB 全部か、さもなくば待て」しか選べない。
- broker が実際に貸した枠（`granted_bytes`）を worker まで運ぶ。
- worker は枠を見て載せ方を決める。全部載る枠なら従来どおり最速。足りなければ
  DiT を int8 にして部品ごとに送り出す。結果に `placement` と
  `granted_vram_bytes` を残す。
- int8 は**無ければ作って file へ保存し、あれば読むだけ**（作成は CPU で 9 秒、
  読み込みは 2.0 秒）。作った直後も file から読み直す——初回だけ別の道を通ると、
  そこだけ壊れていても気づけない。GPU を使わずに先に作る入口
  （`prepare_int8`）も持たせた。
- 枠を絞って走っている間は worker を降ろさない。重みは RAM に置くので VRAM を
  握っておらず、2 本目からモデルの読み直しが要らない。

**途中で 1 つ間違えた。** 送り出しを使うときに VAE や text encoder まで手で GPU へ
移していて、ACE-Step 自身の出し入れと衝突して実機で 2 本とも
「mat2 is on cpu」で落ちた。送り出し時は DiT だけを移す（そうでないときは一式）。
試験を足した。

### 実機での確認

LLM が 22.8 GiB を掴んで処理中のまま、MCP から 30 秒の曲を続けて 2 本:

```
1本目  202.7 秒  placement=int8_offload  枠 11.27 GB
2本目   78.2 秒  placement=full_device   枠 22.01 GB  ← LLM が空いたので全部載せた
```

待たずに作れて、枠が空けば自動で速い側へ戻る。全 226 件の pytest が成功。

## 23. 画面の刷新と共通の UI キット — 2026-11-29

利用者の依頼（「スタイリッシュ、使いやすい UI/UX に完全刷新。統一感を。機能の整理整頓と配線の整頓、
実装の最適化や不具合の解消も」）の第 1 段。MediaForge は次の段で同じキットへ載せる。

### 変えたこと

- **Forge UI Kit**（`frontend/kit/` → `frontend/vendor/forge-kit.{js,css}`、v1.0.0）を新設。トークン・ホスト橋・
  通信・保存・日英の辞書・失敗と待ちの辞書・部品。MediaForge にも同じ成果物を写す。
- 画面を作り直した（`frontend/src/` → `frontend/app.{js,css}`）。旧 `app.js`（4,797 行）・`localization.js`・
  `styles.css` は削除。
- 入口を目的ごとに整理: 作る（話す・声・文字起こし・会議・効果音・音楽、エキスパートで 会話・セリフ一括・
  つなげて実行）/ ライブラリ / 状況 / 設定。「シンプル / 詳細」は「エキスパート」1 つに。
- 「声」を 1 つの概念に（ボイス・GPT-SoVITS モデル・参照サンプルを「声」の画面へ集約）。
- ライブラリに削除（1 件・まとめて）を追加。カードは「何を作ったか」を名乗る。
- 待ちの理由・順番・見込み・使用中の相手を、形のあるデータ（`result.wait`）で運び、画面の辞書で日英にする。
  Add-on の中の順番待ち（`local_queue`）も区別して出す。

### 直した不具合

| 内容 | 場所 |
|---|---|
| 書き出し先を `host.files.export`（複数形）で頼んでいた。ホストにあるのは `host.file.export`。あわせて `suggested_name` を空で送っていた（ホストは空を断る） | `frontend/kit/host.ts` |
| Host への要求の時間切れが効いていなかった（`timeout=None` を毎回渡し、httpx が「制限なし」と読む）。既定 10 秒を効かせ、GPU の受理 120 秒・書き出し 300 秒・LLM は頼んだ秒数 +30 秒を名指し | `backend/sonicforge/host/client.py` |
| 好みを localStorage に置いていた（埋め込みの枠は不透明 origin で常に失敗）。サーバーへ（`/addon/v1/ui/preferences`） | `backend/sonicforge/ui_api.py` |
| 効果音の長さの説明が実装と食い違っていた（契約の説明 0.1〜120 秒 / 実装 2〜120 秒）。種類「UI」の既定が 1 秒で、選ぶと必ず断られていた | `schemas/generate-*.json`、`frontend/src/constants.ts` |
| 待ちの文が生の英語＋ホストの enum（`Waiting for GPU: yield_thrash_cost`）だった | `backend/sonicforge/jobs.py` |
| 順番待ちが切れた・断られたを `worker_failed` として残していた。`resource_wait_expired` / `resource_rejected` に分けた | 同上 |
| 並んでいる間の Host への問い合わせが 1 回失敗すると、順番待ちごと失敗にしていた。一時的な不達は 30 回まで許す | 同上 |
| 知らない task を「音楽（20 GiB・占有）」として申告していた。音楽は名前で名指し、知らないものは断る | 同上 |
| `live_v2` が `live_api` の私的関数を import していた。AI の stream が 2 実装あり、片方は client の私的属性を触っていた | `live_api.py`・`live_v2.py`・`host/ai_stream.py` |
| 試験の `load_app()` が app を読み込み直せておらず、全試験が最初の試験の data dir を共有していた | `tests/test_core.py` |
| 配布物に `frontend/` を丸ごと入れていた。ビルド済みの 6 ファイルだけを入れる | `scripts/build_release_bundle.py` |

### 実行したこと

- `node frontend/build.mjs --check`（tsc の型検査・日英の辞書の過不足・使っているキーの有無・成果物の鮮度）: 合格。
- `pytest`: SonicForge 自身の venv（`.venv`）で 276 件すべて合格（0.7.0 で確認。前に不合格とした 16 件は借りた venv の不備だった）。
- `node scripts/ui_e2e.mjs`（fake worker・別ポート・別 data dir）: 160 件合格（0.7.0 で再実行。ホスト節が本編で空になったライブラリに頼っていたので、先に 1 件作るよう直した）。PC 1280px と 320px・390px、
  ライト・ダーク、日本語・英語。橋をまねた親ページ（`scripts/ui_e2e_host.html`）で、ホストのテーマ全項目・
  ホストのマイク・`host.file.export`・言語とテーマの途中変更を確かめた。待ち・失敗の表示は、サーバーの返事を
  差し替えて確かめた。

### NOT TESTED

- 実機の ControlDeck の中（本物の不透明 origin の枠・プロキシ・Resource Broker）での表示と操作。
- 実 worker（Qwen3-TTS・Whisper・Stable Audio・ACE-Step・GPT-SoVITS）での生成、GPU の実際の順番待ち。
- 会議・会話の実際の音（WebSocket の先の worker と ControlDeck の AI）。画面と接続の組み立てだけを確かめた。
- 実際の携帯（iOS Safari・Android）。320px・390px は PC の Chromium で確かめた。
- 準備（セットアップ）の実行、GPT-SoVITS の配布サンプルの取り込み、モデル ZIP の追加、端末のペアリング。
- 実機への導入。署名つきの配布物（0.7.0）は作成と検証まで。


## 人物の声づくり（voicecast、2026-12-09）

- 足したもの: `backend/sonicforge/voice_cast.py`（判定の部品）、`POST /addon/v1/workflow/voice/cast`（`sonic.voice.cast`。design / preset / cast / synth）、`tools/voicecast/`（describe・design・score・preset・synth・review・apply）、`docs/voicecast.md`、`skills/voicecast/SKILL.md`。
- 実行したこと: `tests/test_voice_cast.py`（判定の部品・ワークフロー・道具の通し・再開・STOP・手元でない URL の拒否）。fake の worker と speech-check の差し替え。
- NOT TESTED: 本物の Irodori・ASR・GPU での候補の生成と採点（F0 の閾値・長さの範囲が他の人物で合うか）。ControlDeck 経由（鍵つき・Host の workflow executor からの呼び出し・同期応答が Host の時間切れに当たらないか）。実際の VLM の返事の質。見直しページの実ブラウザでの表示。


## v0.13.0 ACE Music v1 Flash が音楽の唯一の engine（2026-12-12）

- 利用者の決定で、音楽の生成を ACE Music v1 Flash だけにし、ACE-Step を機能ごと削除した（`docs/21-ace-music.md`、CHANGELOG 0.13.0）。
- IMPLEMENTED: 実行環境 `music-acemusic-rocm`（uv・Python 3.14・vLLM ROCm 版・commit と実行ファイルの SHA-256 固定・重み）、担い手 `worker_packs/acemusic`（要るときだけ起動・遊休/EOF/SIGTERM で停止・WAV に AI 生成の印）、GPU の申告（起動の山 28 GiB・占有・常駐の申告・退いてくれ）、ACE-Step の読み替え・古い状態の読み替え・片付け、出所のリンク（音楽の画面・設定・`--help`/`--version`・README・docs）。
- EXECUTED（2026-12-12、隔離した data/cache、`SONICFORGE_ACEMUSIC_SEED_DIR` で取得済みの uv キャッシュ・重みを使い回し）: 実行環境の組み立て一式（uv venv → vLLM → 上流のコード → 実行ファイル → smoke → 重みの照合）が完走し、`acemusic hardware --json` が R9700 を認識した。`tests/test_acemusic.py` 他の関連試験が合格（偽の service による起動・停止・引数の組み立て・遊休停止・SIGTERM を含む）。
- NOT TESTED: SonicForge の担い手から本物の service で曲を作ること（歌入り 30 秒・楽器だけ 30 秒）。この時刻は本番の LLM（radiance、約 30.6 GB）が GPU を握っていて空きが 2.9 GB しか無く、起動の山 27.8 GiB を載せられなかった。本番のモデルは止めていない。隔離した確認（45 秒の曲 約 19 秒・生成中の VRAM 最大 16.4 GiB・起動 約 135 秒）は上流の `acemusic` 単体の実測。
