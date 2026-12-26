#!/usr/bin/env bash
set -euo pipefail

APP_ID="org.adhdesktop.ADHDesktop"
INSTALL_ROOT="${XDG_DATA_HOME:-$HOME/.local/share}/adhdesktop"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
EXT_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/adhdesktop@adhdesktop.org"

echo "==> Stopping running daemon (if any)..."
pkill -f "adhdesktop-daemon" 2>/dev/null || true

if [ -f "$SYSTEMD_USER_DIR/adhdesktop.service" ]; then
    systemctl --user disable --now adhdesktop.service 2>/dev/null || true
    rm -f "$SYSTEMD_USER_DIR/adhdesktop.service"
    systemctl --user daemon-reload 2>/dev/null || true
fi

rm -f "$BIN_DIR/adhdesktop" "$BIN_DIR/adhdesk" "$BIN_DIR/adhdesktop-daemon"
rm -f "$APPS_DIR/$APP_ID.desktop" "$AUTOSTART_DIR/$APP_ID.desktop" "$ICONS_DIR/$APP_ID.svg"
rm -rf "$INSTALL_ROOT/venv"

if [ -d "$EXT_DIR" ]; then
    rm -rf "$EXT_DIR"
    echo "==> Removed GNOME Shell extension."
fi

if command -v kpackagetool6 >/dev/null 2>&1; then
    kpackagetool6 -t Plasma/Applet -r org.adhdesktop.plasmoid 2>/dev/null || true
fi

echo "==> ADHDesktop binaries and desktop files removed."
echo "    Your config (~/.config/adhdesktop) and tasks (~/.local/share/adhdesktop) were kept."
