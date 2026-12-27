"""Regression tests for CLI validation and JSON-serializable discovery summaries."""

from __future__ import annotations

import json

from adhdesktop import cli
from adhdesktop.config import FeaturesConfig
from adhdesktop.discovery import DiscoveryEngine, serialize_progress_summary


def test_cli_discovery_sim_advance_invalid_number_returns_2(capsys):
    rc = cli.main(["discovery-sim", "advance", "notanumber"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "notanumber" in err


def test_serialize_progress_summary_is_json_serializable():
    engine = DiscoveryEngine()
    summary = engine.get_progress_summary(FeaturesConfig())
    clean = serialize_progress_summary(summary)
    assert "steps" not in clean
    dumped = json.dumps({"ok": True, "summary": clean})
    parsed = json.loads(dumped)
    assert parsed["ok"] is True
    assert parsed["summary"]["total_count"] == 9
    assert parsed["summary"]["next_offer"] is None
