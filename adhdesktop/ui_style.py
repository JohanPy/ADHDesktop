"""Design system GTK3 partagé (singleton CSS, compatible thèmes clairs et sombres Cinnamon)."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

_CSS_INSTALLED = False

_APP_CSS = b"""
.card {
    background-color: alpha(currentColor, 0.04);
    border: 1px solid alpha(currentColor, 0.14);
    border-radius: 8px;
    padding: 8px 10px;
}
.card-active {
    background-color: rgba(28, 113, 216, 0.10);
    border: 1px solid rgba(28, 113, 216, 0.35);
    border-left: 4px solid #1c71d8;
    border-radius: 8px;
    padding: 10px 12px;
}
.discovery-banner {
    background-color: rgba(145, 65, 172, 0.10);
    border: 1px solid rgba(145, 65, 172, 0.30);
    border-left: 4px solid #9141ac;
    border-radius: 8px;
    padding: 10px 12px;
}
.discovery-toast {
    background-color: rgba(38, 162, 105, 0.13);
    border: 1px solid rgba(38, 162, 105, 0.38);
    border-left: 4px solid #26a269;
    border-radius: 8px;
    padding: 8px 12px;
}
.welcome-banner {
    background-color: rgba(28, 113, 216, 0.10);
    border: 1px solid rgba(28, 113, 216, 0.32);
    border-left: 4px solid #1c71d8;
    border-radius: 8px;
    padding: 10px 12px;
}
.guided-highlight {
    border: 2px solid #9141ac;
    border-radius: 6px;
    box-shadow: 0 0 0 2px rgba(145, 65, 172, 0.25);
}
.test-bar {
    background-color: rgba(230, 97, 0, 0.12);
    border: 1px dashed rgba(230, 97, 0, 0.45);
    border-radius: 6px;
    padding: 5px 10px;
}
.budget-ok progressbar progress, progressbar.budget-ok progress {
    background-color: #26a269;
}
.budget-warn progressbar progress, progressbar.budget-warn progress {
    background-color: #e66100;
}
.overflow-badge {
    color: #c01c28;
    font-weight: bold;
    font-size: 0.9em;
}
.banner-allday {
    background-color: rgba(28, 113, 216, 0.12);
    border: 1px solid rgba(28, 113, 216, 0.25);
    border-radius: 6px;
    padding: 6px 10px;
}
.banner-warn {
    background-color: rgba(230, 97, 0, 0.14);
    border: 1px solid rgba(230, 97, 0, 0.32);
    border-radius: 6px;
    padding: 6px 10px;
}
.badge-ready {
    background-color: rgba(145, 65, 172, 0.18);
    border-radius: 10px;
    padding: 2px 8px;
    font-size: 0.85em;
    font-weight: bold;
}
.badge-active {
    background-color: rgba(38, 162, 105, 0.18);
    border-radius: 10px;
    padding: 2px 8px;
    font-size: 0.85em;
    font-weight: bold;
}
.badge-locked {
    background-color: alpha(currentColor, 0.08);
    border-radius: 10px;
    padding: 2px 8px;
    font-size: 0.85em;
}
.badge-muted {
    background-color: alpha(currentColor, 0.06);
    border-radius: 10px;
    padding: 2px 8px;
    font-size: 0.85em;
}
.step-num-badge {
    background-color: alpha(currentColor, 0.12);
    border-radius: 12px;
    padding: 2px 8px;
    font-weight: bold;
    font-size: 0.9em;
}
.kbd-hint {
    opacity: 0.65;
    font-size: 0.85em;
}
"""


def install_app_css() -> None:
    """Installe le CSS partagé une seule fois par processus (zéro fuite de provider)."""
    global _CSS_INSTALLED
    if _CSS_INSTALLED:
        return
    screen = Gdk.Screen.get_default()
    if screen is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_APP_CSS)
    Gtk.StyleContext.add_provider_for_screen(
        screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _CSS_INSTALLED = True


def make_pill_label(text: str, css_class: str) -> Gtk.Label:
    lbl = Gtk.Label(label=text)
    lbl.get_style_context().add_class(css_class)
    lbl.set_valign(Gtk.Align.CENTER)
    return lbl


def add_escape_close(window: Gtk.Window) -> None:
    """Permet de fermer proprement une fenêtre avec la touche Échap."""
    def _on_key(_win, event) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            window.destroy()
            return True
        return False

    window.connect("key-press-event", _on_key)
