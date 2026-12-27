"""Multi-desktop abstraction layer for Cinnamon, GNOME, and KDE Plasma (X11 & Wayland)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Callable, Mapping

logger = logging.getLogger(__name__)

# Color temperature range for GNOME Night Light / KDE Night Light warm filter.
NEUTRAL_TEMP_K = 6500
WARM_TEMP_K = 3500


@dataclass(frozen=True)
class DesktopInfo:
    de: str  # "cinnamon" | "gnome" | "kde" | "other"
    session_type: str  # "x11" | "wayland" | "unknown"

    @property
    def is_wayland(self) -> bool:
        return self.session_type == "wayland"

    @property
    def is_x11(self) -> bool:
        return self.session_type == "x11"

    @property
    def display_name(self) -> str:
        names = {
            "cinnamon": "Cinnamon",
            "gnome": "GNOME",
            "kde": "KDE Plasma",
            "other": "Linux Desktop",
        }
        base = names.get(self.de, "Linux Desktop")
        if self.session_type == "wayland":
            return f"{base} (Wayland)"
        if self.session_type == "x11":
            return f"{base} (X11)"
        return base


def detect_desktop_env(env: Mapping[str, str] | None = None) -> DesktopInfo:
    """Detect desktop environment and display server from environment variables."""
    environ = env if env is not None else os.environ
    current = environ.get("XDG_CURRENT_DESKTOP", "").lower()
    session = environ.get("DESKTOP_SESSION", "").lower()
    kde_full = environ.get("KDE_FULL_SESSION", "").lower()

    if "cinnamon" in current or "cinnamon" in session:
        de = "cinnamon"
    elif "kde" in current or "plasma" in current or "plasma" in session or kde_full == "true":
        de = "kde"
    elif "gnome" in current or "ubuntu" in current or "gnome" in session:
        de = "gnome"
    else:
        de = "other"

    stype = environ.get("XDG_SESSION_TYPE", "").strip().lower()
    if stype in ("wayland", "x11"):
        session_type = stype
    elif environ.get("WAYLAND_DISPLAY"):
        session_type = "wayland"
    elif environ.get("DISPLAY"):
        session_type = "x11"
    else:
        session_type = "unknown"

    return DesktopInfo(de=de, session_type=session_type)


def detect_default_editor(
    info: DesktopInfo | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> str:
    """Return the best available plain-text / Markdown editor for the current desktop."""
    de = (info or detect_desktop_env()).de
    candidates_map = {
        "kde": ("kate", "kwrite", "xdg-open"),
        "gnome": ("gnome-text-editor", "gedit", "xdg-open"),
        "cinnamon": ("xed", "gnome-text-editor", "gedit", "xdg-open"),
        "other": ("gnome-text-editor", "kate", "xed", "gedit", "xdg-open"),
    }
    for cmd in candidates_map.get(de, ("xdg-open",)):
        if which(cmd):
            return cmd
    return "xdg-open"


def keyboard_settings_command(
    info: DesktopInfo | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> list[str] | None:
    """Return the command to open keyboard shortcut settings on the current desktop."""
    de = (info or detect_desktop_env()).de
    if de == "cinnamon":
        if which("cinnamon-settings"):
            return ["cinnamon-settings", "keyboard"]
    elif de == "gnome":
        if which("gnome-control-center"):
            return ["gnome-control-center", "keyboard"]
    elif de == "kde":
        if which("systemsettings"):
            return ["systemsettings", "kcm_keys"]
        if which("kcmshell6"):
            return ["kcmshell6", "kcm_keys"]
        if which("kcmshell5"):
            return ["kcmshell5", "kcm_keys"]
    # Cross-desktop fallbacks
    for cmd in (
        ["cinnamon-settings", "keyboard"],
        ["gnome-control-center", "keyboard"],
        ["systemsettings", "kcm_keys"],
    ):
        if which(cmd[0]):
            return cmd
    return None


def interpolate_temperature(intensity: float, warm_temp: int = WARM_TEMP_K) -> int:
    """Interpolate color temperature in Kelvin from neutral (6500K) to warm_temp."""
    clamped = max(0.0, min(1.0, float(intensity)))
    return int(round(NEUTRAL_TEMP_K + (warm_temp - NEUTRAL_TEMP_K) * clamped))


def _gamma_to_kelvin(gamma: str, intensity: float) -> int:
    """Estimate target Kelvin from gamma B channel while respecting intensity."""
    try:
        parts = [float(p) for p in gamma.strip().split(":")]
        if len(parts) == 3:
            blue = max(0.3, min(1.0, parts[2]))
            # Map blue=1.0 -> 6500K, blue=0.72 -> ~3800K, blue=0.5 -> ~2700K
            target = int(round(NEUTRAL_TEMP_K - (1.0 - blue) * 9500))
            target = max(1700, min(NEUTRAL_TEMP_K, target))
            return interpolate_temperature(intensity, target)
    except ValueError:
        pass
    return interpolate_temperature(intensity, WARM_TEMP_K)


def _list_connected_xrandr_outputs(
    run: Callable = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
    env: Mapping[str, str] | None = None,
) -> list[str]:
    environ = env if env is not None else os.environ
    if not which("xrandr") or not environ.get("DISPLAY"):
        return []
    try:
        proc = run(
            ["xrandr", "--listactivemonitors"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except OSError as exc:
        logger.warning("xrandr unavailable: %s", exc)
        return []
    if proc.returncode != 0:
        return []
    outputs: list[str] = []
    for line in proc.stdout.splitlines():
        m = re.match(r"^\s*\d+:\s+\S+\s+\S+\s+(\S+)\s*$", line)
        if m:
            outputs.append(m.group(1))
    return outputs


def apply_xrandr_gamma(
    gamma: str,
    run: Callable = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Apply RGB gamma (e.g. '1.0:0.86:0.72' or '1.0:1.0:1.0') on active X11 outputs."""
    outputs = _list_connected_xrandr_outputs(run=run, which=which, env=env)
    if not outputs:
        return False
    ok = True
    for output in outputs:
        try:
            proc = run(
                ["xrandr", "--output", output, "--gamma", gamma],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode != 0:
                logger.warning("xrandr %s --gamma %s failed: %s", output, gamma, proc.stderr.strip())
                ok = False
        except OSError as exc:
            logger.warning("xrandr error on %s: %s", output, exc)
            ok = False
    return ok


def _default_dbus_session_bus():
    import dbus

    return dbus.SessionBus()


class WarmFilterController:
    """Cross-desktop warm color filter with snapshot/restore on GNOME & KDE Wayland."""

    GNOME_SCHEMA = "org.gnome.settings-daemon.plugins.color"
    GNOME_KEYS = (
        "night-light-enabled",
        "night-light-temperature",
        "night-light-schedule-automatic",
        "night-light-schedule-from",
        "night-light-schedule-to",
    )

    def __init__(
        self,
        desktop_info: DesktopInfo | None = None,
        run: Callable = subprocess.run,
        which: Callable[[str], str | None] = shutil.which,
        env: Mapping[str, str] | None = None,
        session_bus_factory: Callable = _default_dbus_session_bus,
        gamma_interpolator: Callable[[str, float], str] | None = None,
        snapshot_path: Path | None = None,
    ) -> None:
        self.desktop_info = desktop_info or detect_desktop_env(env)
        self._run = run
        self._which = which
        self._env = env if env is not None else os.environ
        self._session_bus_factory = session_bus_factory
        self._gamma_interpolator = gamma_interpolator
        self._snapshot_path = snapshot_path
        self._gnome_snapshot: dict[str, str] | None = None
        self._kde_preview_active = False
        self._last_backend: str | None = None

    def _interpolate_gamma(self, target_gamma: str, intensity: float) -> str:
        if self._gamma_interpolator is not None:
            return self._gamma_interpolator(target_gamma, intensity)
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

    def apply(self, enabled: bool, target_gamma: str = "1.0:0.86:0.72", intensity: float = 1.0) -> bool:
        if not enabled or intensity <= 0.0:
            return self.restore()

        # On X11 sessions, prefer xrandr gamma ramp (smooth, zero persistent setting mutation).
        if self.desktop_info.is_x11:
            gamma = self._interpolate_gamma(target_gamma, intensity)
            if apply_xrandr_gamma(gamma, run=self._run, which=self._which, env=self._env):
                self._last_backend = "xrandr"
                return True

        # GNOME Wayland (or X11 without xrandr): gsettings Night Light with exact snapshot.
        if self.desktop_info.de == "gnome":
            temp = _gamma_to_kelvin(target_gamma, intensity)
            if self._gnome_apply(temp):
                self._last_backend = "gnome-night-light"
                return True

        # KDE Plasma Wayland (or X11 without xrandr): KWin NightLight/NightColor preview.
        if self.desktop_info.de == "kde":
            temp = _gamma_to_kelvin(target_gamma, intensity)
            if self._kde_apply(temp):
                self._last_backend = "kde-night-light"
                return True

        # Fallback: try xrandr even if session_type was unknown.
        if not self.desktop_info.is_x11 and self._env.get("DISPLAY"):
            gamma = self._interpolate_gamma(target_gamma, intensity)
            if apply_xrandr_gamma(gamma, run=self._run, which=self._which, env=self._env):
                self._last_backend = "xrandr"
                return True

        return False

    def restore(self) -> bool:
        ok = True
        if self._last_backend == "gnome-night-light" or self._gnome_snapshot is not None:
            ok = self._gnome_restore() and ok
        if self._last_backend == "kde-night-light" or self._kde_preview_active:
            ok = self._kde_stop_preview() and ok
        if self._last_backend == "xrandr" or (self.desktop_info.is_x11 and self._env.get("DISPLAY")):
            res = apply_xrandr_gamma("1.0:1.0:1.0", run=self._run, which=self._which, env=self._env)
            if self._last_backend == "xrandr":
                ok = res and ok
        self._last_backend = None
        return ok

    def _gnome_read_key(self, key: str) -> str | None:
        try:
            proc = self._run(
                ["gsettings", "get", self.GNOME_SCHEMA, key],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if proc.returncode == 0:
                return proc.stdout.strip()
        except OSError:
            pass
        return None

    def _gnome_write_key(self, key: str, value: str) -> bool:
        try:
            proc = self._run(
                ["gsettings", "set", self.GNOME_SCHEMA, key, value],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            return proc.returncode == 0
        except OSError:
            return False

    def _save_gnome_snapshot(self, snap: dict[str, str]) -> None:
        if self._snapshot_path is None:
            return
        try:
            self._snapshot_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".gnome-nl-",
                suffix=".json.tmp",
                dir=str(self._snapshot_path.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(snap, fh, ensure_ascii=False, indent=2)
                os.replace(tmp_name, self._snapshot_path)
            except Exception:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
                raise
        except OSError as exc:
            logger.warning("Unable to persist GNOME Night Light snapshot: %s", exc)

    def _load_gnome_snapshot(self) -> dict[str, str] | None:
        if self._snapshot_path is None or not self._snapshot_path.exists():
            return None
        try:
            raw = json.loads(self._snapshot_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): str(v) for k, v in raw.items() if k in self.GNOME_KEYS}
        except Exception as exc:
            logger.warning("Unable to read GNOME Night Light snapshot: %s", exc)
        return None

    def _clear_gnome_snapshot(self) -> None:
        if self._snapshot_path is None:
            return
        try:
            if self._snapshot_path.exists():
                self._snapshot_path.unlink()
        except OSError as exc:
            logger.warning("Unable to remove GNOME Night Light snapshot: %s", exc)

    def recover_if_dirty(self) -> bool:
        """Restore persisted GNOME Night Light settings if a prior session crashed."""
        snap = self._load_gnome_snapshot()
        if not snap:
            return False
        self._gnome_snapshot = snap
        ok = self._gnome_restore()
        if ok:
            logger.info("Recovered GNOME Night Light settings from persisted snapshot.")
        return ok

    def _gnome_apply(self, temperature: int) -> bool:
        if not self._which("gsettings"):
            return False
        if self._gnome_snapshot is None:
            snap = self._load_gnome_snapshot()
            if snap is None:
                snap = {}
                for key in self.GNOME_KEYS:
                    val = self._gnome_read_key(key)
                    if val is None:
                        return False
                    snap[key] = val
                self._save_gnome_snapshot(snap)
            self._gnome_snapshot = snap

        temp_clamped = max(1700, min(6500, int(temperature)))
        ok = True
        ok = self._gnome_write_key("night-light-schedule-automatic", "false") and ok
        ok = self._gnome_write_key("night-light-schedule-from", "0.0") and ok
        ok = self._gnome_write_key("night-light-schedule-to", "24.0") and ok
        ok = self._gnome_write_key("night-light-temperature", f"uint32 {temp_clamped}") and ok
        ok = self._gnome_write_key("night-light-enabled", "true") and ok
        return ok

    def _gnome_restore(self) -> bool:
        if self._gnome_snapshot is None:
            self._gnome_snapshot = self._load_gnome_snapshot()
        if self._gnome_snapshot is None:
            return True
        if not self._which("gsettings"):
            return False
        ok = True
        for key, value in self._gnome_snapshot.items():
            ok = self._gnome_write_key(key, value) and ok
        if ok:
            self._gnome_snapshot = None
            self._clear_gnome_snapshot()
        return ok

    def _kde_apply(self, temperature: int) -> bool:
        temp_clamped = max(1000, min(6500, int(temperature)))
        try:
            bus = self._session_bus_factory()
        except Exception as exc:
            logger.debug("KDE NightLight D-Bus unavailable: %s", exc)
            return False

        # Plasma 6 first, then Plasma 5 fallback.
        targets = (
            ("org.kde.KWin.NightLight", "/org/kde/KWin/NightLight", "org.kde.KWin.NightLight"),
            ("org.kde.KWin", "/ColorCorrect", "org.kde.kwin.ColorCorrect"),
        )
        for service, path, iface in targets:
            try:
                proxy = bus.get_object(service, path)
                import dbus

                itf = dbus.Interface(proxy, iface)
                itf.preview(dbus.UInt32(temp_clamped))
                self._kde_preview_active = True
                return True
            except Exception as exc:
                logger.debug("KDE NightLight preview via %s failed: %s", iface, exc)
                continue
        return False

    def _kde_stop_preview(self) -> bool:
        if not self._kde_preview_active:
            return True
        try:
            bus = self._session_bus_factory()
        except Exception:
            return False

        targets = (
            ("org.kde.KWin.NightLight", "/org/kde/KWin/NightLight", "org.kde.KWin.NightLight"),
            ("org.kde.KWin", "/ColorCorrect", "org.kde.kwin.ColorCorrect"),
        )
        for service, path, iface in targets:
            try:
                proxy = bus.get_object(service, path)
                import dbus

                itf = dbus.Interface(proxy, iface)
                itf.stopPreview()
                self._kde_preview_active = False
                return True
            except Exception:
                continue
        return False


def get_dbus_idle_seconds(
    info: DesktopInfo | None = None,
    session_bus_factory: Callable = _default_dbus_session_bus,
) -> float | None:
    """Query idle time in seconds via GNOME Mutter IdleMonitor or KDE ScreenSaver D-Bus."""
    de = (info or detect_desktop_env()).de
    if de == "gnome":
        try:
            bus = session_bus_factory()
            proxy = bus.get_object("org.gnome.Mutter.IdleMonitor", "/org/gnome/Mutter/IdleMonitor/Core")
            import dbus

            itf = dbus.Interface(proxy, "org.gnome.Mutter.IdleMonitor")
            return float(itf.GetIdletime()) / 1000.0
        except Exception as exc:
            logger.debug("GNOME IdleMonitor unavailable: %s", exc)
            return None
    if de == "kde":
        try:
            bus = session_bus_factory()
            proxy = bus.get_object("org.freedesktop.ScreenSaver", "/ScreenSaver")
            import dbus

            itf = dbus.Interface(proxy, "org.freedesktop.ScreenSaver")
            return float(itf.GetSessionIdleTime()) / 1000.0
        except Exception as exc:
            logger.debug("KDE ScreenSaver idle time unavailable: %s", exc)
            return None
    return None


def lock_session(
    info: DesktopInfo | None = None,
    run: Callable = subprocess.run,
    popen: Callable = subprocess.Popen,
    which: Callable[[str], str | None] = shutil.which,
) -> bool:
    """Lock the user session cleanly across systemd-logind, Cinnamon, GNOME, and KDE."""
    if which("loginctl"):
        try:
            proc = run(
                ["loginctl", "lock-session"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0:
                logger.info("Session locked via loginctl.")
                return True
            logger.warning("loginctl lock-session failed: %s", proc.stderr.strip())
        except OSError as exc:
            logger.warning("loginctl error: %s", exc)

    de = (info or detect_desktop_env()).de
    candidates: list[list[str]] = []
    if de == "cinnamon":
        candidates.append(["cinnamon-screensaver-command", "-l"])
    elif de == "gnome":
        candidates.append(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.gnome.ScreenSaver",
                "--object-path",
                "/org/gnome/ScreenSaver",
                "--method",
                "org.gnome.ScreenSaver.Lock",
            ]
        )
    elif de == "kde":
        candidates.append(["qdbus6", "org.freedesktop.ScreenSaver", "/ScreenSaver", "Lock"])
        candidates.append(["qdbus", "org.freedesktop.ScreenSaver", "/ScreenSaver", "Lock"])
        candidates.append(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.ScreenSaver",
                "--object-path",
                "/ScreenSaver",
                "--method",
                "org.freedesktop.ScreenSaver.Lock",
            ]
        )
    candidates.append(["xdg-screensaver", "lock"])

    for cmd in candidates:
        if not which(cmd[0]):
            continue
        try:
            popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            logger.info("Session locked via %s.", cmd[0])
            return True
        except OSError:
            continue
    return False


def subscribe_screensaver_signals(session_bus, callback: Callable[[bool], None]) -> int:
    """Subscribe to ActiveChanged signals across Cinnamon, GNOME, and Freedesktop ScreenSavers."""
    last_state: dict[str, bool | None] = {"active": None}

    def _dedup_handler(is_active) -> None:
        flag = bool(is_active)
        if last_state["active"] is flag:
            return
        last_state["active"] = flag
        callback(flag)

    targets = (
        ("org.cinnamon.ScreenSaver", "/org/cinnamon/ScreenSaver"),
        ("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver"),
        ("org.freedesktop.ScreenSaver", "/ScreenSaver"),
        ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver"),
    )
    count = 0
    for iface, path in targets:
        try:
            session_bus.add_signal_receiver(
                _dedup_handler,
                signal_name="ActiveChanged",
                dbus_interface=iface,
                path=path,
            )
            count += 1
        except Exception as exc:
            logger.debug("ScreenSaver signal %s %s unavailable: %s", iface, path, exc)
    return count


# ---------------------------------------------------------------------------
# Virtual desktops (KDE Plasma Wayland + GNOME Wayland helpers)
# ---------------------------------------------------------------------------


def get_kde_workspace_count(session_bus_factory: Callable = _default_dbus_session_bus) -> int | None:
    try:
        bus = session_bus_factory()
        import dbus

        proxy = bus.get_object("org.kde.KWin", "/VirtualDesktopManager")
        props = dbus.Interface(proxy, "org.freedesktop.DBus.Properties")
        count = int(props.Get("org.kde.KWin.VirtualDesktopManager", "count"))
        return max(1, count)
    except Exception:
        return None


def get_kde_current_workspace(session_bus_factory: Callable = _default_dbus_session_bus) -> int | None:
    try:
        bus = session_bus_factory()
        import dbus

        # Plasma 6 VirtualDesktopManager exposes current UUID + desktops list
        try:
            proxy = bus.get_object("org.kde.KWin", "/VirtualDesktopManager")
            props = dbus.Interface(proxy, "org.freedesktop.DBus.Properties")
            cur_id = str(props.Get("org.kde.KWin.VirtualDesktopManager", "current"))
            desktops = props.Get("org.kde.KWin.VirtualDesktopManager", "desktops")
            for idx, entry in enumerate(desktops):
                # Each entry is (position, uuid, name)
                if len(entry) >= 2 and str(entry[1]) == cur_id:
                    return idx
        except Exception:
            pass

        # Fallback: /KWin currentDesktop() (1-based)
        proxy = bus.get_object("org.kde.KWin", "/KWin")
        itf = dbus.Interface(proxy, "org.kde.KWin")
        cur = int(itf.currentDesktop())
        return max(0, cur - 1)
    except Exception:
        return None


def switch_kde_workspace(
    index: int,
    session_bus_factory: Callable = _default_dbus_session_bus,
) -> bool:
    if index < 0:
        return False
    try:
        bus = session_bus_factory()
        import dbus

        # Plasma 6 VirtualDesktopManager (property 'current' = desktop UUID)
        try:
            proxy = bus.get_object("org.kde.KWin", "/VirtualDesktopManager")
            props = dbus.Interface(proxy, "org.freedesktop.DBus.Properties")
            desktops = list(props.Get("org.kde.KWin.VirtualDesktopManager", "desktops"))
            if index < len(desktops) and len(desktops[index]) >= 2:
                props.Set("org.kde.KWin.VirtualDesktopManager", "current", str(desktops[index][1]))
                return True
        except Exception:
            pass

        # Fallback: /KWin setCurrentDesktop (1-based)
        proxy = bus.get_object("org.kde.KWin", "/KWin")
        itf = dbus.Interface(proxy, "org.kde.KWin")
        itf.setCurrentDesktop(int(index) + 1)
        return True
    except Exception as exc:
        logger.debug("KDE switch_workspace(%s) failed: %s", index, exc)
        return False


def get_gnome_workspace_count(
    run: Callable = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> int | None:
    if not which("gsettings"):
        return None
    try:
        proc = run(
            ["gsettings", "get", "org.gnome.desktop.wm.preferences", "num-workspaces"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip().isdigit():
            return max(1, int(proc.stdout.strip()))
    except OSError:
        pass
    return None
