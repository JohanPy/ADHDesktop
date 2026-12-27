"""Unit tests for cross-desktop abstraction (Cinnamon, GNOME, KDE, X11/Wayland) and tray backends."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from adhdesktop.desktop_env import (
    DesktopInfo,
    WarmFilterController,
    detect_default_editor,
    detect_desktop_env,
    get_dbus_idle_seconds,
    interpolate_temperature,
    keyboard_settings_command,
    lock_session,
    subscribe_screensaver_signals,
)
from adhdesktop.tray import build_dbusmenu_tree, select_tray_backend


def test_detect_desktop_env_matrix():
    assert detect_desktop_env({"XDG_CURRENT_DESKTOP": "X-Cinnamon", "XDG_SESSION_TYPE": "x11"}) == DesktopInfo(
        "cinnamon", "x11"
    )
    assert detect_desktop_env({"XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "WAYLAND_DISPLAY": "wayland-0"}) == DesktopInfo(
        "gnome", "wayland"
    )
    assert detect_desktop_env({"XDG_CURRENT_DESKTOP": "KDE", "XDG_SESSION_TYPE": "wayland"}) == DesktopInfo(
        "kde", "wayland"
    )
    assert detect_desktop_env({"KDE_FULL_SESSION": "true", "DISPLAY": ":0"}) == DesktopInfo("kde", "x11")
    assert detect_desktop_env({}) == DesktopInfo("other", "unknown")


def test_detect_default_editor_and_keyboard_settings():
    assert detect_default_editor(DesktopInfo("kde", "wayland"), which=lambda c: f"/usr/bin/{c}" if c == "kate" else None) == "kate"
    assert detect_default_editor(DesktopInfo("gnome", "wayland"), which=lambda c: f"/usr/bin/{c}" if c == "gnome-text-editor" else None) == "gnome-text-editor"
    assert detect_default_editor(DesktopInfo("cinnamon", "x11"), which=lambda c: f"/usr/bin/{c}" if c == "xed" else None) == "xed"

    assert keyboard_settings_command(DesktopInfo("cinnamon", "x11"), which=lambda c: f"/usr/bin/{c}" if c == "cinnamon-settings" else None) == ["cinnamon-settings", "keyboard"]
    assert keyboard_settings_command(DesktopInfo("gnome", "wayland"), which=lambda c: f"/usr/bin/{c}" if c == "gnome-control-center" else None) == ["gnome-control-center", "keyboard"]
    assert keyboard_settings_command(DesktopInfo("kde", "wayland"), which=lambda c: f"/usr/bin/{c}" if c == "systemsettings" else None) == ["systemsettings", "kcm_keys"]


def test_lock_session_fallbacks():
    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        return SimpleNamespace(returncode=1, stderr="unavailable")

    def fake_popen(cmd, **_kwargs):
        calls.append(list(cmd))

    ok = lock_session(
        DesktopInfo("gnome", "wayland"),
        run=fake_run,
        popen=fake_popen,
        which=lambda c: f"/usr/bin/{c}" if c in ("loginctl", "gdbus") else None,
    )
    assert ok is True
    assert calls[0] == ["loginctl", "lock-session"]
    assert "org.gnome.ScreenSaver.Lock" in calls[1]


def test_warm_filter_gnome_snapshot_and_exact_restore():
    state = {
        "night-light-enabled": "false",
        "night-light-temperature": "uint32 4500",
        "night-light-schedule-automatic": "true",
        "night-light-schedule-from": "20.0",
        "night-light-schedule-to": "6.0",
    }
    initial = dict(state)

    def fake_run(cmd, **_kwargs):
        if cmd[:2] == ["gsettings", "get"]:
            return SimpleNamespace(returncode=0, stdout=state[cmd[3]] + "\n", stderr="")
        if cmd[:2] == ["gsettings", "set"]:
            state[cmd[3]] = cmd[4]
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    ctrl = WarmFilterController(
        desktop_info=DesktopInfo("gnome", "wayland"),
        run=fake_run,
        which=lambda c: "/usr/bin/gsettings" if c == "gsettings" else None,
        env={"WAYLAND_DISPLAY": "wayland-0"},
    )
    assert ctrl.apply(True, target_gamma="1.0:0.86:0.72", intensity=1.0) is True
    assert state["night-light-enabled"] == "true"
    assert state["night-light-schedule-automatic"] == "false"

    assert ctrl.restore() is True
    assert state == initial


def test_warm_filter_kde_preview_and_stop(monkeypatch):
    import sys

    fake_itf = MagicMock()
    fake_dbus_mod = SimpleNamespace(
        Interface=lambda _proxy, _iface: fake_itf,
        UInt32=lambda v: v,
    )
    monkeypatch.setitem(sys.modules, "dbus", fake_dbus_mod)

    fake_bus = MagicMock()
    ctrl = WarmFilterController(
        desktop_info=DesktopInfo("kde", "wayland"),
        session_bus_factory=lambda: fake_bus,
        env={"WAYLAND_DISPLAY": "wayland-0"},
    )
    assert ctrl.apply(True, target_gamma="1.0:0.86:0.72", intensity=0.5) is True
    fake_itf.preview.assert_called_once()
    assert ctrl.restore() is True
    fake_itf.stopPreview.assert_called_once()


def test_warm_filter_x11_xrandr():
    commands: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        commands.append(list(cmd))
        if "--listactivemonitors" in cmd:
            return SimpleNamespace(returncode=0, stdout=" 0: +*DP-1 1920/520x1080/290+0+0  DP-1\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    ctrl = WarmFilterController(
        desktop_info=DesktopInfo("cinnamon", "x11"),
        run=fake_run,
        which=lambda c: "/usr/bin/xrandr" if c == "xrandr" else None,
        env={"DISPLAY": ":0"},
    )
    assert ctrl.apply(True, target_gamma="1.0:0.86:0.72", intensity=1.0) is True
    assert ["xrandr", "--output", "DP-1", "--gamma", "1.000:0.860:0.720"] in commands
    assert ctrl.restore() is True
    assert ["xrandr", "--output", "DP-1", "--gamma", "1.0:1.0:1.0"] in commands


def test_interpolate_temperature():
    assert interpolate_temperature(0.0) == 6500
    assert interpolate_temperature(1.0, warm_temp=3500) == 3500
    assert interpolate_temperature(0.5, warm_temp=3500) == 5000


def test_dbus_idle_seconds_gnome_and_kde(monkeypatch):
    import sys

    gnome_itf = SimpleNamespace(GetIdletime=lambda: 120000)
    monkeypatch.setitem(sys.modules, "dbus", SimpleNamespace(Interface=lambda _p, _i: gnome_itf))
    assert get_dbus_idle_seconds(DesktopInfo("gnome", "wayland"), session_bus_factory=lambda: MagicMock()) == 120.0

    kde_itf = SimpleNamespace(GetSessionIdleTime=lambda: 45000)
    monkeypatch.setitem(sys.modules, "dbus", SimpleNamespace(Interface=lambda _p, _i: kde_itf))
    assert get_dbus_idle_seconds(DesktopInfo("kde", "wayland"), session_bus_factory=lambda: MagicMock()) == 45.0


def test_subscribe_screensaver_signals_deduplicates():
    handlers = []

    class FakeBus:
        def add_signal_receiver(self, handler, **_kwargs):
            handlers.append(handler)

    seen: list[bool] = []
    count = subscribe_screensaver_signals(FakeBus(), seen.append)
    assert count == 4
    handlers[0](True)
    handlers[1](True)  # duplicate across interfaces
    handlers[2](False)
    assert seen == [True, False]


def test_select_tray_backend_and_override():
    assert select_tray_backend(
        DesktopInfo("cinnamon", "x11"),
        available={"xapp": True, "ayatana": True, "sni": True},
        env={},
    ) == "xapp"
    assert select_tray_backend(
        DesktopInfo("gnome", "wayland"),
        available={"xapp": True, "ayatana": True, "sni": True},
        env={},
    ) == "ayatana"
    assert select_tray_backend(
        DesktopInfo("gnome", "wayland"),
        available={"xapp": False, "ayatana": False, "appindicator": False, "sni": True},
        env={},
    ) == "sni"
    assert select_tray_backend(
        DesktopInfo("kde", "wayland"),
        available={"xapp": True, "ayatana": True, "sni": True},
        env={},
    ) == "sni"
    assert select_tray_backend(
        DesktopInfo("gnome", "wayland"),
        available={"xapp": True, "ayatana": True, "sni": True},
        env={"ADHDESKTOP_TRAY_BACKEND": "null"},
    ) == "null"


def test_build_dbusmenu_tree():
    triggered: list[str] = []
    entries = [
        {"type": "item", "label": "Day Plan", "on_activate": lambda: triggered.append("plan")},
        {"type": "separator"},
        {"type": "check", "label": "Isolation", "checked": True, "on_activate": lambda: triggered.append("iso")},
        {
            "type": "submenu",
            "label": "Routines",
            "children": [
                {"type": "item", "label": "Break", "on_activate": lambda: triggered.append("break")},
                {"type": "item", "label": "Hidden", "visible": False, "on_activate": lambda: triggered.append("hidden")},
            ],
        },
        {"type": "item", "label": "Disabled", "enabled": False, "on_activate": lambda: triggered.append("disabled")},
    ]
    root, cbs = build_dbusmenu_tree(entries)
    assert root["id"] == 0
    assert len(root["children"]) == 5
    # Verify hidden item excluded from submenu
    submenu = root["children"][3]
    assert submenu["props"]["children-display"] == "submenu"
    assert len(submenu["children"]) == 1
    assert submenu["children"][0]["props"]["label"] == "Break"
    # Verify check item props
    assert root["children"][2]["props"]["toggle-state"] == 1
    # Verify disabled item has no registered callback
    for cb in cbs.values():
        cb()
    assert triggered == ["plan", "iso", "break"]


def test_dbus_sni_get_layout_variant_valid():
    import pytest

    glib = pytest.importorskip("gi.repository.GLib")
    from adhdesktop.tray import DbusSNITrayBackend

    root, _cbs = build_dbusmenu_tree(
        [
            {"type": "item", "label": "Day Plan", "on_activate": lambda: None},
            {"type": "separator"},
            {"type": "check", "label": "Isolation", "checked": True, "on_activate": lambda: None},
            {
                "type": "submenu",
                "label": "Quick",
                "children": [{"type": "item", "label": "15m", "on_activate": lambda: None}],
            },
        ]
    )
    backend = object.__new__(DbusSNITrayBackend)
    backend._GLib = glib
    backend._root_node = root
    backend._revision = 7

    reply = backend._build_get_layout_reply(0, -1)
    assert reply.get_type_string() == "(u(ia{sv}av))"
    unpacked = reply.unpack()
    assert unpacked[0] == 7
    assert unpacked[1][0] == 0
    assert len(unpacked[1][2]) == 4


def test_warm_filter_gnome_snapshot_persists_and_recovers_after_crash(tmp_path):
    snap_path = tmp_path / "gnome_nl_snapshot.json"
    state = {
        "night-light-enabled": "false",
        "night-light-temperature": "uint32 4800",
        "night-light-schedule-automatic": "true",
        "night-light-schedule-from": "20.0",
        "night-light-schedule-to": "6.0",
    }
    initial = dict(state)

    def fake_run(cmd, **_kwargs):
        if cmd[:2] == ["gsettings", "get"]:
            return SimpleNamespace(returncode=0, stdout=state[cmd[3]] + "\n", stderr="")
        if cmd[:2] == ["gsettings", "set"]:
            state[cmd[3]] = cmd[4]
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    ctrl1 = WarmFilterController(
        desktop_info=DesktopInfo("gnome", "wayland"),
        run=fake_run,
        which=lambda c: "/usr/bin/gsettings" if c == "gsettings" else None,
        env={"WAYLAND_DISPLAY": "wayland-0"},
        snapshot_path=snap_path,
    )
    assert ctrl1.apply(True, target_gamma="1.0:0.86:0.72", intensity=1.0) is True
    assert snap_path.exists()
    assert state["night-light-enabled"] == "true"

    # Simulate process crash (ctrl1 dropped without calling restore)
    ctrl2 = WarmFilterController(
        desktop_info=DesktopInfo("gnome", "wayland"),
        run=fake_run,
        which=lambda c: "/usr/bin/gsettings" if c == "gsettings" else None,
        env={"WAYLAND_DISPLAY": "wayland-0"},
        snapshot_path=snap_path,
    )
    assert ctrl2.recover_if_dirty() is True
    assert state == initial
    assert not snap_path.exists()
