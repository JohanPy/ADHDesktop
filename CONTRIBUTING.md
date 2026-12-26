# Contributing to ADHDesktop

Thank you for helping make Linux desktops calmer and more ADHD-friendly!

## Development Setup

```bash
git clone https://github.com/adhdesktop/adhdesktop.git
cd adhdesktop
python3 -m venv --system-site-packages .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e . pytest
```

### System Packages

- **Debian / Ubuntu / Linux Mint**: `python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-notify-0.7 python3-dbus gettext`
- **Fedora**: `python3-gobject gtk3 libnotify python3-dbus gettext`
- **Arch Linux**: `python-gobject gtk3 libnotify python-dbus gettext`

## Running Tests & Simulations

```bash
.venv/bin/python -m pytest -v
.venv/bin/adhdesktop simulate --fast
.venv/bin/adhdesktop simulate --day-plan --fast
.venv/bin/adhdesktop simulate --phase2 --fast
.venv/bin/adhdesktop simulate --phase3 --fast
```

## Translations (`en`, `fr`, `it`, `es`, `de`)

We use Python `gettext` with an AST-based extractor so Python 3.12 nested f-string calls are never missed.

1. Wrap user-facing strings in `_("...")` (import from `adhdesktop.i18n`). Never translate internal IDs, CLI subcommands, JSON keys, or `[features]` keys.
2. Regenerate the template:
   ```bash
   .venv/bin/python scripts/compile_locales.py --extract
   ```
3. Update the `.po` catalogs in `adhdesktop/locale/{en,fr,it,es,de}/LC_MESSAGES/adhdesktop.po`.
4. Validate and compile `.mo` binaries:
   ```bash
   .venv/bin/python scripts/compile_locales.py --check
   ```

## Testing Across Desktops

You can test a specific tray backend using the `ADHDESKTOP_TRAY_BACKEND` environment variable:

```bash
ADHDESKTOP_TRAY_BACKEND=sni adhdesktop-daemon --dry-run
ADHDESKTOP_TRAY_BACKEND=ayatana adhdesktop-daemon --dry-run
ADHDESKTOP_TRAY_BACKEND=xapp adhdesktop-daemon --dry-run
```

## Code Style & Invariants

- Keep pure engines (`scheduler.py`, `day_plan.py`, `reservoir.py`, `discovery.py`, `notes_bridge.py`, `time_log.py`, `desktop_env.py`) free of mandatory GTK imports so they stay fast and testable in headless CI.
- Break windows (`CoupureScheduler`) always take precedence over tasks.
- The warm screen filter is reserved exclusively for break pre-landing / break windows.
- Keep commits focused and never commit personal credentials or `config.toml`.
