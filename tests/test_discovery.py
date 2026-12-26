"""Unit tests for the progressive Guided Discovery system (Welcome + 9 2-day steps)."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from adhdesktop.config import (
    Config,
    FeaturesConfig,
    load_config,
    reset_discovery_only,
    reset_full_with_backup,
    save_config,
)
from adhdesktop.discovery import (
    CADENCE_DAYS,
    DISCOVERY_STEPS,
    FEATURE_PACKS,
    DiscoveryEngine,
    load_discovery_state,
)


def test_unified_9_steps_order_cadence_and_prerequisites():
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
    assert CADENCE_DAYS == 2
    assert [s.min_active_days_before_offer for s in DISCOVERY_STEPS] == [2, 4, 6, 8, 10, 12, 14, 16, 18]
    by_key = {s.feature_key: s for s in DISCOVERY_STEPS}
    assert by_key["notes_bridge"].requires == ("reservoir",)
    assert by_key["templates_recurrences"].requires == ("reservoir",)
    assert by_key["ignition_5min"].requires == ()
    assert all(s.short_pitch_msg for s in DISCOVERY_STEPS)


def test_day1_welcome_blocks_offers_until_completed_or_deferred():
    tz = ZoneInfo("Europe/Paris")
    eng = DiscoveryEngine()
    feats = FeaturesConfig()
    d1 = datetime(2026, 12, 1, 9, 0, tzinfo=tz)
    d2 = d1 + timedelta(days=1)

    # First run shows Welcome, never stacks a discovery offer
    assert eng.should_show_welcome(now=d1) is True
    assert eng.should_show_welcome(now=d1, suppressed=True) is False
    assert eng.get_next_offer(feats, now=d1) is None

    # Defer today hides welcome for today only
    eng.defer_welcome_today(now=d1)
    assert eng.should_show_welcome(now=d1) is False
    assert eng.should_show_welcome(now=d2) is True

    # Completing welcome unlocks normal 2-day progression (Day 1 -> no feature yet; Day 2 -> ignition_5min)
    eng.complete_welcome(now=d1)
    assert eng.should_show_welcome(now=d1) is False
    assert eng.get_next_offer(feats, now=d1) is None
    eng.record_active_day(d2)
    offer = eng.get_next_offer(feats, now=d2)
    assert offer is not None and offer.feature_key == "ignition_5min"


def test_discovery_progression_defer_today_snooze_undo_and_dismiss(tmp_path):
    tz = ZoneInfo("Europe/Paris")
    path = tmp_path / "discovery_state.json"
    eng = DiscoveryEngine(state_path=path)
    feats = FeaturesConfig()

    d1 = datetime(2026, 12, 1, 9, 0, tzinfo=tz)
    d2 = d1 + timedelta(days=1)
    d3 = d1 + timedelta(days=2)
    d4 = d1 + timedelta(days=3)

    eng.complete_welcome(now=d1)
    assert eng.record_active_day(d1) is False
    assert eng.record_active_day(d2) is True

    # Day 2 offers ignition_5min
    offer = eng.get_next_offer(feats, now=d2)
    assert offer is not None and offer.feature_key == "ignition_5min"
    assert eng.get_next_offer(feats, now=d2, suppressed=True) is None

    # "Not now" hides for today ONLY — no 2-day penalty!
    eng.defer_feature_today("ignition_5min", now=d2)
    assert eng.get_next_offer(feats, now=d2) is None
    assert eng.get_next_offer(feats, now=d3).feature_key == "ignition_5min"

    # Snooze +2 days
    eng.snooze_feature("ignition_5min", days=2, now=d3)
    assert eng.get_next_offer(feats, now=d3) is None
    assert eng.get_next_offer(feats, now=d4) is None
    assert eng.get_next_offer(feats, now=d3 + timedelta(days=2)).feature_key == "ignition_5min"

    # Snooze +7 days
    d5 = d3 + timedelta(days=2)
    eng.snooze_feature("ignition_5min", days=7, now=d5)
    assert eng.get_next_offer(feats, now=d5 + timedelta(days=6)) is None
    assert eng.get_next_offer(feats, now=d5 + timedelta(days=7)).feature_key == "ignition_5min"

    # Immediate undo defers for today without losing the feature
    d12 = d5 + timedelta(days=7)
    eng.mark_deactivated_undo("ignition_5min", now=d12)
    assert eng.get_next_offer(feats, now=d12) is None
    assert eng.get_next_offer(feats, now=d12 + timedelta(days=1)).feature_key == "ignition_5min"

    # Dismiss -> respects 2-day cooldown before offering subtasks_tunnel (once 4 active days reached)
    d13 = d12 + timedelta(days=1)
    eng.dismiss_feature("ignition_5min", now=d13)
    eng.record_active_day(d13 + timedelta(days=1))
    eng.record_active_day(d13 + timedelta(days=2))
    assert eng.get_next_offer(feats, now=d13 + timedelta(days=1)) is None
    next_offer = eng.get_next_offer(feats, now=d13 + timedelta(days=2))
    assert next_offer is not None and next_offer.feature_key == "subtasks_tunnel"

    reloaded = load_discovery_state(path)
    assert "ignition_5min" in reloaded.dismissed_features


def test_discovery_time_calibration_early_offer_and_requires():
    tz = ZoneInfo("Europe/Paris")
    eng = DiscoveryEngine()
    base = datetime(2026, 12, 1, 9, 0, tzinfo=tz)
    eng.complete_welcome(now=base)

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
    assert eng.get_next_offer(feats, now=base, completed_logs=0) is None
    offer = eng.get_next_offer(feats, now=base, completed_logs=3)
    assert offer is not None and offer.feature_key == "time_calibration"

    feats.guided_discovery = False
    assert eng.get_next_offer(feats, now=base, completed_logs=10) is None


def test_discovery_simulated_days_and_reset(tmp_path):
    tz = ZoneInfo("Europe/Paris")
    base = datetime(2026, 12, 1, 9, 0, tzinfo=tz)
    path = tmp_path / "discovery_state.json"
    eng = DiscoveryEngine(state_path=path, wall_clock=lambda: base)
    feats = FeaturesConfig()

    eng.complete_welcome()
    assert eng.get_next_offer(feats) is None

    info = eng.advance_simulated_days(2, record_active=True)
    assert info["offset"] == 2
    assert info["effective_date"] == "2026-12-03"
    assert info["active_days_count"] == 2
    assert eng.get_next_offer(feats).feature_key == "ignition_5min"

    eng.reset_all()
    assert eng.state.simulated_day_offset == 0
    assert eng.state.welcome_completed is False
    assert eng.state.active_days == []
    assert eng.should_show_welcome() is True


def test_discovery_summary_reset_and_packs():
    tz = ZoneInfo("Europe/Paris")
    eng = DiscoveryEngine()
    base = datetime(2026, 12, 1, 9, 0, tzinfo=tz)
    eng.complete_welcome(now=base)
    eng.record_active_day(base + timedelta(days=1))
    eng.dismiss_feature("ignition_5min", now=base)

    feats = FeaturesConfig(ignition_5min=False, reservoir=True)
    summary = eng.get_progress_summary(feats, now=base, completed_logs=2)
    assert summary["enabled_count"] == 1
    assert summary["total_count"] == 9
    assert summary["active_days_count"] == 2
    assert summary["completed_logs"] == 2
    assert summary["has_skipped"] is True
    assert summary["welcome_completed"] is True

    eng.reset_dismissed_and_snoozes()
    summary2 = eng.get_progress_summary(feats, now=base, completed_logs=2)
    assert summary2["has_skipped"] is False
    assert summary2["next_offer"] is not None
    assert summary2["next_offer"].feature_key == "ignition_5min"

    assert set(FEATURE_PACKS.keys()) == {"essential", "focus", "all"}
    assert sum(1 for k, v in FEATURE_PACKS["all"].items() if k != "guided_discovery" and v) == 9
    assert FEATURE_PACKS["focus"]["ignition_5min"] is True
    assert FEATURE_PACKS["focus"]["subtasks_tunnel"] is True
    assert FEATURE_PACKS["focus"]["quick_capture"] is True
    assert FEATURE_PACKS["essential"]["reservoir"] is False


def test_reset_discovery_only_and_full_with_backup(tmp_path):
    cfg_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    cache_dir = tmp_path / "cache"
    cfg_path = cfg_dir / "config.toml"
    disc_path = data_dir / "discovery_state.json"
    tasks_path = data_dir / "tasks.json"

    cfg = Config(
        caldav_url="https://cloud.example.org/remote.php/dav/calendars/u/c/",
        features=FeaturesConfig(ignition_5min=True, reservoir=True, guided_discovery=True),
    )
    save_config(cfg, cfg_path)
    data_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    tasks_path.write_text('{"tasks": [{"id": "t1"}]}', encoding="utf-8")
    (cache_dir / "day_plan.json").write_text('{"tasks": []}', encoding="utf-8")

    eng = DiscoveryEngine(state_path=disc_path)
    eng.complete_welcome()
    eng.advance_simulated_days(4, record_active=True)

    # Soft reset: preserves caldav_url & tasks.json, resets features & discovery
    reset_discovery_only(cfg_path, disc_path)
    reloaded_cfg = load_config(cfg_path)
    assert reloaded_cfg.caldav_url == cfg.caldav_url
    assert reloaded_cfg.features.ignition_5min is False
    assert reloaded_cfg.features.reservoir is False
    assert reloaded_cfg.features.guided_discovery is True
    assert tasks_path.exists()
    reloaded_disc = load_discovery_state(disc_path)
    assert reloaded_disc.welcome_completed is False
    assert reloaded_disc.active_days == []
    assert reloaded_disc.simulated_day_offset == 0

    # Full reset: backs up everything and leaves fresh default config
    backup_dir = reset_full_with_backup(cfg_dir, data_dir, cache_dir)
    assert backup_dir.exists()
    assert (backup_dir / "config.toml").exists()
    assert (backup_dir / "tasks.json").exists()
    assert (backup_dir / "day_plan.json").exists()
    assert not tasks_path.exists()
    assert not (cache_dir / "day_plan.json").exists()
    fresh_cfg = load_config(cfg_path)
    assert fresh_cfg.caldav_url == ""
    assert fresh_cfg.features.guided_discovery is True
    assert fresh_cfg.features.ignition_5min is False
