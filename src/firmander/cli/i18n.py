"""Message translation; durable JSON fields and YAML keys stay in English."""

from __future__ import annotations

from gettext import NullTranslations, translation
from pathlib import Path
import os

_current = NullTranslations()


def configure(language: str) -> None:
    global _current
    if language == "auto":
        raw = os.getenv("LC_ALL") or os.getenv("LC_MESSAGES") or os.getenv("LANG") or "en"
        language = raw.split(".")[0].split("_")[0].lower()
    localedir = Path(__file__).resolve().parents[1] / "locale"
    _current = translation("firmander", localedir=str(localedir), languages=[language], fallback=True)


def tr(text: str) -> str:
    return _current.gettext(text)
