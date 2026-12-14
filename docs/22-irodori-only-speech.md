# Irodori-only speech synthesis

Irodori-TTS is the only active synthesis engine. Its existing ROCm stack and
pinned model are used as-is. Synthesis, voice design, cloning and localization
rendering are Japanese-only. Japanese and English Whisper transcription,
translation text, stored localization text and existing audio remain available.
A voice or meeting session can still return English text without synthesizing it.
There is no Irodori substitute for the retired engines' English audio,
named built-in speakers, or GPT-SoVITS trained-model packs.

## Upgrading

- An installed `tts-irodori` is reused. On ROCm, a fresh Speech Essentials setup
  includes Irodori plus Whisper; on CPU-only systems it prepares Whisper only.
  Existing shared speech runtimes remain valid for ASR. A later explicit setup
  provisions Whisper in its own `speech-asr-*` runtime without Qwen dependencies.
- Existing voice records keep their original IDs, engines, recipes and stored
  references. A compatible, rights-confirmed Japanese voice with an existing
  reference under SonicForge's own voice storage can read through Irodori when
  explicitly selected. This does not re-register it or otherwise change its
  original recipe. Old named speakers and pack-only voices are retained but
  cannot be read without a usable, authorized reference. Audio may sound
  different even when an old reference is compatible.
- Past jobs, outputs, voice references, imported models and preference records
  are not migrated, written or deleted on startup. The effective preference
  is Irodori. Obsolete upload/install/activate/delete endpoints return 410.
- If an old synthesis job with a Qwen/GPT routing hint is rerun, the hint is
  mapped to Irodori; unsupported voices and unsupported languages are reported
  explicitly. Old files and previous audio outputs are not changed. No English
  audio is silently replaced by Japanese.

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
