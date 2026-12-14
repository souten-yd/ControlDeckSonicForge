# Speech after GPT-SoVITS and Qwen3-TTS

SonicForge uses **Irodori-TTS for Japanese** (synthesis, designed voices and authorized
reference cloning) and **Supertonic 3 for English** (CPU, built-in F1 voice, no cloning).
Japanese/English Whisper transcription, translation text, stored localization text and
existing audio remain available. The original named Qwen speakers, English clone voices,
and GPT-SoVITS trained-model packs are not reproduced by these engines.

## Language and voice selection

Explicit Japanese or English wins. Auto treats text containing Japanese characters,
including mixed Japanese with Latin words, as Japanese; otherwise Latin text goes to
English. Split the text into language-specific jobs if both languages must have
their own voice; the same sentence is not silently split into different speakers.
Japanese voice design and Irodori models are unchanged.

The English built-in voice is an explicit option, not an imitation of a saved voice.
An English request that names a saved voice or supplies reference audio does not
silently lose that selection; it returns an explanatory error instead. Live conversation
and translation preserve their text and report why English audio was skipped if the
selected voice is unavailable or the English component is not installed. A Japanese
voice on a localization record stays attached; an English audio render of that record
requires a new, specifically built-in-voice request.

## Upgrading and standalone installation

- An installed `tts-irodori` is reused. On ROCm, a fresh Speech Essentials setup
  includes Irodori plus Whisper; on CPU-only systems it prepares Whisper only.
  Existing shared speech runtimes remain valid for ASR. A later explicit setup
  provisions Whisper in its own `speech-asr-*` runtime without Qwen dependencies.
- For English, open SonicForge Settings → Supertonic 3, review the
  [publisher's OpenRAIL-M terms](https://huggingface.co/supertone-oss-archive/supertonic-3/blob/aafc6e32416a594460b32413efc49d7fe4ce6d46/LICENSE)
  and explicitly accept them before installing. The default setup does not accept
  terms or download the English component. The eight required files (including
  licence and F1 voice style) are pinned by size and SHA-256 to that official
  archive revision. Installation needs network access; run-time synthesis does not.
  The SDK (MIT, version 1.3.1), ONNX Runtime and models are installed under
  SonicForge's own data. ControlDeck and its existing models or runtime are not required.
- Existing voice records keep their original IDs, engines, recipes and stored
  references. A compatible, rights-confirmed Japanese voice with an existing
  reference under SonicForge's own voice storage can read through Irodori when
  explicitly selected. This does not re-register it or otherwise change its
  original recipe. Old named speakers and pack-only voices are retained but
  cannot be read without a usable, authorized reference. Audio may sound
  different even when an old reference is compatible.
- Past jobs, outputs, voice references, imported models and preference records
  are not rewritten or deleted on startup. Obsolete pack upload/install/activate/delete
  endpoints return 410. If an old synthesis job with a Qwen/GPT routing hint is
  rerun, the hint is replaced by the language's active route; unsupported voice use
  is reported explicitly. Old files and any previously generated audio remain intact.

### Keep English available across an upgrade

Do not treat usage of a separate ControlDeck installation as consent for this
installation. After the operator has explicitly accepted the licence terms,
use the verified new bundle's official CLI, pointing only at the managed
SonicForge data, to stage the English runtime before switching versions:
`sonicforge-core provision --profile tts-supertonic --accept-term supertonic-3-openrail-m`.
Confirm readiness first. If pre-provisioning has not succeeded, keep the previous
version active and its model files intact. Preserve saved voices, Irodori and
Whisper during the standard update, and verify both languages before any cleanup.

### Opt-in real English regression

In a test environment with an isolated licensed Supertonic 3 SDK virtual environment
and verified model directory, set `SONICFORGE_TEST_SUPERTONIC_RUNTIME` and
`SONICFORGE_TEST_SUPERTONIC_MODEL`, respectively. Run
`pytest tests/test_real_supertonic.py`. The test calls the real generate and audio
HTTP endpoints with fixed text and validates generated PCM without contacting a
ControlDeck service, using a GPU, or modifying an existing SonicForge database.

## Optional, separate storage maintenance

Updating the application neither deletes assets nor frees the old model
disk space. After the new version is healthy and the operator has allowed
maintenance, inspect the configured **SonicForge-owned** data location,
including mounts and symlink/hardlink targets. Do not use a filename glob,
remove the Hugging Face hub or its shared cache, or remove the legacy
`speech-rocm` / `speech-cpu` environment: Whisper may still use it.

Only these repo-specific directories under the managed SonicForge
`models/huggingface/hub` are Qwen3-TTS cleanup candidates:

- `models--Qwen--Qwen3-TTS-12Hz-0.6B-Base`
- `models--Qwen--Qwen3-TTS-12Hz-0.6B-CustomVoice`
- `models--Qwen--Qwen3-TTS-12Hz-1.7B-VoiceDesign`

Before changing them, check that no session or job is using SonicForge,
verify that paths are not external mounts or cross-service references, and
validate Irodori synthesis and Japanese/English Whisper on the new version.
For rollback, move only verified, locally owned directories to a separate
directory on the same filesystem first. Keep the original-to-quarantine map,
and restore them before reverting to a release that requires those weights.
Permanent removal is a separate maintenance operation.

A GPT-SoVITS official runtime and official model cache, if installed, need
their own ownership/dependency check. In particular do not treat the whole
`models/gpt-sovits` tree as disposable: it can contain `custom` packs and their
reference audio. Keep all voice/user audio, assets, DB/history files, standalone
installs, other services' caches and shared data intact.
