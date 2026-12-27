"""Multi-backend system tray for Cinnamon (XApp), GNOME (AppIndicator), and KDE (SNI/dbusmenu)."""

from __future__ import annotations

import logging
import os
from typing import Callable, Mapping

from adhdesktop.day_plan import get_current_subtask, normalize_subtasks
from adhdesktop.desktop_env import DesktopInfo, detect_desktop_env
from adhdesktop.i18n import _

logger = logging.getLogger(__name__)

_PROFILE_EMOJI = {"urgent": "🔴", "focus": "🟡", "reportable": "🟢"}
MAX_TRAY_LABEL_LEN = 30

TRAY_BACKEND_ORDER: dict[str, tuple[str, ...]] = {
    "cinnamon": ("xapp", "ayatana", "appindicator", "sni", "gtk_status_icon", "null"),
    "gnome": ("ayatana", "appindicator", "sni", "xapp", "gtk_status_icon", "null"),
    "kde": ("sni", "ayatana", "appindicator", "xapp", "gtk_status_icon", "null"),
    "other": ("ayatana", "appindicator", "sni", "xapp", "gtk_status_icon", "null"),
}


def _short_title(title: str, max_len: int) -> str:
    clean = (title or _("Task")).strip()
    if len(clean) <= max_len:
        return clean
    if max_len <= 1:
        return clean[:max_len]
    return clean[: max_len - 1].rstrip() + "…"


def format_tray_label(
    coupure_status: dict,
    day_plan_status: dict | None = None,
    features: dict | None = None,
) -> str:
    """Format the compact (~30 chars max) tray label.

    Priority: Break / Film Mode / Snooze > Buffer > 5m Ignition > Tunnel step > Task > Countdown.
    """
    c_mode = coupure_status.get("mode", "idle")
    c_label = coupure_status.get("label") or ""

    if c_mode in ("active", "film", "snoozed"):
        return c_label[:MAX_TRAY_LABEL_LEN]

    dp = day_plan_status or {}
    if dp.get("buffer_active"):
        rem_sec = max(0, int(dp.get("buffer_remaining_seconds", 0)))
        mins, secs = divmod(rem_sec, 60)
        return f"☕ {mins}:{secs:02d}"[:MAX_TRAY_LABEL_LEN]

    f_map = features or {}
    tunnel_on = bool(f_map.get("subtasks_tunnel", False))

    active = dp.get("active_task")
    if active is not None:
        title = active.get("title", _("Task"))
        step_info = get_current_subtask(active) if tunnel_on else None
        display_text = step_info[2]["text"] if step_info else title
        step_tag = f" {step_info[0]}/{step_info[1]}" if step_info else ""

        if active.get("ignition_active") and not active.get("ignition_t0_notified"):
            ign_min = max(1, int((active.get("ignition_remaining_seconds", 0) + 59) // 60))
            mid = f"{step_tag} · {ign_min}m"
            avail = max(4, MAX_TRAY_LABEL_LEN - 2 - len(mid))
            return f"🚀 {_short_title(display_text, avail)}{mid}"[:MAX_TRAY_LABEL_LEN]

        if active.get("status") == "overtime":
            over_min = max(1, int(active.get("overtime_seconds", 0) // 60))
            snoozes = int(active.get("snooze_count", 0))
            rep = f" #{snoozes}" if (active.get("profile") == "focus" and snoozes >= 2) else ""
            prefix = f"⏰ +{over_min}m{rep} · "
            avail = max(3, MAX_TRAY_LABEL_LEN - len(prefix))
            return (prefix + _short_title(display_text, avail))[:MAX_TRAY_LABEL_LEN]

        rem_min = max(1, int((active.get("budget_remaining_seconds", 0) + 59) // 60))
        right = f" | {c_label}" if (c_mode == "countdown" and c_label and not step_info) else ""
        mid = f"{step_tag} · {rem_min}m"
        avail = max(4, MAX_TRAY_LABEL_LEN - 2 - len(mid) - len(right))
        candidate = f"🎯 {_short_title(display_text, avail)}{mid}{right}"
        if len(candidate) > MAX_TRAY_LABEL_LEN:
            avail = max(3, MAX_TRAY_LABEL_LEN - 2 - len(mid))
            candidate = f"🎯 {_short_title(display_text, avail)}{mid}"
        return candidate[:MAX_TRAY_LABEL_LEN]

    return c_label[:MAX_TRAY_LABEL_LEN]


def select_tray_backend(
    desktop_info: DesktopInfo | None = None,
    available: Mapping[str, bool] | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Choose the best tray backend name for the detected desktop environment."""
    environ = env if env is not None else os.environ
    override = environ.get("ADHDESKTOP_TRAY_BACKEND", "").strip().lower()
    if override in ("xapp", "ayatana", "appindicator", "sni", "gtk_status_icon", "null"):
        return override

    info = desktop_info or detect_desktop_env(environ)
    order = TRAY_BACKEND_ORDER.get(info.de, TRAY_BACKEND_ORDER["other"])
    if available is None:
        return order[0]
    for name in order:
        if available.get(name, False):
            return name
    return "null"


def probe_available_backends() -> dict[str, bool]:
    """Probe which GI / D-Bus tray backends are usable in the current Python environment."""
    avail: dict[str, bool] = {
        "xapp": False,
        "ayatana": False,
        "appindicator": False,
        "sni": False,
        "gtk_status_icon": False,
        "null": True,
    }
    try:
        import gi

        for key, ns, ver in (
            ("xapp", "XApp", "1.0"),
            ("ayatana", "AyatanaAppIndicator3", "0.1"),
            ("appindicator", "AppIndicator3", "0.1"),
        ):
            try:
                gi.require_version(ns, ver)
                __import__(f"gi.repository.{ns}")
                avail[key] = True
            except Exception:
                pass
        try:
            gi.require_version("Gtk", "3.0")
            from gi.repository import Gio, Gtk

            avail["gtk_status_icon"] = hasattr(Gtk, "StatusIcon")
            avail["sni"] = hasattr(Gio, "bus_get_sync")
        except Exception:
            pass
    except Exception:
        pass
    return avail


def build_dbusmenu_tree(entries: list[dict]) -> tuple[dict, dict[int, Callable[[], None]]]:
    """Build a pure-Python com.canonical.dbusmenu layout dict and id->callback map.

    Each entry is a dict with keys:
      - type: "item" | "separator" | "check" | "submenu"
      - label: str
      - enabled: bool (default True)
      - checked: bool (for "check")
      - visible: bool (default True)
      - on_activate: Callable | None
      - children: list[dict] (for "submenu")
    """
    callbacks: dict[int, Callable[[], None]] = {}
    counter = {"id": 0}

    def _build_node(item: dict) -> dict | None:
        if not item.get("visible", True):
            return None
        counter["id"] += 1
        node_id = counter["id"]
        kind = item.get("type", "item")
        if kind == "separator":
            return {"id": node_id, "props": {"type": "separator", "visible": True}, "children": []}
        props: dict = {
            "label": str(item.get("label", "")),
            "enabled": bool(item.get("enabled", True)),
            "visible": True,
        }
        if kind == "check":
            props["toggle-type"] = "checkmark"
            props["toggle-state"] = 1 if item.get("checked", False) else 0
        children: list[dict] = []
        if kind == "submenu":
            props["children-display"] = "submenu"
            for child in item.get("children", []):
                built = _build_node(child)
                if built is not None:
                    children.append(built)
        cb = item.get("on_activate")
        if callable(cb) and props["enabled"]:
            callbacks[node_id] = cb
        return {"id": node_id, "props": props, "children": children}

    root_children: list[dict] = []
    for entry in entries:
        built = _build_node(entry)
        if built is not None:
            root_children.append(built)
    root = {"id": 0, "props": {"children-display": "submenu"}, "children": root_children}
    return root, callbacks


def _gtk_menu_to_entries(menu) -> list[dict]:
    """Convert a live Gtk.Menu into plain dicts consumable by build_dbusmenu_tree()."""
    from gi.repository import Gtk

    entries: list[dict] = []
    for widget in menu.get_children():
        if not widget.get_visible():
            continue
        if isinstance(widget, Gtk.SeparatorMenuItem):
            entries.append({"type": "separator"})
            continue
        sub = widget.get_submenu()
        label = widget.get_label() or ""
        enabled = bool(widget.get_sensitive())
        if sub is not None:
            entries.append(
                {
                    "type": "submenu",
                    "label": label,
                    "enabled": enabled,
                    "children": _gtk_menu_to_entries(sub),
                }
            )
        elif isinstance(widget, Gtk.CheckMenuItem):
            entries.append(
                {
                    "type": "check",
                    "label": label,
                    "enabled": enabled,
                    "checked": bool(widget.get_active()),
                    "on_activate": lambda w=widget: w.activate(),
                }
            )
        else:
            entries.append(
                {
                    "type": "item",
                    "label": label,
                    "enabled": enabled,
                    "on_activate": lambda w=widget: w.activate(),
                }
            )
    return entries


_SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="X-Ayatana-Label" type="s" access="read"/>
    <method name="Activate">
      <arg type="i" direction="in" name="x"/>
      <arg type="i" direction="in" name="y"/>
    </method>
    <method name="SecondaryActivate">
      <arg type="i" direction="in" name="x"/>
      <arg type="i" direction="in" name="y"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus"><arg type="s" name="status"/></signal>
  </interface>
</node>
"""

_DBUSMENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <method name="GetLayout">
      <arg type="i" direction="in" name="parentId"/>
      <arg type="i" direction="in" name="recursionDepth"/>
      <arg type="as" direction="in" name="propertyNames"/>
      <arg type="u" direction="out" name="revision"/>
      <arg type="(ia{sv}av)" direction="out" name="layout"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" direction="in" name="ids"/>
      <arg type="as" direction="in" name="propertyNames"/>
      <arg type="a(ia{sv})" direction="out" name="properties"/>
    </method>
    <method name="GetProperty">
      <arg type="i" direction="in" name="id"/>
      <arg type="s" direction="in" name="name"/>
      <arg type="v" direction="out" name="value"/>
    </method>
    <method name="Event">
      <arg type="i" direction="in" name="id"/>
      <arg type="s" direction="in" name="eventId"/>
      <arg type="v" direction="in" name="data"/>
      <arg type="u" direction="in" name="timestamp"/>
    </method>
    <method name="AboutToShow">
      <arg type="i" direction="in" name="id"/>
      <arg type="b" direction="out" name="needUpdate"/>
    </method>
    <signal name="LayoutUpdated">
      <arg type="u" name="revision"/>
      <arg type="i" name="parent"/>
    </signal>
  </interface>
</node>
"""


class NullTrayBackend:
    """No-op tray backend for headless sessions or tests."""

    name = "null"

    def set_icon_name(self, icon_name: str) -> None:
        pass

    def set_label(self, label: str) -> None:
        pass

    def set_tooltip(self, text: str) -> None:
        pass

    def set_menu(self, menu) -> None:
        pass

    def notify_menu_changed(self) -> None:
        pass


class XAppTrayBackend:
    """Cinnamon native tray backend via XApp.StatusIcon."""

    name = "xapp"

    def __init__(self, icon_name: str, tooltip: str) -> None:
        import gi

        gi.require_version("XApp", "1.0")
        from gi.repository import XApp

        self.icon = XApp.StatusIcon()
        self.icon.set_name("adhdesktop")
        self.icon.set_icon_name(icon_name)
        self.icon.set_tooltip_text(tooltip)
        self.icon.set_visible(True)

    def set_icon_name(self, icon_name: str) -> None:
        self.icon.set_icon_name(icon_name)

    def set_label(self, label: str) -> None:
        self.icon.set_label(label)

    def set_tooltip(self, text: str) -> None:
        self.icon.set_tooltip_text(text)

    def set_menu(self, menu) -> None:
        self.icon.set_primary_menu(menu)
        self.icon.set_secondary_menu(menu)

    def notify_menu_changed(self) -> None:
        pass


class AppIndicatorTrayBackend:
    """GNOME / cross-desktop backend via AyatanaAppIndicator3 or AppIndicator3."""

    def __init__(self, namespace: str, icon_name: str, tooltip: str) -> None:
        import gi

        gi.require_version(namespace, "0.1")
        mod = __import__(f"gi.repository.{namespace}", fromlist=[namespace])
        self.name = "ayatana" if namespace == "AyatanaAppIndicator3" else "appindicator"
        self.indicator = mod.Indicator.new(
            "adhdesktop",
            icon_name,
            mod.IndicatorCategory.APPLICATION_STATUS,
        )
        self.indicator.set_status(mod.IndicatorStatus.ACTIVE)
        self.indicator.set_title(tooltip)

    def set_icon_name(self, icon_name: str) -> None:
        self.indicator.set_icon_full(icon_name, "ADHDesktop")

    def set_label(self, label: str) -> None:
        self.indicator.set_label(label, "")

    def set_tooltip(self, text: str) -> None:
        first_line = (text or "ADHDesktop").splitlines()[0]
        self.indicator.set_title(first_line)

    def set_menu(self, menu) -> None:
        self.indicator.set_menu(menu)

    def notify_menu_changed(self) -> None:
        pass


class GtkStatusIconTrayBackend:
    """Legacy X11 fallback via Gtk.StatusIcon."""

    name = "gtk_status_icon"

    def __init__(self, icon_name: str, tooltip: str) -> None:
        from gi.repository import Gtk

        self.icon = Gtk.StatusIcon.new_from_icon_name(icon_name)
        self.icon.set_tooltip_text(tooltip)
        self.icon.set_visible(True)
        self._menu = None
        self.icon.connect("popup-menu", self._on_popup)

    def _on_popup(self, _icon, button, activate_time) -> None:
        if self._menu is not None:
            self._menu.popup(None, None, None, None, button, activate_time)

    def set_icon_name(self, icon_name: str) -> None:
        self.icon.set_from_icon_name(icon_name)

    def set_label(self, label: str) -> None:
        # Gtk.StatusIcon does not display inline text labels.
        pass

    def set_tooltip(self, text: str) -> None:
        self.icon.set_tooltip_text(text)

    def set_menu(self, menu) -> None:
        self._menu = menu

    def notify_menu_changed(self) -> None:
        pass


class DbusSNITrayBackend:
    """Pure Gio.DBus StatusNotifierItem + com.canonical.dbusmenu backend (native on KDE Plasma)."""

    name = "sni"

    def __init__(
        self,
        icon_name: str,
        tooltip: str,
        on_activate: Callable[[], None] | None = None,
    ) -> None:
        from gi.repository import Gio, GLib

        self._Gio = Gio
        self._GLib = GLib
        self._icon_name = icon_name
        self._title = "ADHDesktop"
        self._label = ""
        self._tooltip = tooltip
        self._on_activate = on_activate
        self._menu = None
        self._revision = 1
        self._root_node: dict = {"id": 0, "props": {"children-display": "submenu"}, "children": []}
        self._callbacks: dict[int, Callable[[], None]] = {}

        self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self._sni_info = Gio.DBusNodeInfo.new_for_xml(_SNI_XML)
        self._menu_info = Gio.DBusNodeInfo.new_for_xml(_DBUSMENU_XML)

        self._sni_reg = self._bus.register_object(
            "/StatusNotifierItem",
            self._sni_info.interfaces[0],
            self._on_sni_call,
            self._on_sni_get_prop,
            None,
        )
        self._menu_reg = self._bus.register_object(
            "/MenuBar",
            self._menu_info.interfaces[0],
            self._on_menu_call,
            self._on_menu_get_prop,
            None,
        )
        self._owner_id = Gio.bus_own_name_on_connection(
            self._bus,
            self._bus_name,
            Gio.BusNameOwnerFlags.NONE,
            None,
            None,
        )
        try:
            self._bus.call_sync(
                "org.kde.StatusNotifierWatcher",
                "/StatusNotifierWatcher",
                "org.kde.StatusNotifierWatcher",
                "RegisterStatusNotifierItem",
                GLib.Variant("(s)", (self._bus_name,)),
                None,
                Gio.DBusCallFlags.NONE,
                2000,
                None,
            )
        except Exception as exc:
            logger.debug("RegisterStatusNotifierItem failed: %s", exc)

    def _emit_sni(self, signal_name: str, params=None) -> None:
        try:
            self._bus.emit_signal(
                None,
                "/StatusNotifierItem",
                "org.kde.StatusNotifierItem",
                signal_name,
                params,
            )
        except Exception:
            pass

    def _rebuild_menu_snapshot(self) -> None:
        if self._menu is None:
            return
        entries = _gtk_menu_to_entries(self._menu)
        self._root_node, self._callbacks = build_dbusmenu_tree(entries)
        self._revision += 1
        try:
            self._bus.emit_signal(
                None,
                "/MenuBar",
                "com.canonical.dbusmenu",
                "LayoutUpdated",
                self._GLib.Variant("(ui)", (self._revision, 0)),
            )
        except Exception:
            pass

    def _on_sni_call(self, _conn, _sender, _path, _iface, method, _params, invocation) -> None:
        if method in ("Activate", "SecondaryActivate") and self._on_activate is not None:
            self._on_activate()
        invocation.return_value(None)

    def _on_sni_get_prop(self, _conn, _sender, _path, _iface, prop_name):
        GLib = self._GLib
        if prop_name == "Category":
            return GLib.Variant("s", "ApplicationStatus")
        if prop_name == "Id":
            return GLib.Variant("s", "adhdesktop")
        if prop_name == "Title":
            return GLib.Variant("s", self._label or self._title)
        if prop_name == "Status":
            return GLib.Variant("s", "Active")
        if prop_name == "IconName":
            return GLib.Variant("s", self._icon_name)
        if prop_name == "ToolTip":
            parts = (self._tooltip or "ADHDesktop").split("\n", 1)
            head = parts[0]
            body = parts[1] if len(parts) > 1 else ""
            return GLib.Variant("(sa(iiay)ss)", (self._icon_name, [], head, body))
        if prop_name == "ItemIsMenu":
            return GLib.Variant("b", False)
        if prop_name == "Menu":
            return GLib.Variant("o", "/MenuBar")
        if prop_name == "X-Ayatana-Label":
            return GLib.Variant("s", self._label)
        return None

    def _prop_to_variant(self, val):
        GLib = self._GLib
        if isinstance(val, bool):
            return GLib.Variant("b", val)
        if isinstance(val, int):
            return GLib.Variant("i", val)
        return GLib.Variant("s", str(val))

    def _node_to_variant(self, node: dict, depth: int):
        GLib = self._GLib
        props = {k: self._prop_to_variant(v) for k, v in node.get("props", {}).items()}
        children_v = []
        if depth != 0:
            next_depth = -1 if depth < 0 else depth - 1
            for ch in node.get("children", []):
                children_v.append(GLib.Variant("v", self._node_to_variant(ch, next_depth)))
        return GLib.Variant("(ia{sv}av)", (int(node["id"]), props, children_v))

    def _find_node(self, node: dict, target_id: int) -> dict | None:
        if node["id"] == target_id:
            return node
        for ch in node.get("children", []):
            found = self._find_node(ch, target_id)
            if found is not None:
                return found
        return None

    def _build_get_layout_reply(self, parent_id: int, depth: int):
        node = self._find_node(self._root_node, parent_id) or self._root_node
        layout = self._node_to_variant(node, depth)
        return self._GLib.Variant.new_tuple(self._GLib.Variant("u", self._revision), layout)

    def _on_menu_call(self, _conn, _sender, _path, _iface, method, params, invocation) -> None:
        GLib = self._GLib
        if method == "GetLayout":
            parent_id, depth, _prop_names = params.unpack()
            invocation.return_value(self._build_get_layout_reply(parent_id, depth))
            return
        if method == "GetGroupProperties":
            ids, _prop_names = params.unpack()
            res = []
            for nid in ids:
                node = self._find_node(self._root_node, nid)
                if node is not None:
                    props = {k: self._prop_to_variant(v) for k, v in node.get("props", {}).items()}
                    res.append((int(nid), props))
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (res,)))
            return
        if method == "GetProperty":
            nid, pname = params.unpack()
            node = self._find_node(self._root_node, nid)
            val = node.get("props", {}).get(pname) if node else None
            invocation.return_value(GLib.Variant("(v)", (self._prop_to_variant(val if val is not None else ""),)))
            return
        if method == "Event":
            nid, event_id, _data, _ts = params.unpack()
            if event_id == "clicked" and nid in self._callbacks:
                self._GLib.idle_add(lambda cb=self._callbacks[nid]: (cb(), False)[1])
            invocation.return_value(None)
            return
        if method == "AboutToShow":
            self._rebuild_menu_snapshot()
            invocation.return_value(GLib.Variant("(b)", (True,)))
            return
        invocation.return_value(None)

    def _on_menu_get_prop(self, _conn, _sender, _path, _iface, prop_name):
        GLib = self._GLib
        if prop_name == "Version":
            return GLib.Variant("u", 3)
        if prop_name == "TextDirection":
            return GLib.Variant("s", "ltr")
        if prop_name == "Status":
            return GLib.Variant("s", "normal")
        return None

    def set_icon_name(self, icon_name: str) -> None:
        if icon_name != self._icon_name:
            self._icon_name = icon_name
            self._emit_sni("NewIcon")

    def set_label(self, label: str) -> None:
        if label != self._label:
            self._label = label
            self._emit_sni("NewTitle")

    def set_tooltip(self, text: str) -> None:
        if text != self._tooltip:
            self._tooltip = text
            self._emit_sni("NewToolTip")

    def set_menu(self, menu) -> None:
        self._menu = menu
        self._rebuild_menu_snapshot()

    def notify_menu_changed(self) -> None:
        self._rebuild_menu_snapshot()


def _create_tray_backend(
    icon_name: str,
    tooltip: str,
    on_activate: Callable[[], None] | None = None,
):
    info = detect_desktop_env()
    avail = probe_available_backends()
    chosen = select_tray_backend(info, available=avail)
    order = [chosen] + [b for b in TRAY_BACKEND_ORDER.get(info.de, TRAY_BACKEND_ORDER["other"]) if b != chosen]

    for backend_name in order:
        try:
            if backend_name == "xapp":
                return XAppTrayBackend(icon_name, tooltip)
            if backend_name == "ayatana":
                return AppIndicatorTrayBackend("AyatanaAppIndicator3", icon_name, tooltip)
            if backend_name == "appindicator":
                return AppIndicatorTrayBackend("AppIndicator3", icon_name, tooltip)
            if backend_name == "sni":
                return DbusSNITrayBackend(icon_name, tooltip, on_activate=on_activate)
            if backend_name == "gtk_status_icon":
                return GtkStatusIconTrayBackend(icon_name, tooltip)
            if backend_name == "null":
                return NullTrayBackend()
        except Exception as exc:
            logger.warning("Tray backend '%s' failed (%s), trying fallback.", backend_name, exc)
    return NullTrayBackend()


class TrayIcon:
    """Persistent tray icon with dynamic countdown label across Cinnamon, GNOME, and KDE."""

    def __init__(
        self,
        on_snooze: Callable[[int], None],
        on_toggle_film: Callable[[], None],
        on_quick_cutoff: Callable[[], None],
        on_open_parking: Callable[[], None],
        on_sync: Callable[[], None],
        on_open_prefs: Callable[[], None],
        on_quit: Callable[[], None],
        on_open_plan: Callable[[], None] | None = None,
        on_open_quick_task: Callable[[], None] | None = None,
        on_quick_timer: Callable[[int], None] | None = None,
        on_open_sas: Callable[[], None] | None = None,
        on_task_done: Callable[[], None] | None = None,
        on_toggle_isolation: Callable[[bool], None] | None = None,
        on_open_reservoir: Callable[[], None] | None = None,
        get_routines: Callable[[], list] | None = None,
        on_start_routine: Callable[[object], None] | None = None,
        on_step_done: Callable[[], None] | None = None,
        on_open_capture: Callable[[], None] | None = None,
        on_open_recap: Callable[[], None] | None = None,
    ) -> None:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        self._Gtk = Gtk
        self._on_snooze = on_snooze
        self._on_toggle_film = on_toggle_film
        self._on_quick_cutoff = on_quick_cutoff
        self._on_open_parking = on_open_parking
        self._on_sync = on_sync
        self._on_open_prefs = on_open_prefs
        self._on_quit = on_quit
        self._on_open_plan = on_open_plan
        self._on_open_quick_task = on_open_quick_task
        self._on_quick_timer = on_quick_timer
        self._on_open_sas = on_open_sas
        self._on_task_done = on_task_done
        self._on_toggle_isolation = on_toggle_isolation
        self._on_open_reservoir = on_open_reservoir
        self._get_routines = get_routines
        self._on_start_routine = on_start_routine
        self._on_step_done = on_step_done
        self._on_open_capture = on_open_capture
        self._on_open_recap = on_open_recap
        self._updating_isolation = False

        self.backend = _create_tray_backend(
            icon_name="preferences-system-time",
            tooltip=_("ADHDesktop — starting…"),
            on_activate=self._on_open_plan or self._on_open_prefs,
        )
        logger.info("Active tray backend: %s", self.backend.name)

        self._menu = Gtk.Menu()
        self._status_item = Gtk.MenuItem(label=_("Loading…"))
        self._status_item.set_sensitive(False)
        self._menu.append(self._status_item)
        self._menu.append(Gtk.SeparatorMenuItem())

        # --- Day Plan / Tasks actions ---
        self._item_plan = None
        if self._on_open_plan is not None:
            self._item_plan = Gtk.MenuItem(label=_("📋 Day Plan…"))
            self._item_plan.connect("activate", lambda *_: self._on_open_plan())
            self._menu.append(self._item_plan)

        self._item_new_task = None
        if self._on_open_quick_task is not None:
            self._item_new_task = Gtk.MenuItem(label=_("➕ Start a task…"))
            self._item_new_task.connect("activate", lambda *_: self._on_open_quick_task())
            self._menu.append(self._item_new_task)

        self._qt_item = None
        if self._on_quick_timer is not None:
            self._qt_item = Gtk.MenuItem(label=_("⏱️ Quick task timer"))
            qt_sub = Gtk.Menu()
            for mins in (15, 25, 45):
                sub_entry = Gtk.MenuItem(label=_("{m} min").format(m=mins))
                sub_entry.connect("activate", lambda *_, m=mins: self._on_quick_timer(m))
                qt_sub.append(sub_entry)
            self._qt_item.set_submenu(qt_sub)
            self._menu.append(self._qt_item)

        self._item_sas = None
        if self._on_open_sas is not None:
            self._item_sas = Gtk.MenuItem(label=_("🔀 Transition Sas…"))
            self._item_sas.connect("activate", lambda *_: self._on_open_sas())
            self._menu.append(self._item_sas)

        self._reservoir_item = None
        if self._on_open_reservoir is not None:
            self._reservoir_item = Gtk.MenuItem(label=_("🗂️ Backlog & Inbox…"))
            self._reservoir_item.connect("activate", lambda *_: self._on_open_reservoir())
            self._menu.append(self._reservoir_item)

        self._routines_item = None
        self._routines_sub = None
        if self._on_start_routine is not None:
            self._routines_item = Gtk.MenuItem(label=_("🔁 Routines"))
            self._routines_sub = Gtk.Menu()
            self._routines_item.set_submenu(self._routines_sub)
            self._menu.append(self._routines_item)

        self._step_done_item = None
        if self._on_step_done is not None:
            self._step_done_item = Gtk.MenuItem(label=_("✅ Step done"))
            self._step_done_item.connect("activate", lambda *_: self._on_step_done())
            self._menu.append(self._step_done_item)

        self._task_done_item = None
        if self._on_task_done is not None:
            self._task_done_item = Gtk.MenuItem(label=_("✅ Complete active task"))
            self._task_done_item.connect("activate", lambda *_: self._on_task_done())
            self._menu.append(self._task_done_item)

        self._capture_item = None
        if self._on_open_capture is not None:
            self._capture_item = Gtk.MenuItem(label=_("⚡ Quick capture…"))
            self._capture_item.connect("activate", lambda *_: self._on_open_capture())
            self._menu.append(self._capture_item)

        self._recap_item = None
        if self._on_open_recap is not None:
            self._recap_item = Gtk.MenuItem(label=_("🌅 Evening recap…"))
            self._recap_item.connect("activate", lambda *_: self._on_open_recap())
            self._menu.append(self._recap_item)

        self._isolation_item = None
        if self._on_toggle_isolation is not None:
            self._isolation_item = Gtk.CheckMenuItem(label=_("🖥️ Workspace isolation"))
            self._isolation_item.set_active(True)
            self._isolation_item.connect("toggled", self._handle_isolation_toggled)
            self._menu.append(self._isolation_item)

        self._menu.append(Gtk.SeparatorMenuItem())

        # --- Break actions ---
        self._item_snooze15 = Gtk.MenuItem(label=_("Snooze (+15 min)"))
        self._item_snooze15.connect("activate", lambda *_: self._on_snooze(15))
        self._menu.append(self._item_snooze15)

        self._item_snooze30 = Gtk.MenuItem(label=_("Snooze (+30 min)"))
        self._item_snooze30.connect("activate", lambda *_: self._on_snooze(30))
        self._menu.append(self._item_snooze30)

        self._film_item = Gtk.MenuItem(label=_("Film Mode (skip this break)"))
        self._film_item.connect("activate", lambda *_: self._on_toggle_film())
        self._menu.append(self._film_item)

        self._item_quick = Gtk.MenuItem(label=_("⚡ Quick break (in 20 min)"))
        self._item_quick.connect("activate", lambda *_: self._on_quick_cutoff())
        self._menu.append(self._item_quick)

        self._menu.append(Gtk.SeparatorMenuItem())

        self._item_parking = Gtk.MenuItem(label=_("Open idea parking"))
        self._item_parking.connect("activate", lambda *_: self._on_open_parking())
        self._menu.append(self._item_parking)

        self._item_sync = Gtk.MenuItem(label=_("Sync calendar now"))
        self._item_sync.connect("activate", lambda *_: self._on_sync())
        self._menu.append(self._item_sync)

        self._menu.append(Gtk.SeparatorMenuItem())

        self._item_prefs = Gtk.MenuItem(label=_("Preferences & Dashboard…"))
        self._item_prefs.connect("activate", lambda *_: self._on_open_prefs())
        self._menu.append(self._item_prefs)

        self._item_quit = Gtk.MenuItem(label=_("Quit"))
        self._item_quit.connect("activate", lambda *_: self._on_quit())
        self._menu.append(self._item_quit)

        self._menu.show_all()
        if self._step_done_item is not None:
            self._step_done_item.set_visible(False)
        if self._task_done_item is not None:
            self._task_done_item.set_visible(False)
        if self._capture_item is not None:
            self._capture_item.set_visible(False)
        if self._recap_item is not None:
            self._recap_item.set_visible(False)
        if self._reservoir_item is not None:
            self._reservoir_item.set_visible(False)
        if self._routines_item is not None:
            self._routines_item.set_visible(False)
        self.backend.set_menu(self._menu)

    def refresh_labels(self) -> None:
        """Refresh static menu labels after a live language change."""
        if self._item_plan is not None:
            self._item_plan.set_label(_("📋 Day Plan…"))
        if self._item_new_task is not None:
            self._item_new_task.set_label(_("➕ Start a task…"))
        if self._qt_item is not None:
            self._qt_item.set_label(_("⏱️ Quick task timer"))
        if self._item_sas is not None:
            self._item_sas.set_label(_("🔀 Transition Sas…"))
        if self._routines_item is not None:
            self._routines_item.set_label(_("🔁 Routines"))
        if self._step_done_item is not None:
            self._step_done_item.set_label(_("✅ Step done"))
        if self._task_done_item is not None:
            self._task_done_item.set_label(_("✅ Complete active task"))
        if self._capture_item is not None:
            self._capture_item.set_label(_("⚡ Quick capture…"))
        if self._recap_item is not None:
            self._recap_item.set_label(_("🌅 Evening recap…"))
        if self._isolation_item is not None:
            self._isolation_item.set_label(_("🖥️ Workspace isolation"))
        self._item_snooze15.set_label(_("Snooze (+15 min)"))
        self._item_snooze30.set_label(_("Snooze (+30 min)"))
        self._item_quick.set_label(_("⚡ Quick break (in 20 min)"))
        self._item_parking.set_label(_("Open idea parking"))
        self._item_sync.set_label(_("Sync calendar now"))
        self._item_prefs.set_label(_("Preferences & Dashboard…"))
        self._item_quit.set_label(_("Quit"))
        self.backend.notify_menu_changed()

    def _handle_isolation_toggled(self, item) -> None:
        if self._updating_isolation or self._on_toggle_isolation is None:
            return
        self._on_toggle_isolation(item.get_active())

    def update(
        self,
        status: dict,
        day_plan_status: dict | None = None,
        features: dict | None = None,
        inbox_count: int = 0,
    ) -> None:
        Gtk = self._Gtk
        f_map = features or {}
        label = format_tray_label(status, day_plan_status, features=f_map)
        icon_name = status.get("icon_name") or "preferences-system-time"
        summary = status.get("summary_line") or "ADHDesktop"
        film_active = bool(status.get("film_active"))
        sync_error = status.get("last_sync_error")

        self.backend.set_icon_name(icon_name)
        self.backend.set_label(label)

        lines: list[str] = []
        dp = day_plan_status or {}
        active = dp.get("active_task")
        if active is not None:
            emoji = _PROFILE_EMOJI.get(active.get("profile", "focus"), "🟡")
            elapsed_m = int(active.get("actual_seconds", 0) // 60)
            if active.get("status") == "overtime":
                over_m = max(1, int(active.get("overtime_seconds", 0) // 60))
                snoozes = int(active.get("snooze_count", 0))
                rep = (
                    _(" (defer #{n})").format(n=snoozes)
                    if (active.get("profile") == "focus" and snoozes >= 2)
                    else ""
                )
                lines.append(
                    _("{emoji} {title} — ⏰ +{over}m overtime{rep} (elapsed: {elapsed}m)").format(
                        emoji=emoji,
                        title=active["title"],
                        over=over_m,
                        rep=rep,
                        elapsed=elapsed_m,
                    )
                )
            else:
                rem_m = max(1, int((active.get("budget_remaining_seconds", 0) + 59) // 60))
                ign = _(" [🚀 ignition]") if active.get("ignition_active") else ""
                lines.append(
                    _("{emoji} {title}{ign} — {rem}m left (elapsed: {elapsed}m)").format(
                        emoji=emoji,
                        title=active["title"],
                        ign=ign,
                        rem=rem_m,
                        elapsed=elapsed_m,
                    )
                )
            steps = normalize_subtasks(active.get("subtasks"))
            if steps:
                for idx, st in enumerate(steps, start=1):
                    mark = "☑" if st["done"] else "☐"
                    lines.append(f"  {mark} {idx}. {st['text']}")
        elif dp.get("buffer_active"):
            nxt = dp.get("buffer_next_task") or {}
            lines.append(_("☕ Buffer — next: {title}").format(title=nxt.get("title", _("Task"))))

        next_task = dp.get("next_task")
        if next_task is not None:
            lines.append(
                _("Up next: {title} ({m}m)").format(
                    title=next_task["title"],
                    m=next_task.get("estimated_minutes", 30),
                )
            )

        lines.append(summary)
        if dp:
            iso_txt = _("ON") if dp.get("isolation_enabled", True) else _("OFF")
            lines.append(_("Workspace isolation: {state}").format(state=iso_txt))
        if dp.get("free_day"):
            lines.append(_("🔋 Free day active"))
        if dp.get("busy_sync_error"):
            lines.append(_("⚠ Secondary calendar: {error}").format(error=dp["busy_sync_error"]))
        if sync_error:
            lines.append(_("⚠ Offline / sync error (48h cache): {error}").format(error=sync_error))
        elif not status.get("configured", True):
            lines.append(_("Local mode — Nextcloud Calendar optional"))

        self.backend.set_tooltip("\n".join(lines))
        self._status_item.set_label(summary)

        if self._step_done_item is not None:
            has_step = bool(
                active is not None
                and f_map.get("subtasks_tunnel")
                and get_current_subtask(active) is not None
            )
            self._step_done_item.set_visible(has_step)
        if self._task_done_item is not None:
            self._task_done_item.set_visible(active is not None)
        if self._capture_item is not None:
            self._capture_item.set_visible(bool(f_map.get("quick_capture")))
        if self._recap_item is not None:
            self._recap_item.set_visible(bool(f_map.get("evening_recap")))
        if self._reservoir_item is not None:
            show_res = bool(f_map.get("reservoir") or f_map.get("notes_bridge"))
            self._reservoir_item.set_visible(show_res)
            if show_res:
                badge = f" ({inbox_count})" if inbox_count > 0 else ""
                self._reservoir_item.set_label(_("🗂️ Backlog & Inbox{badge}…").format(badge=badge))
        if self._routines_item is not None and self._routines_sub is not None and self._on_start_routine is not None:
            show_rt = bool(f_map.get("routines_bar"))
            self._routines_item.set_visible(show_rt)
            if show_rt and self._get_routines is not None:
                for ch in self._routines_sub.get_children():
                    self._routines_sub.remove(ch)
                for rt in self._get_routines():
                    mi = Gtk.MenuItem(label=f"{rt.name} ({rt.duration_minutes}m)")
                    mi.connect("activate", lambda *_, r=rt: self._on_start_routine(r))
                    self._routines_sub.append(mi)
                self._routines_sub.show_all()
        if self._isolation_item is not None and dp:
            self._updating_isolation = True
            try:
                self._isolation_item.set_active(bool(dp.get("isolation_enabled", True)))
            finally:
                self._updating_isolation = False

        if film_active:
            self._film_item.set_label(_("Cancel Film Mode (re-arm)"))
        else:
            self._film_item.set_label(_("Film Mode (skip this break)"))

        self.backend.notify_menu_changed()
