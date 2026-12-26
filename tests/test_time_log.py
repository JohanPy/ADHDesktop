"""Tests unitaires du journal passif time_log.jsonl et de la calibration neutre."""

from datetime import datetime
from zoneinfo import ZoneInfo

from adhdesktop.time_log import TimeLogStore


def test_time_log_exclusions_dedup_and_corrupted_lines(tmp_path):
    path = tmp_path / "time_log.jsonl"
    tz = ZoneInfo("Europe/Paris")
    now = datetime(2026, 12, 28, 17, 0, tzinfo=tz)
    store = TimeLogStore(path=path, wall_clock=lambda: now)

    # Exclusions : routine, quick timer sans catégorie, < 5 min
    assert store.record_completion("r1", "Pause", "Général", "reportable", 15, 15, is_routine=True) is False
    assert store.record_completion("q1", "Quick", None, "focus", 25, 20, is_quick_timer=True) is False
    assert store.record_completion("s1", "Micro", "Cours", "focus", 10, 3) is False
    assert store.record_completion("s2", "MicroEst", "Cours", "focus", 3, 10) is False

    # Entrée valide + déduplication stricte sur log_key
    assert store.record_completion("k1", "TP SQL", "Cours", "focus", 30, 45) is True
    assert store.record_completion("k1", "TP SQL", "Cours", "focus", 30, 50) is False

    # Ligne corrompue tolérée
    with path.open("a", encoding="utf-8") as fh:
        fh.write("{json cassé\n")
    assert store.completed_count() == 1


def test_calibration_percentiles_clamp_and_excludes_2h_plus(tmp_path):
    path = tmp_path / "time_log.jsonl"
    tz = ZoneInfo("Europe/Paris")
    now = datetime(2026, 12, 28, 17, 0, tzinfo=tz)
    store = TimeLogStore(path=path, wall_clock=lambda: now)

    # Seulement 2 échantillons -> None (< min_samples=3)
    store.record_completion("a1", "C1", "Cours", "focus", 30, 30, now=now)
    store.record_completion("a2", "C2", "Cours", "focus", 30, 45, now=now)
    assert store.get_calibration("Cours", 30) is None

    # 2h+ doit être exclu du ratio
    store.record_completion("big", "Gros", "Cours", "focus", 120, 200, estimated_bucket="2h+", now=now)
    assert store.get_calibration("Cours", 30) is None

    # 3e échantillon extrême -> clampé à 3.0 (ratio 300/30 = 10 -> 3.0)
    store.record_completion("a3", "C3", "Cours", "focus", 30, 300, now=now)
    hint = store.get_calibration("Cours", 30)
    assert hint is not None
    assert hint.sample_count == 3
    assert hint.median_ratio == 1.5
    assert hint.p25_ratio == 1.25
    assert hint.p75_ratio == 2.25
    assert hint.suggested_minutes == 45
    assert "Hint 'Cours'" in hint.format_neutral("Cours")

    # Stats sobres
    stats = store.compute_stats(days=30, now=now)
    assert len(stats) == 1
    assert stats[0]["category"] == "Cours"
    assert stats[0]["count"] == 4  # inclut le temps total de 2h+
