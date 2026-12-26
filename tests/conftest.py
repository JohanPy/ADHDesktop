"""Shared pytest fixtures for ADHDesktop."""

from __future__ import annotations

import pytest

from adhdesktop.i18n import set_language


@pytest.fixture(autouse=True)
def _force_english_locale():
    """Keep all unit tests deterministic regardless of host LANG."""
    set_language("en")
    yield
    set_language("en")
