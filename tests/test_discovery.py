"""Tests unitaires du système de Découverte guidée unifié (9 étapes, discovery.py)."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from adhdesktop.config import FeaturesConfig
from adhdesktop.discovery import DISCOVERY_STEPS, FEATURE_PACKS, DiscoveryEngine, load_discovery_state


def test_unified_9_steps_order_and_prerequisites():
    assert [s.feature_key for s in DISCOVERY_STEPS] == [
        "ignition_5min",
        "subtasks_tunnel",
        "quick_capture",
        "reservoir",
        "notes_bridge",
        "templates_recurrences",
        "routines_bar",
        "evening_recap",
        "time_calibration",
    ]
    by_key = {s.feature_key: s for s in DISCOVERY_STEPS}
    assert by_key["notes_bridge"].requires == ("reservoir",)
    assert by_key["templates_recurrences"].requires == ("reservoir",)
    assert by_key["ignition_5min"].requires == ()


def test_discovery_progression_anti_harassment_snooze_and_dismiss(tmp_path):
    tz = ZoneInfo("Europe/Paris")
    path = tmp_path / "discovery_state.json"
    eng = DiscoveryEngine(state_path=path)
    feats = FeaturesConfig()

    # Jour 1 : propose ignition_5min
    d1 = datetime(2026, 12, 1, 9, 0, tzinfo=tz)
    assert eng.record_active_day(d1) is True
    assert eng.record_active_day(d1) is False
    offer = eng.get_next_offer(feats, now=d1)
    assert offer is not None and offer.feature_key == "ignition_5min"

    # Supprimé pendant tâche active / Coupure / Mode Film / Journée libre
    assert eng.get_next_offer(feats, now=d1, suppressed=True) is None

    # Snooze +4 jours
    eng.snooze_feature("ignition_5min", days=4, now=d1)
    assert eng.get_next_offer(feats, now=d1 + timedelta(days=1)) is None
    assert eng.get_next_offer(feats, now=d1 + timedelta(days=3)) is None
    assert eng.get_next_offer(feats, now=d1 + timedelta(days=4)).feature_key == "ignition_5min"

    # Dismiss -> respecte délai anti-harcèlement >= 2j avant d'offrir subtasks_tunnel
    eng.dismiss_feature("ignition_5min", now=d1 + timedelta(days=4))
    eng.record_active_day(d1 + timedelta(days=5))
    eng.record_active_day(d1 + timedelta(days=6))
    assert eng.get_next_offer(feats, now=d1 + timedelta(days=5)) is None
    next_offer = eng.get_next_offer(feats, now=d1 + timedelta(days=6))
    assert next_offer is not None and next_offer.feature_key == "subtasks_tunnel"

    reloaded = load_discovery_state(path)
    assert "ignition_5min" in reloaded.dismissed_features


def test_discovery_time_calibration_early_offer_and_requires():
    tz = ZoneInfo("Europe/Paris")
    eng = DiscoveryEngine()
    base = datetime(2026, 12, 1, 9, 0, tzinfo=tz)
    eng.record_active_day(base)

    # Active toutes les étapes précédentes sauf time_calibration
    feats = FeaturesConfig(
        ignition_5min=True,
        subtasks_tunnel=True,
        quick_capture=True,
        reservoir=True,
        notes_bridge=True,
        templates_recurrences=True,
        routines_bar=True,
        evening_recap=True,
        time_calibration=False,
    )
    # 1 jour actif et 0 log -> verrouillé
    assert eng.get_next_offer(feats, now=base, completed_logs=0) is None
    # Dès 3 tâches terminées -> débloqué
    offer = eng.get_next_offer(feats, now=base, completed_logs=3)
    assert offer is not None and offer.feature_key == "time_calibration"

    # Flag global OFF -> jamais d'offre
    feats.guided_discovery = False
    assert eng.get_next_offer(feats, now=base, completed_logs=10) is None


def test_discovery_summary_reset_and_packs():
    tz = ZoneInfo("Europe/Paris")
    eng = DiscoveryEngine()
    base = datetime(2026, 12, 1, 9, 0, tzinfo=tz)
    eng.record_active_day(base)
    eng.dismiss_feature("ignition_5min", now=base)

    feats = FeaturesConfig(ignition_5min=False, reservoir=True)
    summary = eng.get_progress_summary(feats, now=base, completed_logs=2)
    assert summary["enabled_count"] == 1
    assert summary["total_count"] == 9
    assert summary["active_days_count"] == 1
    assert summary["completed_logs"] == 2
    assert summary["has_skipped"] is True

    eng.reset_dismissed_and_snoozes()
    summary2 = eng.get_progress_summary(feats, now=base, completed_logs=2)
    assert summary2["has_skipped"] is False
    assert summary2["next_offer"] is not None
    assert summary2["next_offer"].feature_key == "ignition_5min"

    # Packs cohérents
    assert set(FEATURE_PACKS.keys()) == {"essential", "focus", "all"}
    assert sum(1 for k, v in FEATURE_PACKS["all"].items() if k != "guided_discovery" and v) == 9
    assert FEATURE_PACKS["focus"]["ignition_5min"] is True
    assert FEATURE_PACKS["focus"]["subtasks_tunnel"] is True
    assert FEATURE_PACKS["focus"]["quick_capture"] is True
    assert FEATURE_PACKS["essential"]["reservoir"] is False
