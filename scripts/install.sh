#!/usr/bin/env bash
set -euo pipefail

APP_ID="org.adhdesktop.ADHDesktop"
INSTALL_ROOT="${XDG_DATA_HOME:-$HOME/.local/share}/adhdesktop"
VENV_DIR="$INSTALL_ROOT/venv"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

WITH_GNOME_EXT=0
WITH_KDE_PLASMOID=0
WITH_AUTOSTART=0
WITH_SYSTEMD=0

for arg in "$@"; do
    case "$arg" in
        --with-gnome-extension) WITH_GNOME_EXT=1 ;;
        --with-kde-plasmoid) WITH_KDE_PLASMOID=1 ;;
        --autostart) WITH_AUTOSTART=1 ;;
        --systemd) WITH_SYSTEMD=1 ;;
        -h|--help)
            cat <<EOF
Usage: ./scripts/install.sh [OPTIONS]

Options:
  --with-gnome-extension   Install the optional GNOME Shell 45-48 extension
  --with-kde-plasmoid      Install the optional KDE Plasma 6 Plasmoid
  --autostart              Enable XDG autostart entry
  --systemd                Install and enable the systemd --user unit
  -h, --help               Show this help
EOF
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 1
            ;;
    esac
done

echo "==> Checking system prerequisites..."
if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 (>= 3.11) is required." >&2
    exit 1
fi
if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
    echo "Error: Python 3.11 or newer is required (found: $(python3 --version))." >&2
    exit 1
fi

if ! python3 -c "import gi" >/dev/null 2>&1; then
    echo "Warning: PyGObject (gi) is not visible to python3." >&2
    if command -v apt >/dev/null 2>&1; then
        echo "  Hint (Debian/Ubuntu/Mint): sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-notify-0.7 python3-dbus gettext" >&2
    elif command -v dnf >/dev/null 2>&1; then
        echo "  Hint (Fedora): sudo dnf install python3-gobject gtk3 libnotify python3-dbus gettext" >&2
    elif command -v pacman >/dev/null 2>&1; then
        echo "  Hint (Arch): sudo pacman -S python-gobject gtk3 libnotify python-dbus gettext" >&2
    fi
fi

echo "==> Detecting desktop environment: ${XDG_CURRENT_DESKTOP:-unknown} (${XDG_SESSION_TYPE:-unknown})"

echo "==> Creating virtual environment (with system site packages for GTK/GI)..."
mkdir -p "$INSTALL_ROOT" "$BIN_DIR" "$APPS_DIR" "$ICONS_DIR"
python3 -m venv --system-site-packages "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip >/dev/null
"$VENV_DIR/bin/pip" install "$REPO_DIR"

ln -sf "$VENV_DIR/bin/adhdesktop" "$BIN_DIR/adhdesktop"
ln -sf "$VENV_DIR/bin/adhdesk" "$BIN_DIR/adhdesk"
ln -sf "$VENV_DIR/bin/adhdesktop-daemon" "$BIN_DIR/adhdesktop-daemon"

echo "==> Installing desktop entry and icon..."
cp "$REPO_DIR/desktop/$APP_ID.svg" "$ICONS_DIR/$APP_ID.svg"
sed -e "s|^Exec=.*|Exec=$BIN_DIR/adhdesktop-daemon|" \
    -e "s|^TryExec=.*|TryExec=$BIN_DIR/adhdesktop-daemon|" \
    "$REPO_DIR/desktop/$APP_ID.desktop" > "$APPS_DIR/$APP_ID.desktop"

if [ "$WITH_AUTOSTART" -eq 1 ]; then
    mkdir -p "$AUTOSTART_DIR"
    sed -e "s|^Exec=.*|Exec=$BIN_DIR/adhdesktop-daemon|" \
        -e "s|^TryExec=.*|TryExec=$BIN_DIR/adhdesktop-daemon|" \
        "$REPO_DIR/desktop/$APP_ID.desktop" > "$AUTOSTART_DIR/$APP_ID.desktop"
    echo "==> Autostart enabled at $AUTOSTART_DIR/$APP_ID.desktop"
fi

if [ "$WITH_SYSTEMD" -eq 1 ]; then
    mkdir -p "$SYSTEMD_USER_DIR"
    cp "$REPO_DIR/desktop/adhdesktop.service" "$SYSTEMD_USER_DIR/adhdesktop.service"
    systemctl --user daemon-reload || true
    systemctl --user enable adhdesktop.service || true
    echo "==> systemd user service installed."
fi

if [ "$WITH_GNOME_EXT" -eq 1 ]; then
    EXT_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/adhdesktop@adhdesktop.org"
    mkdir -p "$(dirname "$EXT_DIR")"
    rm -rf "$EXT_DIR"
    cp -r "$REPO_DIR/desktop/gnome/adhdesktop@adhdesktop.org" "$EXT_DIR"
    echo "==> GNOME Shell extension copied to $EXT_DIR"
    echo "    Enable with: gnome-extensions enable adhdesktop@adhdesktop.org"
fi

if [ "$WITH_KDE_PLASMOID" -eq 1 ]; then
    if command -v kpackagetool6 >/dev/null 2>&1; then
        kpackagetool6 -t Plasma/Applet -i "$REPO_DIR/desktop/kde/org.adhdesktop.plasmoid" \
            || kpackagetool6 -t Plasma/Applet -u "$REPO_DIR/desktop/kde/org.adhdesktop.plasmoid"
        echo "==> KDE Plasma 6 Plasmoid installed."
    else
        echo "Warning: kpackagetool6 not found; skipping Plasmoid install." >&2
    fi
fi

echo "==> Done! Launch with: adhdesktop-daemon &"
echo "    Make sure $BIN_DIR is in your PATH."
