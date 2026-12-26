# Changelog

All notable changes to **ADHDesktop** will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] — 2026-12-26

### Added
- Public release as **ADHDesktop** (`org.adhdesktop.ADHDesktop`) under **GPL-3.0-or-later**.
- Multi-desktop abstraction layer (`adhdesktop/desktop_env.py`) supporting **Cinnamon**, **GNOME**, and **KDE Plasma** on both **X11** and **Wayland**:
  - Cross-desktop warm filter (`xrandr`, GNOME Night Light with exact gsettings snapshot/restore, KDE KWin NightLight/NightColor preview).
  - Cross-desktop idle detection (Mutter IdleMonitor, KDE ScreenSaver D-Bus, X11 `libXss` / `xprintidle`).
  - Cross-desktop session lock and ScreenSaver D-Bus listeners.
  - Cross-desktop virtual desktop switching (EWMH X11, KDE KWin Wayland).
- Multi-backend system tray (`adhdesktop/tray.py`): `XApp.StatusIcon`, `AyatanaAppIndicator3` / `AppIndicator3`, pure `Gio.DBus` `org.kde.StatusNotifierItem` + `com.canonical.dbusmenu`, `Gtk.StatusIcon`, and headless `null` fallback.
- Full internationalization (`gettext`) in **5 languages**: English (`en`), French (`fr`), Italian (`it`), Spanish (`es`), and German (`de`), with AST-based `.pot` extractor and strict validator (`scripts/compile_locales.py`).
- Optional native **GNOME Shell 45–48** extension (`desktop/gnome/adhdesktop@adhdesktop.org/`).
- Optional native **KDE Plasma 6** Plasmoid (`desktop/kde/org.adhdesktop.plasmoid/`).
- Freedesktop desktop entry, SVG icon, AppStream metainfo, `systemd --user` unit, and `scripts/install.sh` / `scripts/uninstall.sh`.
- Core ADHD-friendly workflow: break scheduler (Film Mode, snooze, quick breaks, pre-landing warm ramp, idea parking), 3-speed Day Plan with Transition Sas, and 9 progressive opt-in features (`ignition_5min`, `subtasks_tunnel`, `quick_capture`, `reservoir`, `notes_bridge`, `templates_recurrences`, `routines_bar`, `evening_recap`, `time_calibration`).
- Non-destructive legacy config/data migration from `~/.config/coupure/` to `~/.config/adhdesktop/`.
- GitHub Actions CI workflow (Python 3.11–3.13, locale check, tests, syntax checks, personal-data leak scan).
