"""System actions (Cinnamon, GNOME, KDE on X11 & Wayland) and dry-run backend."""

from __future__ import annotations

import ctypes
from datetime import datetime
import logging
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
from typing import Callable

from adhdesktop.calendar_sync import CalendarEvent
from adhdesktop.config import Config, DEFAULT_CACHE_DIR
from adhdesktop.desktop_env import (
    DesktopInfo,
    WarmFilterController,
    apply_xrandr_gamma as _apply_xrandr_gamma,
    detect_default_editor,
    detect_desktop_env,
    get_dbus_idle_seconds,
    get_gnome_workspace_count,
    get_kde_current_workspace,
    get_kde_workspace_count,
    lock_session as _lock_session,
    switch_kde_workspace,
)
from adhdesktop.i18n import _

logger = logging.getLogger(__name__)

_IGNORED_AUDIO_APPS = {
    "pavucontrol",
    "pulseaudio volume control",
    "gnome-control-center",
    "cinnamon-settings",
    "systemsettings",
    "easyeffects",
    "pipewire",
    "cava",
}


def interpolate_gamma(target_gamma: str, intensity: float) -> str:
    """Linearly interpolate between 1.0:1.0:1.0 and target_gamma for intensity in [0, 1]."""
    clamped = max(0.0, min(1.0, float(intensity)))
    if clamped <= 0.0:
        return "1.0:1.0:1.0"
    try:
        parts = [float(p) for p in target_gamma.strip().split(":")]
        if len(parts) != 3:
            raise ValueError("Expected R:G:B")
    except ValueError:
        parts = [1.0, 0.86, 0.72]
    vals = [1.0 + (target - 1.0) * clamped for target in parts]
    return ":".join(f"{max(0.1, min(2.0, v)):.3f}" for v in vals)


def apply_xrandr_gamma(gamma: str) -> bool:
    """Apply RGB gamma on active X11 outputs via xrandr."""
    return _apply_xrandr_gamma(gamma)


def detect_active_media_or_call() -> str | None:
    """Detect active media playback (MPRIS) or active microphone/call (pactl)."""
    # 1. MPRIS (browsers, VLC, MPV, etc.)
    try:
        import dbus

        bus = dbus.SessionBus()
        for name in bus.list_names():
            if not name.startswith("org.mpris.MediaPlayer2."):
                continue
            try:
                proxy = bus.get_object(name, "/org/mpris/MediaPlayer2")
                props = dbus.Interface(proxy, "org.freedesktop.DBus.Properties")
                status = str(props.Get("org.mpris.MediaPlayer2.Player", "PlaybackStatus"))
                if status == "Playing":
                    player_raw = name.removeprefix("org.mpris.MediaPlayer2.").split(".")[0]
                    return _("media playing ({player})").format(player=player_raw)
            except Exception:
                continue
    except Exception as exc:
        logger.debug("MPRIS detection unavailable: %s", exc)

    # 2. Active microphone / audio capture (video call)
    if shutil.which("pactl"):
        try:
            proc = subprocess.run(
                ["pactl", "list", "source-outputs"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                blocks = re.split(r"(?=^Source Output #)", proc.stdout, flags=re.MULTILINE)
                for block in blocks:
                    if not block.startswith("Source Output #"):
                        continue
                    corked_m = re.search(r"^\s*Corked:\s*(\w+)", block, flags=re.MULTILINE)
                    if not corked_m or corked_m.group(1).lower() != "no":
                        continue
                    media_m = re.search(r'^\s*media\.name\s*=\s*"([^"]*)"', block, flags=re.MULTILINE)
                    app_m = re.search(r'^\s*application\.name\s*=\s*"([^"]*)"', block, flags=re.MULTILINE)
                    media_name = (media_m.group(1) if media_m else "").lower()
                    app_name = (app_m.group(1) if app_m else "").lower()
                    if "monitor" in media_name or app_name in _IGNORED_AUDIO_APPS:
                        continue
                    label = app_m.group(1) if app_m else _("application")
                    return _("microphone / call active ({app})").format(app=label)
        except Exception as exc:
            logger.debug("pactl detection unavailable: %s", exc)

    return None


# ---------------------------------------------------------------------------
# X11 / libXss (ctypes 64-bit safe) — AFK & EWMH virtual desktops
# ---------------------------------------------------------------------------

_SubstructureRedirectMask = 1 << 20
_SubstructureNotifyMask = 1 << 19
_ClientMessage = 33
_XA_CARDINAL = 6


class _XScreenSaverInfo(ctypes.Structure):
    _fields_ = [
        ("window", ctypes.c_ulong),
        ("state", ctypes.c_int),
        ("kind", ctypes.c_int),
        ("til_or_since", ctypes.c_ulong),
        ("idle", ctypes.c_ulong),
        ("event_mask", ctypes.c_ulong),
    ]


class _XClientMessageData(ctypes.Union):
    _fields_ = [
        ("b", ctypes.c_char * 20),
        ("s", ctypes.c_short * 10),
        ("l", ctypes.c_long * 5),
    ]


class _XClientMessageEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("message_type", ctypes.c_ulong),
        ("format", ctypes.c_int),
        ("data", _XClientMessageData),
    ]


class _XEvent(ctypes.Union):
    _fields_ = [
        ("type", ctypes.c_int),
        ("xclient", _XClientMessageEvent),
        ("pad", ctypes.c_long * 24),
    ]


def _load_x11():
    """Load libX11.so.6 with explicit 64-bit ctypes signatures."""
    x11 = ctypes.cdll.LoadLibrary("libX11.so.6")
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XCloseDisplay.restype = ctypes.c_int
    x11.XFree.argtypes = [ctypes.c_void_p]
    x11.XFree.restype = ctypes.c_int
    x11.XFlush.argtypes = [ctypes.c_void_p]
    x11.XFlush.restype = ctypes.c_int
    x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x11.XInternAtom.restype = ctypes.c_ulong
    x11.XGetWindowProperty.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_long,
        ctypes.c_long,
        ctypes.c_int,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    x11.XGetWindowProperty.restype = ctypes.c_int
    x11.XSendEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_long,
        ctypes.POINTER(_XEvent),
    ]
    x11.XSendEvent.restype = ctypes.c_int
    return x11


def _load_xss():
    """Load libXss.so.1 with explicit 64-bit ctypes signatures."""
    xss = ctypes.cdll.LoadLibrary("libXss.so.1")
    xss.XScreenSaverAllocInfo.argtypes = []
    xss.XScreenSaverAllocInfo.restype = ctypes.POINTER(_XScreenSaverInfo)
    xss.XScreenSaverQueryInfo.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(_XScreenSaverInfo),
    ]
    xss.XScreenSaverQueryInfo.restype = ctypes.c_int
    return xss


def _x11_get_cardinal_prop(x11, dpy: ctypes.c_void_p, root: int, atom_name: bytes) -> int | None:
    atom = x11.XInternAtom(dpy, atom_name, 0)
    if not atom:
        return None
    actual_type = ctypes.c_ulong()
    actual_fmt = ctypes.c_int()
    nitems = ctypes.c_ulong()
    bytes_after = ctypes.c_ulong()
    prop = ctypes.c_void_p()
    status = x11.XGetWindowProperty(
        dpy,
        root,
        atom,
        0,
        1,
        0,
        _XA_CARDINAL,
        ctypes.byref(actual_type),
        ctypes.byref(actual_fmt),
        ctypes.byref(nitems),
        ctypes.byref(bytes_after),
        ctypes.byref(prop),
    )
    try:
        if status == 0 and nitems.value >= 1 and prop.value:
            return int(ctypes.cast(prop, ctypes.POINTER(ctypes.c_ulong)).contents.value)
        return None
    finally:
        if prop.value:
            x11.XFree(prop)


def get_x11_idle_seconds() -> float | None:
    """Return X11 idle time in seconds (libXss.so.1, fallback xprintidle)."""
    if not os.environ.get("DISPLAY"):
        return None
    try:
        x11 = _load_x11()
        xss = _load_xss()
        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return None
        try:
            root = x11.XDefaultRootWindow(dpy)
            info = xss.XScreenSaverAllocInfo()
            if not info:
                return None
            try:
                if xss.XScreenSaverQueryInfo(dpy, root, info) != 0:
                    return float(info.contents.idle) / 1000.0
                return None
            finally:
                x11.XFree(info)
        finally:
            x11.XCloseDisplay(dpy)
    except Exception as exc:
        logger.debug("libXss unavailable (%s), fallback xprintidle.", exc)

    if shutil.which("xprintidle"):
        try:
            proc = subprocess.run(
                ["xprintidle"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip().isdigit():
                return int(proc.stdout.strip()) / 1000.0
        except OSError:
            pass
    return None


def get_idle_seconds(info: DesktopInfo | None = None) -> float | None:
    """Cross-desktop idle time in seconds (GNOME Mutter, KDE ScreenSaver, X11 libXss)."""
    desktop = info or detect_desktop_env()
    if desktop.de in ("gnome", "kde"):
        val = get_dbus_idle_seconds(desktop)
        if val is not None:
            return val
    return get_x11_idle_seconds()


def get_workspace_count(info: DesktopInfo | None = None) -> int:
    """Return the virtual desktop count (X11 EWMH, KDE KWin Wayland, GNOME gsettings)."""
    desktop = info or detect_desktop_env()
    if desktop.is_wayland and desktop.de == "kde":
        kde_cnt = get_kde_workspace_count()
        if kde_cnt is not None:
            return kde_cnt
    if desktop.is_wayland and desktop.de == "gnome":
        gnome_cnt = get_gnome_workspace_count()
        if gnome_cnt is not None:
            return gnome_cnt

    if os.environ.get("DISPLAY") and not desktop.is_wayland:
        try:
            x11 = _load_x11()
            dpy = x11.XOpenDisplay(None)
            if dpy:
                try:
                    root = x11.XDefaultRootWindow(dpy)
                    val = _x11_get_cardinal_prop(x11, dpy, root, b"_NET_NUMBER_OF_DESKTOPS")
                    if val is not None and val >= 1:
                        return val
                finally:
                    x11.XCloseDisplay(dpy)
        except Exception as exc:
            logger.debug("Reading _NET_NUMBER_OF_DESKTOPS failed: %s", exc)

    if shutil.which("wmctrl"):
        try:
            proc = subprocess.run(["wmctrl", "-d"], capture_output=True, text=True, timeout=2, check=False)
            if proc.returncode == 0:
                lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
                if lines:
                    return len(lines)
        except OSError:
            pass
    if shutil.which("xdotool"):
        try:
            proc = subprocess.run(
                ["xdotool", "get_num_desktops"], capture_output=True, text=True, timeout=2, check=False
            )
            if proc.returncode == 0 and proc.stdout.strip().isdigit():
                return max(1, int(proc.stdout.strip()))
        except OSError:
            pass
    return 1


def get_current_workspace(info: DesktopInfo | None = None) -> int | None:
    """Return the 0-based active virtual desktop index, or None if unavailable."""
    desktop = info or detect_desktop_env()
    if desktop.is_wayland and desktop.de == "kde":
        return get_kde_current_workspace()
    if desktop.is_wayland and desktop.de == "gnome":
        return None

    if os.environ.get("DISPLAY"):
        try:
            x11 = _load_x11()
            dpy = x11.XOpenDisplay(None)
            if dpy:
                try:
                    root = x11.XDefaultRootWindow(dpy)
                    return _x11_get_cardinal_prop(x11, dpy, root, b"_NET_CURRENT_DESKTOP")
                finally:
                    x11.XCloseDisplay(dpy)
        except Exception as exc:
            logger.debug("Reading _NET_CURRENT_DESKTOP failed: %s", exc)

    if shutil.which("wmctrl"):
        try:
            proc = subprocess.run(["wmctrl", "-d"], capture_output=True, text=True, timeout=2, check=False)
            if proc.returncode == 0:
                for idx, line in enumerate(proc.stdout.splitlines()):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1] == "*":
                        return idx
        except OSError:
            pass
    if shutil.which("xdotool"):
        try:
            proc = subprocess.run(
                ["xdotool", "get_desktop"], capture_output=True, text=True, timeout=2, check=False
            )
            if proc.returncode == 0 and proc.stdout.strip().isdigit():
                return int(proc.stdout.strip())
        except OSError:
            pass
    return None


def switch_workspace(index: int, info: DesktopInfo | None = None) -> bool:
    """Switch to the 0-based virtual desktop index across X11 and KDE Wayland."""
    desktop = info or detect_desktop_env()
    count = get_workspace_count(desktop)
    if index < 0 or index >= count:
        logger.debug("switch_workspace(%s) out of bounds (count=%s).", index, count)
        return False
    current = get_current_workspace(desktop)
    if current == index:
        return True

    if desktop.is_wayland:
        if desktop.de == "kde":
            return switch_kde_workspace(index)
        # GNOME Wayland does not expose a standard public D-Bus workspace switch API.
        return False

    if os.environ.get("DISPLAY"):
        try:
            x11 = _load_x11()
            dpy = x11.XOpenDisplay(None)
            if dpy:
                try:
                    root = x11.XDefaultRootWindow(dpy)
                    atom = x11.XInternAtom(dpy, b"_NET_CURRENT_DESKTOP", 0)
                    ev = _XEvent()
                    ev.xclient.type = _ClientMessage
                    ev.xclient.serial = 0
                    ev.xclient.send_event = 1
                    ev.xclient.display = dpy
                    ev.xclient.window = root
                    ev.xclient.message_type = atom
                    ev.xclient.format = 32
                    ev.xclient.data.l[0] = int(index)
                    ev.xclient.data.l[1] = 0
                    ev.xclient.data.l[2] = 0
                    ev.xclient.data.l[3] = 0
                    ev.xclient.data.l[4] = 0
                    res = x11.XSendEvent(
                        dpy,
                        root,
                        0,
                        _SubstructureRedirectMask | _SubstructureNotifyMask,
                        ctypes.byref(ev),
                    )
                    x11.XFlush(dpy)
                    if res != 0:
                        return True
                finally:
                    x11.XCloseDisplay(dpy)
        except Exception as exc:
            logger.debug("switch_workspace via EWMH failed: %s", exc)

    if shutil.which("wmctrl"):
        try:
            proc = subprocess.run(["wmctrl", "-s", str(index)], capture_output=True, timeout=2, check=False)
            if proc.returncode == 0:
                return True
        except OSError:
            pass
    if shutil.which("xdotool"):
        try:
            proc = subprocess.run(
                ["xdotool", "set_desktop", str(index)], capture_output=True, timeout=2, check=False
            )
            if proc.returncode == 0:
                return True
        except OSError:
            pass
    return False


def open_resource(uri_or_path: str, browser_new_window_cmd: list[str] | None = None) -> bool:
    """Open a URL in an isolated browser window or a local file/folder via xdg-open."""
    raw = (uri_or_path or "").strip()
    if not raw:
        return False
    lower = raw.lower()
    if lower.startswith("http://") or lower.startswith("https://"):
        cmd_base = list(browser_new_window_cmd or ["firefox", "--new-window"])
        if not cmd_base or not shutil.which(cmd_base[0]):
            xdg = shutil.which("xdg-open")
            cmd_base = [xdg] if xdg else []
        if not cmd_base:
            return False
        try:
            subprocess.Popen(
                [*cmd_base, raw],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        except OSError as exc:
            logger.warning("Unable to open URL %s: %s", raw, exc)
            return False

    path = os.path.expanduser(raw)
    xdg = shutil.which("xdg-open")
    if not xdg:
        return False
    try:
        subprocess.Popen(
            [xdg, path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError as exc:
        logger.warning("Unable to open resource %s: %s", path, exc)
        return False


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".parking-", suffix=".md.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def append_parking_idea(parking_path: str, text: str, now: datetime) -> Path:
    """Append a 1-line idea under `## YYYY-MM-DD` -> `- [HH:MM] <text>` without opening an editor."""
    path = Path(os.path.expanduser(parking_path))
    date_header = f"## {now.strftime('%Y-%m-%d')}"
    time_str = now.strftime("%H:%M")
    clean = " ".join((text or "").strip().splitlines()).strip()
    if not clean:
        return path
    line = f"- [{time_str}] {clean}\n"

    if not path.exists():
        _atomic_write_text(path, f"# {_('Idea parking')}\n\n{date_header}\n\n{line}")
        return path

    existing = path.read_text(encoding="utf-8")
    sep = "" if existing.endswith("\n") else "\n"
    if date_header in existing:
        _atomic_write_text(path, existing + sep + line)
    else:
        _atomic_write_text(path, existing + sep + f"\n{date_header}\n\n{line}")
    return path


def append_parking_resume(parking_path: str, task_title: str, note: str, now: datetime) -> Path:
    """Append a structured resume note under `## YYYY-MM-DD` without opening an editor."""
    path = Path(os.path.expanduser(parking_path))
    date_header = f"## {now.strftime('%Y-%m-%d')}"
    time_str = now.strftime("%H:%M")
    clean_note = note.strip()
    block = f"\n### [{time_str}] {_('Resume')} — {task_title.strip() or _('Task')}\n\n{clean_note}\n"

    if not path.exists():
        content = f"# {_('Idea parking')}\n\n{date_header}\n{block}"
        _atomic_write_text(path, content)
        return path

    existing = path.read_text(encoding="utf-8")
    sep = "" if existing.endswith("\n") else "\n"
    if date_header in existing:
        _atomic_write_text(path, existing + sep + block)
    else:
        _atomic_write_text(path, existing + sep + f"\n{date_header}\n{block}")
    return path


def ensure_parking_entry(
    parking_path: str,
    event: CalendarEvent,
    now: datetime,
    active_task_title: str | None = None,
) -> Path:
    """Create the idea parking file if missing and append a timestamped section once per event."""
    path = Path(os.path.expanduser(parking_path))
    path.parent.mkdir(parents=True, exist_ok=True)

    date_str = now.strftime("%Y-%m-%d")
    time_str = now.strftime("%H:%M")
    heading_marker = f"## {date_str}"
    task_line = (
        f"- {_('Active task:')} {active_task_title}\n- " if active_task_title else "- "
    )
    entry = f"\n## {date_str} {time_str} — {event.summary}\n\n{task_line}\n"

    if not path.exists():
        initial = f"# {_('Idea parking')}\n" + entry
        _atomic_write_text(path, initial)
        return path

    content = path.read_text(encoding="utf-8")
    if heading_marker in content and event.summary in content.split(heading_marker)[-1]:
        return path

    sep = "" if content.endswith("\n") else "\n"
    _atomic_write_text(path, content + sep + entry)
    return path


def is_file_already_open(path: Path) -> bool:
    """Lightweight check to avoid stacking editor windows."""
    if not shutil.which("pgrep"):
        return False
    try:
        proc = subprocess.run(
            ["pgrep", "-f", "--", re.escape(path.name)],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        return proc.returncode == 0
    except OSError:
        return False


def launch_editor(path: Path, editor_cmd: str, force: bool = False, desktop_info: DesktopInfo | None = None) -> bool:
    if not force and is_file_already_open(path):
        logger.info("File %s already open in an editor.", path.name)
        return False
    effective = editor_cmd.strip() or detect_default_editor(desktop_info)
    parts = shlex.split(effective) if effective else []
    if not parts or not shutil.which(parts[0]):
        xdg = shutil.which("xdg-open")
        parts = [xdg] if xdg else []
    if not parts:
        logger.warning("No editor available to open %s", path)
        return False
    try:
        subprocess.Popen(
            [*parts, str(path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError as exc:
        logger.warning("Unable to open %s with %s: %s", path, parts, exc)
        return False


class SystemActions:
    """Real desktop backend supporting Cinnamon, GNOME, and KDE Plasma (X11 & Wayland)."""

    def __init__(self, config: Config, on_action: Callable[[str], None] | None = None) -> None:
        self.config = config
        self.desktop_info = detect_desktop_env()
        self.warm_filter = WarmFilterController(
            desktop_info=self.desktop_info,
            gamma_interpolator=interpolate_gamma,
            snapshot_path=DEFAULT_CACHE_DIR / "gnome_night_light_snapshot.json",
        )
        self.warm_filter.recover_if_dirty()
        self._on_action = on_action
        self._notify_ready = False
        self._notify_supports_actions = False
        self._notify_mod = None
        self._live_notifications: list = []
        self._init_notify()

    def _init_notify(self) -> None:
        try:
            import gi

            gi.require_version("Notify", "0.7")
            from gi.repository import Notify

            if not Notify.is_initted():
                Notify.init("ADHDesktop")
            self._notify_mod = Notify
            self._notify_ready = True
            try:
                caps = Notify.get_server_caps()
                self._notify_supports_actions = "actions" in caps
            except Exception:
                self._notify_supports_actions = False
        except Exception as exc:
            logger.warning("libnotify unavailable (%s), fallback notify-send.", exc)

    def _on_note_closed(self, note, *_) -> None:
        if note in self._live_notifications:
            self._live_notifications.remove(note)

    def _on_note_action(self, note, action_id: str, *_) -> None:
        if self._on_action is not None:
            try:
                self._on_action(action_id)
            except Exception as exc:
                logger.warning("Notification callback error (%s): %s", action_id, exc)
        self._on_note_closed(note)

    def notify(
        self,
        title: str,
        body: str,
        urgency: str = "normal",
        persistent: bool = False,
        actions: list[tuple[str, str]] | None = None,
    ) -> None:
        if self._notify_ready and self._notify_mod is not None:
            try:
                note = self._notify_mod.Notification.new(title, body, "preferences-system-time")
                urg_map = {
                    "low": self._notify_mod.Urgency.LOW,
                    "normal": self._notify_mod.Urgency.NORMAL,
                    "critical": self._notify_mod.Urgency.CRITICAL,
                }
                note.set_urgency(urg_map.get(urgency, self._notify_mod.Urgency.NORMAL))
                if persistent:
                    note.set_timeout(0)
                if actions and self._notify_supports_actions and self._on_action is not None:
                    for action_id, label in actions:
                        note.add_action(action_id, label, self._on_note_action, None)
                    note.connect("closed", self._on_note_closed)
                    self._live_notifications.append(note)
                    if len(self._live_notifications) > 20:
                        self._live_notifications.pop(0)
                note.show()
                return
            except Exception as exc:
                logger.warning("libnotify notification failed: %s", exc)

        if shutil.which("notify-send"):
            cmd = ["notify-send", "-a", "ADHDesktop", "-u", urgency]
            if persistent:
                cmd.extend(["-t", "0"])
            cmd.extend([title, body])
            try:
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as exc:
                logger.warning("notify-send failed: %s", exc)

    def set_warm_filter(self, enabled: bool, intensity: float = 1.0) -> None:
        ok = self.warm_filter.apply(
            enabled=enabled,
            target_gamma=self.config.warm_filter_gamma,
            intensity=intensity,
        )
        if ok:
            if enabled:
                logger.info("Warm filter active (intensity=%.0f%%).", intensity * 100)
            else:
                logger.info("Warm filter restored.")

    def restore_warm_filter(self) -> None:
        self.warm_filter.restore()

    def is_media_active(self) -> str | None:
        if not self.config.media_detection_enabled:
            return None
        return detect_active_media_or_call()

    def open_parking(
        self,
        event: CalendarEvent,
        now: datetime,
        active_task_title: str | None = None,
    ) -> None:
        path = ensure_parking_entry(
            self.config.parking_file,
            event,
            now,
            active_task_title=active_task_title,
        )
        launch_editor(path, self.config.editor, force=False, desktop_info=self.desktop_info)

    def append_parking_resume(self, task_title: str, note: str, now: datetime) -> None:
        append_parking_resume(self.config.parking_file, task_title, note, now)

    def append_parking_idea(self, text: str, now: datetime) -> None:
        append_parking_idea(self.config.parking_file, text, now)

    def get_workspace_count(self) -> int:
        return get_workspace_count(self.desktop_info)

    def get_current_workspace(self) -> int | None:
        return get_current_workspace(self.desktop_info)

    def switch_workspace(self, index: int) -> bool:
        return switch_workspace(index, self.desktop_info)

    def open_resource(self, uri_or_path: str, target_workspace: int | None = None) -> None:
        cmd = self.config.day_plan.browser_new_window_cmd
        if target_workspace is None or self.desktop_info.is_wayland:
            open_resource(uri_or_path, browser_new_window_cmd=cmd)
            return
        try:
            from gi.repository import GLib

            attempts = {"n": 0}

            def _wait_and_open() -> bool:
                attempts["n"] += 1
                cur = get_current_workspace(self.desktop_info)
                if attempts["n"] >= 7 or (cur == target_workspace and attempts["n"] >= 5):
                    open_resource(uri_or_path, browser_new_window_cmd=cmd)
                    return False
                return True

            GLib.timeout_add(70, _wait_and_open)
        except Exception:
            open_resource(uri_or_path, browser_new_window_cmd=cmd)

    def open_parking_manual(self) -> Path:
        path = Path(os.path.expanduser(self.config.parking_file))
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text(f"# {_('Idea parking')}\n\n", encoding="utf-8")
        launch_editor(path, self.config.editor, force=True, desktop_info=self.desktop_info)
        return path

    def lock_session(self) -> None:
        _lock_session(self.desktop_info)


class DryRunActions:
    """Harmless backend for simulations and tests (no real lock or gamma changes)."""

    def __init__(self, send_notifications: bool = False, simulated_media: str | None = None) -> None:
        self.events_log: list[str] = []
        self.send_notifications = send_notifications
        self.simulated_media = simulated_media

    def _record(self, line: str) -> None:
        self.events_log.append(line)
        print(f"  [DRY-RUN] {line}")

    def notify(
        self,
        title: str,
        body: str,
        urgency: str = "normal",
        persistent: bool = False,
        actions: list[tuple[str, str]] | None = None,
    ) -> None:
        flags = [urgency]
        if persistent:
            flags.append("persistent")
        act_str = ""
        if actions:
            act_str = " [" + " | ".join(label for _, label in actions) + "]"
        self._record(f"NOTIFICATION ({', '.join(flags)}): {title} — {body}{act_str}")
        if self.send_notifications and shutil.which("notify-send"):
            subprocess.Popen(
                ["notify-send", "-a", "ADHDesktop [TEST]", f"[TEST] {title}", body],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def set_warm_filter(self, enabled: bool, intensity: float = 1.0) -> None:
        if enabled:
            gamma = interpolate_gamma("1.0:0.86:0.72", intensity)
            self._record(f"WARM FILTER -> ON ({int(round(intensity * 100))}%, gamma={gamma})")
        else:
            self._record("WARM FILTER -> OFF (restored 1.0:1.0:1.0)")

    def is_media_active(self) -> str | None:
        return self.simulated_media

    def open_parking(
        self,
        event: CalendarEvent,
        now: datetime,
        active_task_title: str | None = None,
    ) -> None:
        extra = f" [task: {active_task_title}]" if active_task_title else ""
        self._record(
            f"IDEA-PARKING -> append timestamp {now.strftime('%Y-%m-%d %H:%M')} ({event.summary}){extra} + open editor"
        )

    def append_parking_resume(self, task_title: str, note: str, now: datetime) -> None:
        self._record(f"IDEA-PARKING -> resume [{now.strftime('%H:%M')}] {task_title}: {note}")

    def append_parking_idea(self, text: str, now: datetime) -> None:
        self._record(f"IDEA-PARKING -> idea [{now.strftime('%H:%M')}] {text}")

    def get_workspace_count(self) -> int:
        return 4

    def get_current_workspace(self) -> int | None:
        return 0

    def switch_workspace(self, index: int) -> bool:
        self._record(f"WORKSPACE -> switch to desktop {index + 1} (index {index})")
        return True

    def open_resource(self, uri_or_path: str, target_workspace: int | None = None) -> None:
        ws_txt = f" (on desktop {target_workspace + 1})" if target_workspace is not None else ""
        self._record(f"RESOURCE -> open {uri_or_path}{ws_txt}")

    def lock_session(self) -> None:
        self._record("LOCK -> loginctl lock-session (simulated)")
