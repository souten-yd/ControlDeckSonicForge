"""Compatibility responses for historical TTS preference and model endpoints."""
from sqlalchemy.orm import Session

from .config import Settings
from .speech_policy import IRODORI_ENGINE


class ModelPackError(ValueError):
    pass


def preferences(session: Session) -> dict:
    # Do not rewrite historical settings or model references; this is an effective view.
    return {"engine_id": IRODORI_ENGINE, "gpt_sovits_model_id": None, "gpt_sovits_voice_id": None}


def set_preference(session: Session, *, engine_id: str, model_id: str | None = None,
                   voice_id: str | None = None) -> dict:
    if engine_id != IRODORI_ENGINE or model_id or voice_id:
        raise ModelPackError("This speech engine is retired; use tts.irodori")
    return preferences(session)


def model_document(_settings: Settings, session: Session) -> dict:
    return {"models": [], "active_model_id": None}
