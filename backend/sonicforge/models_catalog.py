"""Which models a task may actually be pointed at.

The workers already accept `routing.model`, but until now the only way to use
it was to type a Hugging Face repository id from memory into a free-text box.
That is not a choice anyone can make without the source open beside them.

This module names the models that a request can legitimately select, keyed by
task, so the UI can offer them as a list. It is deliberately narrower than
"every model on disk": swapping the speech model that a saved voice was built
against produces a different voice, so voice-driven selection stays with the
voice. What is left is the choice a person actually has - which transcription
model to listen with, and which speech model to read plain text with.

The ids come from `setup` so that a pinned model can never drift away from the
list the UI offers.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from . import tts_models
from .capabilities import _state
from .config import Settings
from .workers import ACEMUSIC_ENGINE
from .setup import (
    ACEMUSIC_LICENSE_ID,
    ACEMUSIC_MODEL,
    ACEMUSIC_MODEL_URL,
    ACEMUSIC_SITE,
    KOTOBA_WHISPER,
    QWEN_CUSTOM_VOICE,
    QWEN_VOICE_DESIGN,
    GPT_SOVITS_MODEL,
    IRODORI_TTS,
    MOSS_SFX,
    STABLE_AUDIO_SMALL_SFX,
    WHISPER_TURBO,
)

# task -> (component that must be installed, model ids in the order to offer)
TASK_MODELS: dict[str, tuple[str, tuple[str, ...]]] = {
    "speech.asr.transcribe": ("speech-essentials", (KOTOBA_WHISPER, WHISPER_TURBO)),
    "speech.tts.synthesize": ("speech-essentials", (QWEN_CUSTOM_VOICE, QWEN_VOICE_DESIGN)),
    "audio.sfx.generate": ("game-audio", (STABLE_AUDIO_SMALL_SFX,)),
    "audio.ambience.generate": ("game-audio", (STABLE_AUDIO_SMALL_SFX,)),
    "music.generate": ("music", (ACEMUSIC_MODEL,)),
}

# The engine that serves each task. Named so the UI can show it instead of
# asking for a free-text engine id nobody can guess.
TASK_ENGINE: dict[str, str] = {
    "speech.asr.transcribe": "asr.whisper",
    "speech.tts.synthesize": "tts.qwen3",
    "audio.sfx.generate": "audio.stable-audio-3",
    "audio.ambience.generate": "audio.stable-audio-3",
    "music.generate": ACEMUSIC_ENGINE,
}


# 選んだときだけ使う engine。task ごとに、その engine・入る部品・モデルを持つ。
ACEMUSIC_ENGINE_ID = ACEMUSIC_ENGINE

# 出所の表示（ライセンスの第 3 節）。ACE Music を使う画面・結果に出す。画面はこれを読む。
ENGINE_ATTRIBUTION: dict[str, dict[str, str]] = {
    ACEMUSIC_ENGINE_ID: {
        "text": "ACE Music",
        "url": ACEMUSIC_SITE,
        "model": ACEMUSIC_MODEL,
        "model_url": ACEMUSIC_MODEL_URL,
        "license": "ACE Music v1 Flash Community License",
        "license_id": ACEMUSIC_LICENSE_ID,
    },
}

OPTIONAL_ENGINES: dict[str, tuple[tuple[str, str, tuple[str, ...]], ...]] = {
    "speech.tts.synthesize": (("tts.irodori", "tts-irodori", (IRODORI_TTS,)),),
    "audio.sfx.generate": (("audio.moss-sfx", "sfx-moss", (MOSS_SFX,)),),
    "audio.ambience.generate": (("audio.moss-sfx", "sfx-moss", (MOSS_SFX,)),),
}


def model_document(
    session: Session, *, settings: Settings | None = None, fake_enabled: bool = False
) -> dict:
    """The selectable models per task, with whether each is ready to use."""
    tasks = []
    for task, (component, model_ids) in TASK_MODELS.items():
        ready = fake_enabled or _state(session, component) == "available"
        entry = {
                "task": task,
                "component": component,
                "engine": TASK_ENGINE[task],
                "installed": ready,
                "models": [
                    {"id": model_id, "installed": ready} for model_id in model_ids
                ],
            }
        if TASK_ENGINE[task] in ENGINE_ATTRIBUTION:
            # 唯一の engine なので engines の一覧は付けない。出所はこの項目に付ける。
            entry["attribution"] = ENGINE_ATTRIBUTION[TASK_ENGINE[task]]
        optional = []
        for engine_id, optional_component, optional_models in OPTIONAL_ENGINES.get(task, ()):
            optional_ready = fake_enabled or _state(session, optional_component) == "available"
            item = {
                "id": engine_id,
                "component": optional_component,
                "installed": optional_ready,
                "models": [{"id": model_id, "installed": optional_ready} for model_id in optional_models],
            }
            if engine_id in ENGINE_ATTRIBUTION:
                item["attribution"] = ENGINE_ATTRIBUTION[engine_id]
            optional.append(item)
        if optional and task != "speech.tts.synthesize":
            entry["engines"] = [
                {"id": TASK_ENGINE[task], "installed": ready, "models": entry["models"]},
                *optional,
            ]
        if task == "speech.tts.synthesize":
            gpt_ready = fake_enabled or bool(
                settings
                and (settings.runtime_dir / "speech-gpt-sovits-rocm/bin/python").is_file()
                and (settings.models_dir / "gpt-sovits/sonicforge-gpt-sovits.json").is_file()
            )
            gpt_models = (
                [
                    {"id": item["id"], "installed": gpt_ready}
                    for item in tts_models.model_document(settings, session)["models"]
                ]
                if settings
                else [{"id": GPT_SOVITS_MODEL, "installed": gpt_ready}]
            )
            entry["engines"] = [
                {
                    "id": "tts.qwen3",
                    "installed": ready,
                    "models": entry["models"],
                },
                {
                    "id": "tts.gpt-sovits",
                    "installed": gpt_ready,
                    "models": gpt_models,
                },
                *optional,
            ]
        tasks.append(entry)
    return {"tasks": tasks}
