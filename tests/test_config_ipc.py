"""Tests unitaires config (permissions 600), parking-idees.md et IPC socket."""

from datetime import datetime, timezone
import stat

from adhdesktop.actions import ensure_parking_entry, interpolate_gamma
from adhdesktop.calendar_sync import CalendarEvent
from adhdesktop.config import (
    Config,
    ContextPreset,
    DayPlanConfig,
    FeaturesConfig,
    ReservoirConfig,
    RoutinePreset,
    ThemeConfig,
    load_config,
    save_config,
    server_url_from_caldav,
)
from adhdesktop.ipc import IPCServer, acquire_instance_lock, send_command


def test_config_roundtrip_and_permissions_600(tmp_path):
    cfg_path = tmp_path / "coupure" / "config.toml"
    cfg = Config(
        caldav_url="https://cloud.example.org/remote.php/dav/calendars/alice/breaks/",
        username="alice",
        app_password="secret-app-password",
        pre_landing_minutes=25,
        warm_filter_enabled=False,
        warm_filter_ramp_minutes=8,
        media_detection_enabled=False,
    )
    save_config(cfg, cfg_path)
    mode = stat.S_IMODE(cfg_path.stat().st_mode)
    assert mode == 0o600
    assert stat.S_IMODE(cfg_path.parent.stat().st_mode) == 0o700

    loaded = load_config(cfg_path)
    assert loaded.username == "alice"
    assert loaded.app_password == "secret-app-password"
    assert loaded.pre_landing_minutes == 25
    assert loaded.warm_filter_enabled is False
    assert loaded.warm_filter_ramp_minutes == 8
    assert loaded.media_detection_enabled is False
    assert server_url_from_caldav(loaded.caldav_url) == "https://cloud.example.org"


def test_config_day_plan_roundtrip_and_v11_backcompat(tmp_path):
    cfg_path = tmp_path / "config.toml"
    # Ancien config.toml V1.1 sans section [day_plan]
    cfg_path.write_text(
        '[nextcloud]\ncaldav_url = "https://example.org/dav/"\nusername = "alice"\napp_password = "pw"\n',
        encoding="utf-8",
    )
    old = load_config(cfg_path)
    assert old.username == "alice"
    assert old.day_plan.enabled is True
    assert old.day_plan.buffer_ratio == 0.30
    assert len(old.day_plan.contexts) == 3

    # Roundtrip V1.2 complet avec contexte workspace_index=None et busy_user_email
    cfg = Config(
        username="alice",
        app_password="pw",
        day_plan=DayPlanConfig(
            enabled=True,
            buffer_ratio=0.25,
            workdays=[0, 1, 3],
            busy_calendar_url="https://example.org/dav/busy/",
            busy_user_email="alice@univ.fr",
            task_t5_minutes=4,
            buffer_minutes=5,
            afk_pause_minutes=0,
            isolation_enabled_default=False,
            browser_new_window_cmd=["firefox", "--new-window"],
            contexts=[
                ContextPreset("Cours", 0),
                ContextPreset("Libre", None),
            ],
        ),
    )
    save_config(cfg, cfg_path)
    loaded = load_config(cfg_path)
    dp = loaded.day_plan
    assert dp.buffer_ratio == 0.25
    assert dp.workdays == [0, 1, 3]
    assert dp.busy_calendar_url == "https://example.org/dav/busy/"
    assert dp.busy_user_email == "alice@univ.fr"
    assert dp.afk_pause_minutes == 0
    assert dp.isolation_enabled_default is False
    assert dp.contexts[0] == ContextPreset("Cours", 0)
    assert dp.contexts[1] == ContextPreset("Libre", None)

    # Roundtrip Phase 2 & 3 ([features] + [day_plan] + [reservoir])
    cfg2 = Config(
        day_plan=DayPlanConfig(
            ignition_minutes=6,
            ignition_auto_continue_seconds=90,
            calibration_min_samples=4,
            calibration_window_size=15,
        ),
        features=FeaturesConfig(
            reservoir=True,
            notes_bridge=True,
            templates_recurrences=False,
            routines_bar=True,
            ignition_5min=True,
            subtasks_tunnel=True,
            quick_capture=True,
            evening_recap=False,
            time_calibration=True,
            guided_discovery=False,
        ),
        reservoir=ReservoirConfig(
            notes_dir=str(tmp_path / "Notes" / "Taches"),
            inbox_min_age_seconds=90,
            default_multisession_block_minutes=50,
            themes=[ThemeConfig("Cours", "pro", "Cours"), ThemeConfig("Ménage", "domestic", None)],
            routines=[RoutinePreset("Pause", 15, "reportable", None)],
        ),
    )
    save_config(cfg2, cfg_path)
    loaded2 = load_config(cfg_path)
    assert loaded2.features.reservoir is True
    assert loaded2.features.notes_bridge is True
    assert loaded2.features.templates_recurrences is False
    assert loaded2.features.ignition_5min is True
    assert loaded2.features.subtasks_tunnel is True
    assert loaded2.features.quick_capture is True
    assert loaded2.features.evening_recap is False
    assert loaded2.features.time_calibration is True
    assert loaded2.features.guided_discovery is False
    assert loaded2.day_plan.ignition_minutes == 6
    assert loaded2.day_plan.ignition_auto_continue_seconds == 90
    assert loaded2.day_plan.calibration_min_samples == 4
    assert loaded2.day_plan.calibration_window_size == 15
    assert loaded2.reservoir.inbox_min_age_seconds == 90
    assert loaded2.reservoir.default_multisession_block_minutes == 50
    assert loaded2.reservoir.themes[1] == ThemeConfig("Ménage", "domestic", None)
    assert loaded2.reservoir.routines[0] == RoutinePreset("Pause", 15, "reportable", None)


def test_interpolate_gamma():
    assert interpolate_gamma("1.0:0.8:0.6", 0.0) == "1.0:1.0:1.0"
    assert interpolate_gamma("1.0:0.8:0.6", 0.5) == "1.000:0.900:0.800"
    assert interpolate_gamma("1.0:0.8:0.6", 1.0) == "1.000:0.800:0.600"


def test_instance_lock_prevents_double_start(tmp_path):
    lock_path = tmp_path / "coupure-oma.lock"
    first = acquire_instance_lock(lock_path)
    assert first is not None
    try:
        second = acquire_instance_lock(lock_path)
        assert second is None
    finally:
        first.close()
    third = acquire_instance_lock(lock_path)
    assert third is not None
    third.close()


def test_parking_entry_created_once_per_day_event(tmp_path):
    parking = tmp_path / "parking-idees.md"
    now = datetime(2026, 12, 24, 18, 55, tzinfo=timezone.utc)
    evt = CalendarEvent("u1", "Coupure soir", now, now)
    ensure_parking_entry(str(parking), evt, now)
    ensure_parking_entry(str(parking), evt, now)
    content = parking.read_text(encoding="utf-8")
    assert content.count("Coupure soir") == 1


def test_ipc_roundtrip(tmp_path):
    sock_path = tmp_path / "test.sock"
    server = IPCServer(lambda req: {"ok": True, "echo": req.get("command")}, socket_path=sock_path)
    server.start()
    try:
        resp = send_command("status", socket_path=sock_path)
        assert resp == {"ok": True, "echo": "status"}
    finally:
        server.stop()
    assert not sock_path.exists()


def test_ipc_survives_non_serializable_response(tmp_path):
    sock_path = tmp_path / "resilience.sock"

    def handler(req: dict) -> dict:
        if req.get("command") == "bad":
            return {"ok": True, "bad": object()}
        return {"ok": True, "pong": True}

    server = IPCServer(handler, socket_path=sock_path)
    server.start()
    try:
        bad_resp = send_command("bad", socket_path=sock_path)
        assert bad_resp["ok"] is False
        ping_resp = send_command("ping", socket_path=sock_path)
        assert ping_resp == {"ok": True, "pong": True}
    finally:
        server.stop()


def test_reset_full_with_backup_permissions_700(tmp_path):
    from adhdesktop.config import reset_full_with_backup

    cfg_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    cache_dir = tmp_path / "cache"
    save_config(Config(username="alice", app_password="secret"), cfg_dir / "config.toml")

    backup_dir = reset_full_with_backup(cfg_dir, data_dir, cache_dir)
    assert stat.S_IMODE(backup_dir.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(backup_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE((backup_dir / "config.toml").stat().st_mode) == 0o600
    assert stat.S_IMODE((cfg_dir / "config.toml").stat().st_mode) == 0o600
