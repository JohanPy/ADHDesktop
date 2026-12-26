"""Unit tests for gettext internationalization across en, fr, it, es, de."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

from adhdesktop.config import default_routines
from adhdesktop.discovery import DISCOVERY_STEPS
from adhdesktop.i18n import TRANSLATED_LANGUAGES, _, detect_system_language, get_language, set_language
from adhdesktop.reservoir import default_templates

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import compile_locales as cl


def test_pot_and_all_five_catalogs_complete_and_valid():
    ast_msgids = set(cl.extract_msgids_from_source(ROOT / "adhdesktop"))
    pot_msgids = {m for m, _ in cl.parse_po_entries(cl.POT_PATH)}
    assert ast_msgids == pot_msgids, "adhdesktop.pot is out of sync with source _() calls"

    for lang in TRANSLATED_LANGUAGES:
        po_path = cl.LOCALE_DIR / lang / "LC_MESSAGES" / "adhdesktop.po"
        mo_path = cl.LOCALE_DIR / lang / "LC_MESSAGES" / "adhdesktop.mo"
        assert po_path.exists(), f"Missing .po for {lang}"
        assert mo_path.exists(), f"Missing compiled .mo for {lang}"
        errors = cl.validate_po(lang, po_path, expected_msgids=pot_msgids)
        assert not errors, f"Catalog errors for {lang}: {errors}"


def test_system_language_detection():
    assert detect_system_language({"LANG": "fr_FR.UTF-8"}) == "fr"
    assert detect_system_language({"LANG": "it_IT.UTF-8"}) == "it"
    assert detect_system_language({"LANG": "es_ES.UTF-8"}) == "es"
    assert detect_system_language({"LANG": "de_DE.UTF-8"}) == "de"
    assert detect_system_language({"LANG": "en_US.UTF-8"}) == "en"
    assert detect_system_language({"LANG": "ja_JP.UTF-8"}) == "en"
    assert detect_system_language({"LANGUAGE": "es:en", "LANG": "fr_FR.UTF-8"}) == "es"
    assert detect_system_language({"ADH_LANG": "de", "LANG": "fr_FR.UTF-8"}) == "de"


@pytest.mark.parametrize(
    "lang,expected_quit,expected_meal",
    [
        ("en", "Quit", "🍽️ Meal"),
        ("fr", "Quitter", "🍽️ Repas"),
        ("it", "Esci", "🍽️ Pasto"),
        ("es", "Salir", "🍽️ Comida"),
        ("de", "Beenden", "🍽️ Mahlzeit"),
    ],
)
def test_runtime_translations_and_dynamic_presets(lang, expected_quit, expected_meal):
    assert set_language(lang) == lang
    assert get_language() == lang
    assert _("Quit") == expected_quit

    routines = default_routines()
    assert routines[0].name == expected_meal

    templates = default_templates()
    assert len(templates) == 4
    if lang != "en":
        assert templates[0].name != "Deep Work Session"
        assert DISCOVERY_STEPS[0].title != "🚀 'Just 5 min' Ignition"
