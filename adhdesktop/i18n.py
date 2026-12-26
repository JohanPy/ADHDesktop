"""Internationalization (gettext) for ADHDesktop: en, fr, it, es, de."""

from __future__ import annotations

import gettext
import os
from pathlib import Path

DOMAIN = "adhdesktop"
LOCALE_DIR = Path(__file__).resolve().parent / "locale"

SUPPORTED_LANGUAGES = ("auto", "en", "fr", "it", "es", "de")
TRANSLATED_LANGUAGES = ("en", "fr", "it", "es", "de")

LANGUAGE_LABELS: dict[str, str] = {
    "auto": "System default",
    "en": "English",
    "fr": "Français",
    "it": "Italiano",
    "es": "Español",
    "de": "Deutsch",
}

_current_setting: str = "auto"
_resolved_lang: str = "en"
_translation: gettext.NullTranslations = gettext.NullTranslations()


def detect_system_language(env: dict[str, str] | None = None) -> str:
    """Resolve the system locale to one of TRANSLATED_LANGUAGES, defaulting to 'en'."""
    environ = env if env is not None else os.environ
    for var in ("ADH_LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        raw = environ.get(var, "").strip()
        if not raw:
            continue
        # LANGUAGE can be a colon-separated list like "fr_FR:en_US"
        for part in raw.split(":"):
            token = part.strip()
            if not token or token.upper() in ("C", "POSIX"):
                continue
            prefix = token.replace("-", "_").split("_", 1)[0].split(".", 1)[0].lower()
            if prefix in TRANSLATED_LANGUAGES:
                return prefix
    return "en"


def resolve_language(lang: str | None, env: dict[str, str] | None = None) -> str:
    code = (lang or "auto").strip().lower()
    if code in ("", "auto", "system"):
        return detect_system_language(env)
    prefix = code.replace("-", "_").split("_", 1)[0].lower()
    if prefix in TRANSLATED_LANGUAGES:
        return prefix
    return "en"


def set_language(lang: str = "auto", env: dict[str, str] | None = None) -> str:
    """Activate a language ('auto', 'en', 'fr', 'it', 'es', 'de'). Returns resolved code."""
    global _current_setting, _resolved_lang, _translation
    normalized = (lang or "auto").strip().lower()
    if normalized not in SUPPORTED_LANGUAGES:
        normalized = "auto"
    resolved = resolve_language(normalized, env=env)
    _current_setting = normalized
    _resolved_lang = resolved
    if LOCALE_DIR.exists():
        _translation = gettext.translation(
            DOMAIN,
            localedir=str(LOCALE_DIR),
            languages=[resolved],
            fallback=True,
        )
    else:
        _translation = gettext.NullTranslations()
    return resolved


def get_language() -> str:
    """Return the active resolved 2-letter language code."""
    return _resolved_lang


def get_language_setting() -> str:
    """Return the configured language setting ('auto' or a 2-letter code)."""
    return _current_setting


def _(message: str) -> str:
    return _translation.gettext(message)


def ngettext(singular: str, plural: str, n: int) -> str:
    return _translation.ngettext(singular, plural, n)


# Initialize from system environment on import.
set_language("auto")
