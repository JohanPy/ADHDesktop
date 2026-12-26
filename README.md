# ADHDesktop

**Calm, ADHD-friendly focus blocks, break protection, and day planning for Linux desktops.**

[English](README.md) · [Français](README.fr.md)

ADHDesktop helps you **start tasks without friction**, **keep track of only the current micro-step**, **protect your breaks and evenings**, and **discover optional tools one at a time** — without clutter, guilt, or scores.

It works completely **locally** out of the box, and optionally connects to **Nextcloud Calendar** (Login Flow v2 / CalDAV) and **Nextcloud Notes**.

---

## Desktop Compatibility

| Desktop Environment | Session | System Tray | Warm Screen Filter | Idle (AFK) Detection | Session Lock | Native Companion |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Cinnamon** | X11 | `XApp.StatusIcon` (native) | `xrandr` gamma ramp | `libXss` / `xprintidle` | `loginctl` / `cinnamon-screensaver-command` | Built-in XApp icon |
| **GNOME** | Wayland & X11 | `AyatanaAppIndicator3` / `AppIndicator3` / SNI | GNOME Night Light (`gsettings` snapshot/restore) | `org.gnome.Mutter.IdleMonitor` D-Bus | `loginctl` / `org.gnome.ScreenSaver` | [GNOME Shell 45–48 extension](desktop/gnome/adhdesktop@adhdesktop.org/README.md) |
| **KDE Plasma** | Wayland & X11 | Native D-Bus `StatusNotifierItem` + `dbusmenu` | KWin `NightLight` / `NightColor` preview | `org.freedesktop.ScreenSaver` D-Bus | `loginctl` / `qdbus6` / `gdbus` | [KDE Plasma 6 Plasmoid](desktop/kde/org.adhdesktop.plasmoid/README.md) |

---

## Supported Languages (`en`, `fr`, `it`, `es`, `de`)

- **English** (`en`) — default source language
- **Français** (`fr`)
- **Italiano** (`it`)
- **Español** (`es`)
- **Deutsch** (`de`)

Select **System default** (`auto`) or any language directly in **Preferences → Language**, or set `language = "fr"` under `[general]` in `~/.config/adhdesktop/config.toml`. You can also override it per command with `ADH_LANG=es adhdesktop --help`.

---

## Quick Install

### 1. System packages

- **Debian / Ubuntu / Linux Mint**:
  ```bash
  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-notify-0.7 python3-dbus gettext
  ```
  *(Optional on GNOME)*: `sudo apt install gir1.2-ayatanaappindicator3-0.1`
- **Fedora**:
  ```bash
  sudo dnf install python3-gobject gtk3 libnotify python3-dbus gettext
  ```
- **Arch Linux**:
  ```bash
  sudo pacman -S python-gobject gtk3 libnotify python-dbus gettext
  ```

### 2. Install ADHDesktop

```bash
git clone https://github.com/adhdesktop/adhdesktop.git
cd adhdesktop
./scripts/install.sh --autostart
```

Optional flags for `./scripts/install.sh`:
- `--with-gnome-extension` — installs the GNOME Shell 45–48 top-bar companion
- `--with-kde-plasmoid` — installs the KDE Plasma 6 panel widget
- `--systemd` — installs and enables the `systemd --user` service
- `--autostart` — enables XDG session autostart

Uninstall cleanly with `./scripts/uninstall.sh` (preserves your config and task history).

---

## 9 Progressive Features (`[features]`)

Everything starts calm and minimal: only `guided_discovery = true` is enabled by default. You can unlock features one at a time via the guided banner, **Preferences → ✨ Discovery** (including **Essential**, **Focus Pack**, and **Enable all** presets), or `adhdesktop feature enable <name>`.

| Order | Flag `[features]` | Purpose | Prerequisite |
| :---: | :--- | :--- | :--- |
| 1 | `ignition_5min` | **'Just 5 min'** low-friction start (continues silently after grace period) | — |
| 2 | `subtasks_tunnel` | **Tunnel-mode subtasks** (`1/4` in tray, `✅ Step done`, Backlog sync) | — |
| 3 | `quick_capture` | **1-line quick capture** (idea parking, save for tomorrow, urgent interrupt with impact preview) | — |
| 4 | `reservoir` | **Task Backlog** (`tasks.json`) + filtered **Suggestions** + calm stalled section | — |
| 5 | `notes_bridge` | Conflict-free **Nextcloud Notes** bridge (`inbox-tasks.md` / read-only `tasks-overview.md`) | `reservoir` |
| 6 | `templates_recurrences` | **4 one-click templates** + **3 singleton recurrences** (no guilt-inducing overdue piles) | `reservoir` |
| 7 | `routines_bar` | **1-click routines** (`🍽️ Meal 45m`, `☕ Break 15m`, `🧹 Quick Tidy 20m`) | — |
| 8 | `evening_recap` | **30 s evening micro-recap** (factual, zero scores) + 1-click defer | — |
| 9 | `time_calibration` | **Neutral time calibration** (median + P25–P75 range from passive `time_log.jsonl`) | — |

> **Core invariants**: Break windows (`CoupureScheduler`) always take precedence over tasks, and the warm screen filter is reserved exclusively for breaks.

---

## Recommended Keyboard Shortcuts

Open **Preferences → Planning & Contexts** to copy these commands and open your desktop's keyboard settings directly:

| Command | Action |
| :--- | :--- |
| `adhdesktop capture` | 1-line quick capture |
| `adhdesktop urgent` | Urgent interrupt with impact preview |
| `adhdesktop sas` | Open Transition Sas |
| `adhdesktop step-done` | Check current tunnel step |

---

## CLI Reference (`adhdesktop` / `adhdesk`)

```bash
# Breaks & status
adhdesktop status [--json]
adhdesktop snooze [15|30] | film [--cancel] | quick [20] [--duration 30]
adhdesktop sync | open-parking | prefs | login

# Day Plan & focus
adhdesktop plan | sas | task-done | isolation [on|off]
adhdesktop quick-task [25] [--profile focus] [--title "..."] [--ignition]
adhdesktop task-add "Title" [--profile urgent|focus|reportable] [--minutes 30] [--start] [--ignition]

# Backlog, Notes & progressive features
adhdesktop reservoir | inbox-sync | inbox-clear | export-overview
adhdesktop inbox-add "Idea #work 30m"
adhdesktop routine break
adhdesktop features
adhdesktop feature enable|disable <name>

# Capture, calibration & recap
adhdesktop step-done | capture | urgent | recap
adhdesktop stats [--days 30] [--json]

# Safe headless simulations (no session lock or screen filter changes)
adhdesktop simulate --fast
adhdesktop simulate --day-plan --fast
adhdesktop simulate --phase2 --fast
adhdesktop simulate --phase3 --fast
```

---

## Data Locations & Privacy

| Purpose | Path |
| :--- | :--- |
| Config (mode `0600`) | `~/.config/adhdesktop/config.toml` |
| Durable data (XDG Data) | `~/.local/share/adhdesktop/{tasks.json,discovery_state.json,time_log.jsonl}` |
| Ephemeral caches | `~/.cache/adhdesktop/{events,busy_events,state,day_plan}.json` |
| Idea parking (default) | `~/Documents/ADHDesktop/idea-parking.md` |
| Nextcloud Notes (optional) | `~/Documents/ADHDesktop/Notes/Tasks/{inbox-tasks,tasks-overview}.md` |

No telemetry, no cloud account required. Existing local configurations under `~/.config/coupure/` are migrated non-destructively on first launch.

## License

Licensed under the **GNU General Public License v3.0 or later (`GPL-3.0-or-later`)** — see [LICENSE](LICENSE).
