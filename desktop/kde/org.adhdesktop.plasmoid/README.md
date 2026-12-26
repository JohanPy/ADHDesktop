# ADHDesktop KDE Plasma 6 Plasmoid

Optional native panel widget for KDE Plasma 6 (X11 and Wayland).
It displays the live timer/label from `adhdesktop status --json` and provides one-click buttons for Day Plan, Transition Sas, Quick Capture, Step Done, Snooze +15m, Film Mode, and Preferences.

## Install

```bash
kpackagetool6 -t Plasma/Applet -i desktop/kde/org.adhdesktop.plasmoid
```

Then right-click your Plasma panel → **Add Widgets…** → search for **ADHDesktop**.

Note: the main daemon also ships a native zero-dependency D-Bus `StatusNotifierItem` + `com.canonical.dbusmenu` tray icon that works out of the box in KDE Plasma without installing the Plasmoid.
