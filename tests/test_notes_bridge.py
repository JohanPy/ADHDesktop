"""Tests unitaires du pont Nextcloud Notes sans conflit (notes_bridge.py)."""

from datetime import datetime
import os
import time
from zoneinfo import ZoneInfo

from adhdesktop.config import Config, FeaturesConfig, ReservoirConfig
from adhdesktop.notes_bridge import clear_inbox, export_overview, parse_inbox_line, scan_inbox
from adhdesktop.reservoir import ReservoirEngine


def _make_cfg(notes_dir: str, enabled: bool = True, min_age: int = 60) -> Config:
    return Config(
        features=FeaturesConfig(reservoir=enabled, notes_bridge=enabled),
        reservoir=ReservoirConfig(notes_dir=notes_dir, inbox_min_age_seconds=min_age),
    )


def test_parse_inbox_line_optional_tags_and_ignored_lines():
    cfg = _make_cfg("/tmp/none")
    themes = cfg.reservoir.themes
    assert parse_inbox_line("", themes) is None
    assert parse_inbox_line("# Titre", themes) is None
    assert parse_inbox_line("<!-- commentaire -->", themes) is None
    assert parse_inbox_line("---", themes) is None
    assert parse_inbox_line("- [x] déjà fait", themes) is None

    p1 = parse_inbox_line("- Fix report #work 2h+", themes)
    assert p1 is not None
    assert p1["title"] == "Fix report"
    assert p1["theme"] == "Work"
    assert p1["estimated_bucket"] == "2h+"

    # Case-insensitive matching
    p2 = parse_inbox_line("Vacuum living room #HOME 15m", themes)
    assert p2 is not None
    assert p2["theme"] == "Home"
    assert p2["estimated_bucket"] == "15m"

    # Texte nu sans aucune syntaxe
    p3 = parse_inbox_line("Appeler le dentiste", themes)
    assert p3 is not None and p3["title"] == "Appeler le dentiste" and p3["theme"] is None


def test_scan_inbox_mtime_guard_dedup_conflicts_and_safe_clear(tmp_path):
    notes_dir = tmp_path / "Notes" / "Taches"
    notes_dir.mkdir(parents=True)
    cfg = _make_cfg(str(notes_dir), enabled=True, min_age=60)
    res = ReservoirEngine(cfg)

    inbox = notes_dir / cfg.reservoir.inbox_filename
    inbox.write_text("# Inbox\n- Idée A #edt 30m\n- Idée B\n", encoding="utf-8")
    (notes_dir / "inbox-taches (conflicted copy 2026-12-28).md").write_text("x", encoding="utf-8")

    # Trop récent (< 60 s) -> ignoré
    now_ts = time.time()
    r_fresh = scan_inbox(cfg, res, now_ts=now_ts)
    assert r_fresh["skipped_too_fresh"] is True
    assert r_fresh["imported_count"] == 0
    assert len(r_fresh["conflicted_copies"]) == 1

    # Vieillir mtime > 60 s -> importe les 2 lignes
    old_mtime = now_ts - 120
    os.utime(inbox, (old_mtime, old_mtime))
    r1 = scan_inbox(cfg, res, now_ts=now_ts)
    assert r1["imported_count"] == 2
    assert len([t for t in res.state.tasks if t.status == "inbox"]) == 2

    # Rescan identique -> zéro doublon
    r2 = scan_inbox(cfg, res, now_ts=now_ts)
    assert r2["imported_count"] == 0

    # Si modifié entre le scan et clear_inbox -> refus poli + rescan
    inbox.write_text("# Inbox\n- Idée A #edt 30m\n- Idée B\n- Idée C ajoutée sur mobile\n", encoding="utf-8")
    os.utime(inbox, (old_mtime + 10, old_mtime + 10))
    ok_refused, msg = clear_inbox(cfg, res, now_ts=now_ts)
    assert ok_refused is False
    assert "modified" in msg
    assert any("Idée C" in t.title for t in res.state.tasks)

    # Maintenant mtime correspond au dernier scan -> clear autorisé
    ok_clear, _ = clear_inbox(cfg, res, now_ts=now_ts)
    assert ok_clear is True
    assert res.state.active_inbox_hashes == []


def test_export_overview_idempotent_ignoring_timestamp(tmp_path):
    notes_dir = tmp_path / "Notes" / "Taches"
    cfg = _make_cfg(str(notes_dir), enabled=True)
    res = ReservoirEngine(cfg)
    res.add_task("Préparer DS", theme="Cours", due_date="2026-12-30", next_subtasks=["Relire ch. 2"])
    dp_status = {"tasks": [{"title": "Corriger TP", "status": "active", "profile": "focus", "estimated_minutes": 45}]}

    t1 = datetime(2026, 12, 28, 9, 0, tzinfo=ZoneInfo("Europe/Paris"))
    t2 = datetime(2026, 12, 28, 10, 15, tzinfo=ZoneInfo("Europe/Paris"))

    wrote1, path = export_overview(cfg, dp_status, res.state, now=t1)
    assert wrote1 is True and path is not None and path.exists()
    content1 = path.read_text(encoding="utf-8")
    assert "Corriger TP" in content1 and "Préparer DS" in content1

    # Même contenu utile à une heure différente -> ne réécrit pas le fichier
    wrote2, _ = export_overview(cfg, dp_status, res.state, now=t2)
    assert wrote2 is False

    # Contenu modifié -> réécrit
    res.add_task("Nouvelle idée", theme="Ménage")
    wrote3, _ = export_overview(cfg, dp_status, res.state, now=t2)
    assert wrote3 is True


def test_add_inbox_item_parses_and_does_not_duplicate_on_scan(tmp_path):
    from adhdesktop.notes_bridge import add_inbox_item

    notes_dir = tmp_path / "Notes" / "Tasks"
    cfg = _make_cfg(str(notes_dir), enabled=True, min_age=0)
    res = ReservoirEngine(cfg)

    task = add_inbox_item(cfg, res, "Buy milk #home 15m")
    assert task.title == "Buy milk"
    assert task.theme == "Home"
    assert task.estimated_bucket == "15m"
    inbox_path = notes_dir / cfg.reservoir.inbox_filename
    assert inbox_path.exists()
    assert "Buy milk #home 15m" in inbox_path.read_text(encoding="utf-8")

    # Rescanning immediately must not import a duplicate
    scan_res = scan_inbox(cfg, res, now_ts=time.time() + 10)
    assert scan_res["imported_count"] == 0
    inbox_tasks = [t for t in res.state.tasks if t.status == "inbox"]
    assert len(inbox_tasks) == 1
