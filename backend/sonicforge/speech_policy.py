"""Runtime-only compatibility policy for retired synthesis engines."""
from pathlib import Path
import re

IRODORI_ENGINE = "tts.irodori"
SUPERTONIC_ENGINE = "tts.supertonic"
SUPERTONIC_RUNTIME_ID = "tts-supertonic-cpu"
SUPERTONIC_REPO = "supertone-oss-archive/supertonic-3"
RETIRED_ENGINES = frozenset({"tts.qwen3", "tts.gpt-sovits"})
_JAPANESE = re.compile(r"[ぁ-ゖァ-ヺ一-龯々〆ヵヶ]")


def japanese_text(text: str) -> bool:
    return bool(_JAPANESE.search(text))


def synthesis_language(text: str, requested: str = "auto") -> str:
    """Explicit language wins; mixed Japanese/Latin text follows its Japanese context."""
    if requested in {"ja", "en"}:
        return requested
    if japanese_text(text):
        return "ja"
    return "en" if re.search(r"[A-Za-z]", text) else "ja"


def has_owned_reference(voice, data_dir: Path) -> bool:
    """Do not inspect audio data. Only consented, locally-owned references are reusable."""
    recipe = voice.recipe or {}
    reference = recipe.get("reference_audio")
    if not voice.rights_confirmed or not isinstance(reference, str) or not reference:
        return False
    try:
        root = (data_dir / "voices").resolve()
        candidate = (data_dir / reference).resolve()
        return root.is_relative_to(data_dir.resolve()) and candidate.is_relative_to(root) and candidate.is_file()
    except (OSError, RuntimeError):
        return False
