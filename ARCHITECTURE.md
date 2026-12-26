# Architecture — `adhdesktop` v1.0.0

Concise engineering reference for maintainers and contributors.

## Design Goals

1. **Zero mandatory cloud**: Works fully locally; Nextcloud CalDAV and Notes are strictly optional.
2. **Pure, testable core**: All state machines and engines (`scheduler.py`, `day_plan.py`, `reservoir.py`, `discovery.py`, `notes_bridge.py`, `time_log.py`, `desktop_env.py`) avoid mandatory GTK/D-Bus imports so CI runs headlessly in ~1 second.
3. **Cross-desktop Linux native**: Supports Cinnamon (X11), GNOME (Wayland & X11), and KDE Plasma (Wayland & X11) through a clean abstraction layer and multi-backend tray.
4. **Full i18n**: Source strings are English wrapped in `_()`; `en`, `fr`, `it`, `es`, `de` catalogs are compiled via `scripts/compile_locales.py`.

## Module Overview (`adhdesktop/`)

| File | Responsibility |
| :--- | :--- |
| `__init__.py` | `APP_NAME = "ADHDesktop"`, `APP_ID = "org.adhdesktop.ADHDesktop"`, `__version__ = "1.0.0"`. |
| `i18n.py` | `gettext` manager (`auto`, `en`, `fr`, `it`, `es`, `de`), live `set_language()`, `ADH_LANG`/`LANGUAGE`/`LC_ALL`/`LANG` resolution. |
| `config.py` | `Config`, `DayPlanConfig`, `FeaturesConfig`, `ReservoirConfig`, TOML serialization, atomic `0600` writes, non-destructive `migrate_legacy_paths()` from legacy `coupure` XDG dirs. |
| `desktop_env.py` | DE & session detection (`cinnamon`/`gnome`/`kde`/`other` × `x11`/`wayland`), default editor & keyboard settings detection, `WarmFilterController` (`xrandr`, GNOME Night Light with gsettings snapshot/restore, KDE KWin NightLight/NightColor preview), D-Bus idle monitoring, `lock_session()`, `subscribe_screensaver_signals()`, KDE KWin Wayland workspace helpers. |
| `tray.py` | Multi-backend tray icon (`XAppTrayBackend`, `AppIndicatorTrayBackend`, pure `Gio.DBus` `DbusSNITrayBackend` implementing `org.kde.StatusNotifierItem` + `com.canonical.dbusmenu`, `GtkStatusIconTrayBackend`, `NullTrayBackend`) + pure `format_tray_label()` and `build_dbusmenu_tree()`. |
| `actions.py` | `SystemActions` (libnotify with actions cap 20, warm filter delegation, MPRIS/`pactl` media & call detection, 64-bit safe X11/libXss ctypes, atomic idea parking writes, deferred browser launch) and `DryRunActions`. |
| `nextcloud_auth.py` | Nextcloud **Login Flow v2** browser authorization. |
| `calendar_sync.py` | Optional primary break CalDAV sync (`events.json`) + read-only secondary busy calendar (`busy_events.json`), RFC 5545 filtering, `merge_intervals()`. |
| `scheduler.py` | Pure sovereign state machine `CoupureScheduler` (pre-landing warm ramp, parking landing, lock, anti-relapse relock, snooze, single-event Film Mode, quick breaks). |
| `day_plan.py` | Pure `DayPlanEngine`: budget calculation, `projected_overflow`, 3 stop profiles (`urgent`, `focus`, `reportable`), tunnel subtasks, 5-min ignition, urgent interrupt preview, evening recap notification, buffer timer, AFK/sleep/Film Mode guards. |
| `discovery.py` | Pure `DiscoveryEngine` (9 progressive steps, dynamic `_()` labels, `FEATURE_PACKS`, anti-nag cooldown `>= 2 d`, snooze +4 d, dismiss, reset, early `time_calibration` offer at 3 logs). |
| `reservoir.py` | Pure `ReservoirEngine` (`tasks.json`, `schema_version: 1`), 4 generic templates, 3 singleton recurrences, `get_suggestions()`, calm stalled section, delta + bidirectional subtask sync. |
| `notes_bridge.py` | Conflict-free Nextcloud Notes bridge (`inbox-tasks.md` import with mtime guard, idempotent read-only `tasks-overview.md` export). |
| `time_log.py` | Passive append-only `time_log.jsonl` (dedup by `log_key`, excludes routines / `< 5m` / uncategorized quick timers / `2h+` from ratio) and neutral median + P25–P75 calibration. |
| `ui_style.py` | Shared GTK3 CSS singleton compatible with light and dark themes + pill badge helpers + Escape-to-close helper. |
| `preferences_ui.py` | 5-tab GTK3 window: Dashboard, Nextcloud (optional), Preferences (incl. language selector & cross-DE warm filter preview), Planning & Contexts (cross-DE keyboard shortcuts), and ✨ Discovery (progress bar, feature packs, reset). |
| `sas_ui.py` | `DayPlanWindow`, `QuickTaskDialog`, `TransitionSasWindow`, `QuickCaptureDialog`, `EveningRecapWindow`. |
| `reservoir_ui.py` | 3-tab `ReservoirWindow` (To triage, Backlog, Templates & Recurrences). |
| `ipc.py` | Unix socket JSON-lines IPC server/client (`$XDG_RUNTIME_DIR/adhdesktop.sock`, mode `0600`). |
| `daemon.py` | Single-instance `fcntl.flock`, GTK/GLib orchestration, multi-DE ScreenSaver + `login1.PrepareForSleep`, idle polling, 1 s buffer tick, debounced overview export, IPC dispatch. |
| `simulator.py` | Deterministic headless scenarios (`--fast`, `--day-plan --fast`, `--phase2 --fast`, `--phase3 --fast`). |
| `cli.py` | Entry point for `adhdesktop` (alias: `adhdesk`). |

## Optional Desktop Companions (`desktop/`)

- `desktop/gnome/adhdesktop@adhdesktop.org/`: GNOME Shell 45–48 ESM extension polling `adhdesktop status --json` asynchronously.
- `desktop/kde/org.adhdesktop.plasmoid/`: KDE Plasma 6 KPackage widget displaying live status and quick actions.
- `desktop/org.adhdesktop.ADHDesktop.{svg,desktop,metainfo.xml}` & `desktop/adhdesktop.service`.

## Core Invariants

1. **Break priority**: `CoupureScheduler` always wins; no task can delay a break.
2. **Warm filter exclusivity**: Screen warmth changes are used only for break pre-landing / active breaks, and GNOME Night Light settings are always restored from snapshot.
3. **Durable vs cache**: `tasks.json`, `discovery_state.json`, and `time_log.jsonl` live in `~/.local/share/adhdesktop/`; ephemeral caches live in `~/.cache/adhdesktop/`.
4. **Atomic writes & secrets**: All config/state/note writes use `mkstemp` + `os.replace`; `config.toml` stays `0600` outside Git.
5. **Non-destructive migration**: Legacy `~/.config/coupure/` files are copied only when the new paths do not exist yet.
