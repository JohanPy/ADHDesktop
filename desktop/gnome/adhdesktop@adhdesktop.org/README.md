# ADHDesktop GNOME Shell Extension (45–48)

Optional native top-bar companion for GNOME Shell on X11 and Wayland.
It polls `adhdesktop status --json` asynchronously every 5 seconds and exposes quick actions (Day Plan, Transition Sas, Quick Capture, Step Done, Snooze +15 min, Film Mode, Preferences).

## Install

```bash
mkdir -p ~/.local/share/gnome-shell/extensions
cp -r desktop/gnome/adhdesktop@adhdesktop.org ~/.local/share/gnome-shell/extensions/
gnome-extensions enable adhdesktop@adhdesktop.org
```

On Wayland, log out and log back in once so GNOME Shell discovers the new extension.
