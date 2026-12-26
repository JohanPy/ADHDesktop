"""Main ADHDesktop daemon: GTK/GLib loop, multi-DE ScreenSaver/login1 D-Bus, IPC, flock, and CalDAV sync."""

from __future__ import annotations

import argparse
import atexit
from dataclasses import asdict
from datetime import datetime
import fcntl
import logging
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from adhdesktop.actions import (
    DryRunActions,
    SystemActions,
    get_idle_seconds,
)
from adhdesktop.desktop_env import (
    detect_desktop_env,
    keyboard_settings_command,
    subscribe_screensaver_signals,
)
from adhdesktop.i18n import _, set_language
from adhdesktop.calendar_sync import (
    fetch_busy_events,
    fetch_events,
    load_busy_cache,
    load_cache,
    save_busy_cache,
    save_cache,
)
from adhdesktop.config import (
    BUSY_EVENTS_CACHE_PATH,
    DAY_PLAN_CACHE_PATH,
    DEFAULT_CACHE_DIR,
    DEFAULT_CONFIG_DIR,
    DEFAULT_CONFIG_PATH,
    DEFAULT_DATA_DIR,
    DISCOVERY_STATE_PATH,
    EVENTS_CACHE_PATH,
    STATE_CACHE_PATH,
    TASKS_DATA_PATH,
    TIME_LOG_PATH,
    Config,
    FeaturesConfig,
    RoutinePreset,
    ensure_default_config,
    load_config,
    migrate_legacy_paths,
    reset_discovery_only,
    reset_full_with_backup,
    save_config,
)
from adhdesktop.day_plan import (
    DayPlanEngine,
    load_day_plan,
    parse_subtasks_text,
    upcoming_coupure_warning,
)
from adhdesktop.discovery import DISCOVERY_STEPS, DiscoveryEngine, load_discovery_state
from adhdesktop.ipc import IPCServer
from adhdesktop.notes_bridge import append_inbox_line, clear_inbox, ensure_notes_dir, export_overview, scan_inbox
from adhdesktop.preferences_ui import PreferencesWindow
from adhdesktop.reservoir import ReservoirEngine, load_reservoir
from adhdesktop.reservoir_ui import ReservoirWindow
from adhdesktop.sas_ui import (
    DayPlanWindow,
    EveningRecapWindow,
    QuickCaptureDialog,
    QuickTaskDialog,
    TransitionSasWindow,
)
from adhdesktop.scheduler import CoupureScheduler, load_state
from adhdesktop.time_log import TimeLogStore
from adhdesktop.tray import TrayIcon

logger = logging.getLogger("adhdesktop")


def default_lock_path() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "adhdesktop.lock"
    return Path.home() / ".cache" / "adhdesktop" / "adhdesktop.lock"


def acquire_instance_lock(lock_path: Path | None = None):
    """Acquiert un verrou flock non bloquant pour empêcher deux instances simultanées."""
    path = lock_path or default_lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    fh.seek(0)
    fh.truncate()
    fh.write(f"{os.getpid()}\n")
    fh.flush()
    return fh


class _ParkingTitleAdapter:
    """Fournit le titre de la tâche active à SystemActions.open_parking sans modifier scheduler.py."""

    def __init__(self, inner: SystemActions, get_active_title) -> None:
        self._inner = inner
        self._get_active_title = get_active_title

    def notify(self, *args, **kwargs):
        return self._inner.notify(*args, **kwargs)

    def set_warm_filter(self, *args, **kwargs):
        return self._inner.set_warm_filter(*args, **kwargs)

    def is_media_active(self):
        return self._inner.is_media_active()

    def open_parking(self, event, now):
        return self._inner.open_parking(event, now, active_task_title=self._get_active_title())

    def lock_session(self):
        return self._inner.lock_session()


class CoupureDaemon:
    def __init__(self, dry_run: bool = False, test_discovery: bool = False) -> None:
        self.dry_run = dry_run
        self._test_discovery_bar = bool(test_discovery)
        migrate_legacy_paths()
        ensure_default_config(DEFAULT_CONFIG_PATH)
        self.config: Config = load_config(DEFAULT_CONFIG_PATH)
        set_language(self.config.language)

        if dry_run:
            self.backend = DryRunActions(send_notifications=True)
        else:
            self.backend = SystemActions(self.config, on_action=self._handle_notification_action)

        disc_state = load_discovery_state(DISCOVERY_STATE_PATH)
        self.discovery = DiscoveryEngine(
            state=disc_state,
            state_path=DISCOVERY_STATE_PATH if not dry_run else None,
        )
        res_state = load_reservoir(TASKS_DATA_PATH)
        self.reservoir = ReservoirEngine(
            config=self.config,
            state=res_state,
            state_path=TASKS_DATA_PATH if not dry_run else None,
        )
        if self.config.features.templates_recurrences:
            self.reservoir.spawn_due_recurrences()

        self.time_log = TimeLogStore(path=TIME_LOG_PATH)
        dp_state = load_day_plan(
            DAY_PLAN_CACHE_PATH,
            default_isolation=self.config.day_plan.isolation_enabled_default,
        )
        self.day_plan = DayPlanEngine(
            config=self.config,
            backend=self.backend,
            state=dp_state,
            state_path=DAY_PLAN_CACHE_PATH if not dry_run else None,
            on_task_sync=self._on_day_plan_task_sync,
            on_task_completed_log=self._on_task_completed_log,
        )

        sched_backend = (
            _ParkingTitleAdapter(
                self.backend,
                lambda: (self.day_plan.get_active_task().title if self.day_plan.get_active_task() else None),
            )
            if isinstance(self.backend, SystemActions)
            else self.backend
        )

        state = load_state(STATE_CACHE_PATH)
        self.scheduler = CoupureScheduler(
            config=self.config,
            backend=sched_backend,
            state=state,
            state_path=STATE_CACHE_PATH if not dry_run else None,
        )

        cached_events, last_sync = load_cache(EVENTS_CACHE_PATH)
        if cached_events:
            self.scheduler.set_events(cached_events, last_sync)

        busy_timed, busy_all_day, busy_sync = load_busy_cache(BUSY_EVENTS_CACHE_PATH)
        self.day_plan.set_calendar_context(
            coupure_events=self.scheduler.events,
            busy_timed_events=busy_timed,
            busy_all_day_events=busy_all_day,
            busy_last_sync=busy_sync,
        )

        self._screensaver_active = False
        self._sync_in_progress = False
        self._busy_sync_in_progress = False
        self._sync_timer_id: int | None = None
        self._buffer_timer_id: int | None = None
        self._overview_timer_id: int | None = None
        self._last_conflicts: list[str] = []
        self._inbox_scan_ticks: int = 0
        self._last_plan_date: str = self.day_plan.state.plan_date
        self._prefs_win: PreferencesWindow | None = None
        self._plan_win: DayPlanWindow | None = None
        self._sas_win: TransitionSasWindow | None = None
        self._quick_task_win: QuickTaskDialog | None = None
        self._reservoir_win: ReservoirWindow | None = None
        self._capture_win: QuickCaptureDialog | None = None
        self._recap_win: EveningRecapWindow | None = None

        self.tray = TrayIcon(
            on_snooze=lambda m: self._snooze(m),
            on_toggle_film=self._toggle_film,
            on_quick_cutoff=lambda: self._quick_cutoff(20, 30),
            on_open_parking=self._open_parking,
            on_sync=self.trigger_sync,
            on_open_prefs=lambda: self._open_prefs(0),
            on_quit=self.quit,
            on_open_plan=self._open_plan,
            on_open_quick_task=self._open_quick_task,
            on_quick_timer=lambda m: self._start_quick_timer(m),
            on_open_sas=self._open_sas,
            on_task_done=self._complete_active_task,
            on_toggle_isolation=self._set_isolation,
            on_open_reservoir=lambda: self._open_reservoir(0),
            get_routines=lambda: self.config.reservoir.routines,
            on_start_routine=self._start_routine,
            on_step_done=self._complete_current_step,
            on_open_capture=lambda: self._open_capture(urgent=False),
            on_open_recap=self._open_recap,
        )
        self.ipc = IPCServer(handler=self._handle_ipc_threadsafe)

        atexit.register(self._restore_display)

    def _restore_display(self) -> None:
        if not self.dry_run and isinstance(self.backend, SystemActions):
            self.backend.restore_warm_filter()
            self.scheduler.state.warm_filter_active = False
            self.scheduler.state.warm_filter_intensity = 0.0

    def _coupure_flags(self, status: dict | None = None) -> tuple[bool, bool]:
        st = status or self.scheduler.get_status()
        return (st.get("mode") == "active", bool(st.get("film_active")))

    def _handle_notification_action(self, action_id: str) -> None:
        """Dispatch les clics sur les boutons d'action libnotify vers le thread GTK."""
        def apply() -> bool:
            logger.info("Action notification cliquée : %s", action_id)
            c_active, f_active = self._coupure_flags()
            if action_id == "snooze_15":
                self._snooze(15)
            elif action_id == "snooze_30":
                self._snooze(30)
            elif action_id == "film":
                if self.scheduler.state.film_event_key is None:
                    self._toggle_film()
            elif action_id == "open_parking":
                self._open_parking()
            elif action_id == "open_plan":
                self._open_plan()
            elif action_id == "free_day":
                self.day_plan.set_free_day(True)
                self._refresh_ui()
            elif action_id == "open_sas":
                self._open_sas()
            elif action_id == "task_extend_15":
                ok, msg = self.day_plan.extend_active_task(15)
                if ok:
                    self.backend.notify(_("Block extended"), msg, urgency="low")
                self._refresh_ui()
            elif action_id == "task_extend_10":
                ok, msg = self.day_plan.extend_active_task(10)
                if ok:
                    self.backend.notify(_("Block extended"), msg, urgency="low")
                self._refresh_ui()
            elif action_id == "task_extend_5":
                ok, msg = self.day_plan.extend_active_task(5)
                if ok:
                    self.backend.notify(_("One-time grace"), msg, urgency="low")
                self._refresh_ui()
            elif action_id == "task_done":
                self._complete_active_task()
            elif action_id == "ignition_continue":
                ok, msg = self.day_plan.confirm_ignition_continue()
                if ok:
                    self.backend.notify(_("Block in progress"), msg, urgency="low")
                self._refresh_ui()
            elif action_id == "step_continue":
                self._refresh_ui()
            elif action_id == "open_recap":
                self._open_recap()
            elif action_id == "defer_remaining":
                _count, msg = self.day_plan.defer_all_remaining_to_tomorrow()
                self._schedule_overview_export()
                self.backend.notify(_("Deferred to tomorrow"), msg, urgency="low")
                self._refresh_ui()
            elif action_id == "afk_ignore":
                ok, msg = self.day_plan.resolve_afk("ignore", coupure_active=c_active, film_active=f_active)
                if ok:
                    self.backend.notify(_("Resumed"), msg, urgency="low")
                self._refresh_ui()
            elif action_id == "afk_credit":
                ok, msg = self.day_plan.resolve_afk("credit", coupure_active=c_active, film_active=f_active)
                if ok:
                    self.backend.notify(_("Off-screen time"), msg, urgency="low")
                self._refresh_ui()
            elif action_id == "afk_sas":
                self.day_plan.resolve_afk("sas", coupure_active=c_active, film_active=f_active)
                self._open_sas()
                self._refresh_ui()
            return False

        GLib.idle_add(apply)

    def _setup_dbus_signals(self) -> None:
        try:
            import dbus
            from dbus.mainloop.glib import DBusGMainLoop

            DBusGMainLoop(set_as_default=True)
            session_bus = dbus.SessionBus()
            count = subscribe_screensaver_signals(session_bus, self._on_screensaver_active_changed)
            logger.info("Subscribed to %d ScreenSaver D-Bus signal(s).", count)
        except Exception as exc:
            logger.warning("Unable to listen to ScreenSaver via D-Bus: %s", exc)

        try:
            import dbus

            system_bus = dbus.SystemBus()
            system_bus.add_signal_receiver(
                self._on_prepare_for_sleep,
                signal_name="PrepareForSleep",
                dbus_interface="org.freedesktop.login1.Manager",
                path="/org/freedesktop/login1",
            )
            logger.info("Listening to org.freedesktop.login1.Manager.PrepareForSleep.")
        except Exception as exc:
            logger.info("PrepareForSleep unavailable (silent fallback): %s", exc)

    def _on_screensaver_active_changed(self, is_active: bool) -> None:
        active_flag = bool(is_active)
        self._screensaver_active = active_flag
        if active_flag:
            logger.info("Session verrouillée détectée — pause chrono tâche.")
            self.day_plan.pause_active_task(reason="screensaver")
            self._refresh_ui()
        else:
            logger.info("Session déverrouillée détectée.")
            self.scheduler.on_screen_unlocked()
            self._tick()

    def _on_prepare_for_sleep(self, going_to_sleep: bool) -> None:
        if bool(going_to_sleep):
            logger.info("Mise en veille détectée (PrepareForSleep) — pause chrono tâche.")
            self.day_plan.on_prepare_for_sleep()
            self._refresh_ui()

    def _sync_buffer_timer(self, dp_status: dict) -> None:
        if dp_status.get("buffer_active"):
            if self._buffer_timer_id is None:
                self._buffer_timer_id = GLib.timeout_add_seconds(1, self._buffer_tick)
        else:
            if self._buffer_timer_id is not None:
                GLib.source_remove(self._buffer_timer_id)
                self._buffer_timer_id = None

    def _buffer_tick(self) -> bool:
        c_status = self.scheduler.get_status()
        c_active, f_active = self._coupure_flags(c_status)
        dp_status = self.day_plan.tick(
            coupure_active=c_active,
            film_active=f_active,
            screensaver_active=self._screensaver_active,
            idle_seconds=None,
        )
        self._refresh_ui(c_status, dp_status)
        if not dp_status.get("buffer_active"):
            self._buffer_timer_id = None
            return False
        return True

    def _on_day_plan_task_sync(self, **kwargs) -> int:
        new_synced = self.reservoir.sync_from_day_plan(**kwargs)
        self._schedule_overview_export()
        return new_synced

    def _on_task_completed_log(self, task) -> None:
        if self.dry_run:
            return
        if task.source_task_id:
            src = self.reservoir.get_task(task.source_task_id)
            actual_min = (src.total_actual_seconds if src else task.actual_seconds) / 60.0
            est_bucket = src.estimated_bucket if src else None
            log_key = task.source_task_id
            cat = (src.theme if src else None) or task.theme or task.context_name
        else:
            actual_min = task.actual_seconds / 60.0
            est_bucket = None
            log_key = task.id
            cat = task.theme or task.context_name
        self.time_log.record_completion(
            log_key=log_key,
            title=task.title,
            category=cat,
            profile=task.profile,
            estimated_minutes=task.estimated_minutes,
            actual_minutes=actual_min,
            estimated_bucket=est_bucket,
            snooze_count=task.snooze_count,
            is_quick_timer=task.is_quick_timer,
            is_routine=task.is_routine,
        )

    def _get_calibration_hint(self, category: str | None, estimated_minutes: int):
        return self.time_log.get_calibration(
            category=category,
            estimated_minutes=estimated_minutes,
            min_samples=self.config.day_plan.calibration_min_samples,
            window_size=self.config.day_plan.calibration_window_size,
        )

    def _schedule_overview_export(self) -> None:
        if self.dry_run or not self.config.features.notes_bridge:
            return
        if self._overview_timer_id is not None:
            return
        self._overview_timer_id = GLib.timeout_add_seconds(5, self._run_overview_export)

    def _run_overview_export(self) -> bool:
        self._overview_timer_id = None
        if not self.config.features.notes_bridge:
            return False
        try:
            export_overview(self.config, self.day_plan.get_status(), self.reservoir.state)
        except Exception as exc:
            logger.warning("Export tasks-overview.md failed: %s", exc)
        return False

    def _scan_notes_inbox(self) -> dict:
        if not self.config.features.notes_bridge:
            return {"imported_count": 0, "conflicted_copies": [], "skipped_too_fresh": False}
        res = scan_inbox(self.config, self.reservoir)
        self._last_conflicts = list(res.get("conflicted_copies", []))
        if res.get("imported_count", 0) > 0:
            self._schedule_overview_export()
            self._refresh_ui()
        return res

    def _refresh_ui(self, status: dict | None = None, dp_status: dict | None = None) -> None:
        st = status or self.scheduler.get_status()
        dp_st = dp_status or self.day_plan.get_status()
        self._sync_buffer_timer(dp_st)
        inbox_cnt = sum(1 for t in self.reservoir.state.tasks if t.status == "inbox")
        self.tray.update(st, dp_st, features=asdict(self.config.features), inbox_count=inbox_cnt)
        if self._prefs_win is not None:
            self._prefs_win.refresh_status(st)
        if self._plan_win is not None:
            self._plan_win.refresh(dp_st)
        if self._sas_win is not None:
            self._sas_win.refresh(dp_st)
        if self._reservoir_win is not None:
            self._reservoir_win.refresh()

    def _tick(self) -> bool:
        try:
            st = self.scheduler.tick()
            c_active, f_active = self._coupure_flags(st)
            idle_sec = None if self.dry_run else get_idle_seconds()
            self.day_plan.set_calendar_context(coupure_events=self.scheduler.events)
            dp_st = self.day_plan.tick(
                coupure_active=c_active,
                film_active=f_active,
                screensaver_active=self._screensaver_active,
                idle_seconds=idle_sec,
            )
            if dp_st.get("plan_date") != self._last_plan_date:
                self._last_plan_date = dp_st.get("plan_date", "")
                if self.config.features.templates_recurrences:
                    self.reservoir.spawn_due_recurrences()
                self._schedule_overview_export()
            self._inbox_scan_ticks += 1
            if self._inbox_scan_ticks >= 6:
                self._inbox_scan_ticks = 0
                if self.config.features.notes_bridge:
                    self._scan_notes_inbox()
            self._refresh_ui(st, dp_st)
        except Exception as exc:
            logger.exception("Erreur pendant le tick : %s", exc)
        return True

    def _schedule_sync_timer(self) -> None:
        if self._sync_timer_id is not None:
            GLib.source_remove(self._sync_timer_id)
        interval_sec = max(60, self.config.sync_interval_minutes * 60)
        self._sync_timer_id = GLib.timeout_add_seconds(interval_sec, self._periodic_sync)

    def _periodic_sync(self) -> bool:
        self.trigger_sync()
        return True

    def trigger_sync(self) -> None:
        self._scan_notes_inbox()
        self._trigger_busy_sync()
        if self._sync_in_progress:
            return
        if not self.config.is_configured:
            logger.info("Sync skipped: Nextcloud not configured.")
            if self._prefs_win is not None:
                self._prefs_win.on_sync_finished(False, _("Local mode — Nextcloud is not configured."))
            return
        self._sync_in_progress = True
        cfg_snapshot = self.config

        def worker() -> None:
            try:
                events = fetch_events(cfg_snapshot)
                now = datetime.now().astimezone()
                save_cache(events, now, EVENTS_CACHE_PATH)
                GLib.idle_add(self._on_sync_success, events, now)
            except Exception as exc:
                err_msg = str(exc)
                logger.warning("Sync CalDAV échouée (cache local conservé) : %s", err_msg)
                GLib.idle_add(self._on_sync_error, err_msg)

        threading.Thread(target=worker, daemon=True, name="caldav-sync").start()

    def _trigger_busy_sync(self) -> None:
        if self._busy_sync_in_progress:
            return
        if not self.config.day_plan.busy_calendar_url.strip():
            self.day_plan.set_calendar_context(
                busy_timed_events=[],
                busy_all_day_events=[],
                clear_busy_error=True,
            )
            return
        if not (self.config.username and self.config.app_password):
            return
        self._busy_sync_in_progress = True
        cfg_snapshot = self.config

        def worker() -> None:
            try:
                timed, all_day = fetch_busy_events(cfg_snapshot)
                now = datetime.now().astimezone()
                save_busy_cache(timed, all_day, now, BUSY_EVENTS_CACHE_PATH)
                GLib.idle_add(self._on_busy_sync_success, timed, all_day, now)
            except Exception as exc:
                err_msg = str(exc)
                logger.warning("Sync calendrier secondaire échouée (cache conservé) : %s", err_msg)
                GLib.idle_add(self._on_busy_sync_error, err_msg)

        threading.Thread(target=worker, daemon=True, name="caldav-busy-sync").start()

    def _on_busy_sync_success(self, timed: list, all_day: list, sync_time: datetime) -> bool:
        self.day_plan.set_calendar_context(
            busy_timed_events=timed,
            busy_all_day_events=all_day,
            busy_last_sync=sync_time,
            clear_busy_error=True,
        )
        self._busy_sync_in_progress = False
        self._refresh_ui()
        return False

    def _on_busy_sync_error(self, err_msg: str) -> bool:
        self.day_plan.set_calendar_context(busy_sync_error=err_msg)
        self._busy_sync_in_progress = False
        self._refresh_ui()
        return False

    def _on_sync_success(self, events: list, sync_time: datetime) -> bool:
        self.scheduler.set_events(events, sync_time)
        st = self.scheduler.tick(sync_time)
        self.day_plan.set_calendar_context(coupure_events=self.scheduler.events)
        self._refresh_ui(st)
        msg = _("Sync OK ({n} event(s) cached).").format(n=len(events))
        logger.info("CalDAV sync succeeded: %d event(s).", len(events))
        if self._prefs_win is not None:
            self._prefs_win.on_sync_finished(True, msg)
        self._sync_in_progress = False
        return False

    def _on_sync_error(self, err_msg: str) -> bool:
        self.scheduler.set_sync_error(err_msg)
        self._refresh_ui()
        if self._prefs_win is not None:
            self._prefs_win.on_sync_finished(
                False, _("Sync error (48h cache kept): {error}").format(error=err_msg)
            )
        self._sync_in_progress = False
        return False

    # ---------------- Actions Coupures (V1.1) ----------------

    def _snooze(self, minutes: int) -> tuple[bool, str]:
        self.discovery.record_active_day()
        ok, msg = self.scheduler.snooze(minutes)
        self._refresh_ui()
        if ok:
            self.backend.notify(_("Break snoozed"), msg, urgency="low")
        return ok, msg

    def _toggle_film(self) -> tuple[bool, str]:
        self.discovery.record_active_day()
        if self.scheduler.state.film_event_key is not None:
            ok, msg = self.scheduler.cancel_film_mode()
        else:
            ok, msg = self.scheduler.activate_film_mode()
        self._refresh_ui()
        if ok:
            self.backend.notify(_("Film Mode"), msg, urgency="low")
        return ok, msg

    def _quick_cutoff(self, in_minutes: int = 20, duration_minutes: int = 30) -> tuple[bool, str]:
        ok, msg = self.scheduler.add_quick_cutoff(
            in_minutes=in_minutes,
            duration_minutes=duration_minutes,
        )
        self.day_plan.set_calendar_context(coupure_events=self.scheduler.events)
        self._refresh_ui()
        if ok:
            self.backend.notify(_("Quick break scheduled"), msg, urgency="low")
        return ok, msg

    def _open_parking(self) -> None:
        if isinstance(self.backend, SystemActions):
            self.backend.open_parking_manual()
        else:
            logger.info("[DRY-RUN] Ouverture manuelle de %s", self.config.parking_file)

    # ---------------- Actions Plan du jour / Tâches (V1.2) ----------------

    def _start_quick_timer(
        self,
        minutes: int = 25,
        profile: str = "focus",
        title: str | None = None,
        ignition: bool = False,
    ) -> tuple[bool, str]:
        c_active, f_active = self._coupure_flags()
        ok, msg, _task = self.day_plan.start_quick_timer(
            minutes=minutes,
            profile=profile,
            title=title,
            coupure_active=c_active,
            film_active=f_active,
            ignition=ignition,
        )
        self._refresh_ui()
        if ok:
            self.backend.notify(_("Task timer started"), msg, urgency="low")
        return ok, msg

    def _complete_current_step(self) -> tuple[bool, str]:
        ok, msg, _all_done = self.day_plan.complete_current_step()
        self._schedule_overview_export()
        self._refresh_ui()
        if ok:
            self.backend.notify(_("Step checked"), msg, urgency="low")
        return ok, msg

    def _complete_active_task(self) -> tuple[bool, str]:
        ok, msg = self.day_plan.complete_task()
        self._refresh_ui()
        if ok:
            self.backend.notify(_("Task completed"), msg, urgency="low")
        return ok, msg

    def _set_isolation(self, enabled: bool) -> None:
        self.day_plan.set_isolation(enabled)
        self._refresh_ui()

    def _pick_from_reservoir(self, source_task_id: str) -> tuple[bool, str]:
        src = self.reservoir.get_task(source_task_id)
        if src is None:
            return False, _("Task not found in backlog.")
        if any(t.source_task_id == src.id and t.status != "done" for t in self.day_plan.state.tasks):
            return False, _("This task is already in the Day Plan.")
        block_min = self.reservoir.pick_block_minutes(src)
        profile = src.default_profile or "focus"
        if src.due_date:
            try:
                from datetime import date as _d

                if _d.fromisoformat(src.due_date[:10]) <= datetime.now().astimezone().date():
                    profile = "urgent"
            except ValueError:
                pass
        self.day_plan.add_task(
            title=src.title,
            profile=profile,
            estimated_minutes=block_min,
            context_name=src.context_name,
            resource_uri=src.resource_uri,
            source_task_id=src.id,
            theme=src.theme,
            subtasks=[{"title": s, "done": False} for s in src.next_subtasks],
            target_date=src.target_date,
            due_date=src.due_date,
            energy=src.energy,
            is_multisession=(src.estimated_bucket == "2h+"),
            deferred_days=src.deferred_days,
        )
        self._schedule_overview_export()
        self._refresh_ui()
        return True, _("Added to Day Plan: {title} ({m}m).").format(title=src.title, m=block_min)

    def _start_routine(self, routine: RoutinePreset | str) -> tuple[bool, str]:
        preset: RoutinePreset | None
        if isinstance(routine, RoutinePreset):
            preset = routine
        else:
            q = routine.strip().lower()
            preset = next((r for r in self.config.reservoir.routines if q in r.name.lower()), None)
        if preset is None:
            return False, _("Routine not found: {name}").format(name=routine)
        self.discovery.record_active_day()
        c_active, f_active = self._coupure_flags()
        ok, msg, _task = self.day_plan.start_quick_timer(
            minutes=preset.duration_minutes,
            profile=preset.profile,
            title=preset.name,
            coupure_active=c_active,
            film_active=f_active,
            is_routine=True,
        )
        self._schedule_overview_export()
        self._refresh_ui()
        if ok:
            self.backend.notify(_("Routine started"), msg, urgency="low")
        return ok, msg

    def _set_feature(self, key: str, enabled: bool) -> tuple[bool, str]:
        valid = {
            "reservoir",
            "notes_bridge",
            "templates_recurrences",
            "routines_bar",
            "ignition_5min",
            "subtasks_tunnel",
            "quick_capture",
            "evening_recap",
            "time_calibration",
            "guided_discovery",
        }
        if key not in valid:
            return False, _("Unknown feature: {key}").format(key=key)
        setattr(self.config.features, key, bool(enabled))
        if key == "notes_bridge" and enabled and not self.dry_run:
            ensure_notes_dir(self.config)
            self._scan_notes_inbox()
            self._schedule_overview_export()
        if key == "templates_recurrences" and enabled:
            self.reservoir.spawn_due_recurrences()
        if enabled:
            self.discovery.mark_activated(key)
        save_config(self.config, DEFAULT_CONFIG_PATH)
        self._refresh_ui()
        return True, _("Feature '{key}': {state}.").format(key=key, state=_("ON") if enabled else _("OFF"))

    def _handle_discovery_action(self, action: str, feature_key: str) -> None:
        if action == "enable":
            self._set_feature(feature_key, True)
            self._guide_feature(feature_key)
        elif action == "defer_today":
            self.discovery.defer_feature_today(feature_key)
        elif action in ("snooze", "snooze_2"):
            self.discovery.snooze_feature(feature_key, days=2)
        elif action == "snooze_7":
            self.discovery.snooze_feature(feature_key, days=7)
        elif action == "dismiss":
            self.discovery.dismiss_feature(feature_key)
        elif action == "undo":
            self._set_feature(feature_key, False)
            self.discovery.mark_deactivated_undo(feature_key)
        self._refresh_ui()

    def _copy_text_and_open_kbd(self, cmd: str) -> None:
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        cb.set_text(cmd, -1)
        cb.store()
        kcmd = keyboard_settings_command(detect_desktop_env())
        if kcmd:
            subprocess.Popen(kcmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.backend.notify(_("Shortcut copied"), cmd, urgency="low")

    def _open_notes_dir(self) -> None:
        nd = ensure_notes_dir(self.config)
        subprocess.Popen(["xdg-open", str(nd)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _guide_feature(self, feature_key: str) -> None:
        """Hands-on guided launch for every progressive feature."""
        if not bool(getattr(self.config.features, feature_key, False)):
            self._set_feature(feature_key, True)

        msg = _("✨ Enabled! Try it right now.")
        action_label: str | None = None
        action_cb = None

        if feature_key == "ignition_5min":
            msg = _("🚀 'Just 5 min' ready — enter a task below and click the highlighted button.")
            self._open_plan()
        elif feature_key == "subtasks_tunnel":
            msg = _("🎯 Steps unfolded below — write 1 per line, then check '✅ Step done' from the tray.")
            self._open_plan()
        elif feature_key == "quick_capture":
            msg = _("⚡ Quick capture ready — bind `adhdesktop capture` to a global shortcut.")
            action_label = _("⌨️ Configure shortcut")
            action_cb = lambda: self._copy_text_and_open_kbd("adhdesktop capture")
            self._open_plan()
            self._open_capture(urgent=False)
        elif feature_key == "reservoir":
            msg = _("🗂️ Backlog ready — dump tasks there and pick 3–5 suggestions in Day Plan.")
            action_label = _("🗂️ Open Backlog")
            action_cb = lambda: self._open_reservoir(1)
            self._open_reservoir(1)
        elif feature_key == "notes_bridge":
            inbox_path = Path(self.config.reservoir.notes_dir) / self.config.reservoir.inbox_filename
            msg = _("📥 Notes bridge ready — add a line in {path}").format(path=inbox_path)
            action_label = _("📂 Open folder")
            action_cb = self._open_notes_dir
            self._open_reservoir(0)
        elif feature_key == "templates_recurrences":
            msg = _("♻️ Templates ready — create a multi-step task in 1 click from the Templates tab.")
            action_label = _("♻️ Open Templates")
            action_cb = lambda: self._open_reservoir(2)
            self._open_reservoir(2)
        elif feature_key == "routines_bar":
            msg = _("🔁 Routines bar visible below (also in tray) — 1 click for Meal, Break, or Tidy.")
            self._open_plan()
        elif feature_key == "evening_recap":
            msg = _("🌅 Evening recap ready — offered quietly before your end-of-day break.")
            action_label = _("👁️ Preview now")
            action_cb = self._open_recap
            self._open_plan()
        elif feature_key == "time_calibration":
            n = self.time_log.completed_count()
            msg = _("📏 Time calibration active ({n}/3 logged tasks — hints appear under Duration once ≥3).").format(n=n)
            self._open_plan()

        if self._plan_win is not None:
            self._plan_win.guide_feature(feature_key, msg, action_label=action_label, action_cb=action_cb)

    def _seed_demo_logs(self) -> int:
        from datetime import timedelta

        now = datetime.now().astimezone()
        samples = [
            ("sim-demo-1", "Demo Work Task", "Work", 30, 40.0, 2),
            ("sim-demo-2", "Demo Deep Work", "Deep Work", 45, 55.0, 1),
            ("sim-demo-3", "Demo Admin Check", "Admin", 30, 35.0, 0),
        ]
        added = 0
        for key, title, cat, est, act, days_ago in samples:
            if self.time_log.record_completion(
                log_key=key,
                title=title,
                category=cat,
                profile="focus",
                estimated_minutes=est,
                actual_minutes=act,
                now=now - timedelta(days=days_ago),
            ):
                added += 1
        return added

    def _handle_sim_action(self, action: str) -> None:
        if action == "advance_1":
            self.discovery.advance_simulated_days(1, record_active=True)
        elif action == "advance_2":
            self.discovery.advance_simulated_days(2, record_active=True)
        elif action == "seed_logs":
            self._seed_demo_logs()
        elif action == "reset_day1":
            self._reset_discovery_live()
            return
        elif action == "close_bar":
            self._test_discovery_bar = False
        self._refresh_ui()

    def _reset_discovery_live(self) -> None:
        reset_discovery_only(DEFAULT_CONFIG_PATH, DISCOVERY_STATE_PATH)
        self.config.features = FeaturesConfig(guided_discovery=True)
        save_config(self.config, DEFAULT_CONFIG_PATH)
        self.discovery.reset_all()
        self._refresh_ui()
        self._open_plan()

    def _close_secondary_windows(self) -> None:
        for attr in (
            "_plan_win",
            "_sas_win",
            "_quick_task_win",
            "_reservoir_win",
            "_capture_win",
            "_recap_win",
            "_prefs_win",
        ):
            win = getattr(self, attr, None)
            if win is not None:
                win.destroy()
                setattr(self, attr, None)

    def _reset_full_live(self) -> Path:
        self._close_secondary_windows()
        self._restore_display()
        backup_dir = reset_full_with_backup(DEFAULT_CONFIG_DIR, DEFAULT_DATA_DIR, DEFAULT_CACHE_DIR)
        self.config = load_config(DEFAULT_CONFIG_PATH)
        set_language(self.config.language)
        self.tray.refresh_labels()
        if isinstance(self.backend, SystemActions):
            self.backend.config = self.config
        self.discovery.state = load_discovery_state(DISCOVERY_STATE_PATH)
        self.reservoir.state = load_reservoir(TASKS_DATA_PATH)
        self.reservoir.update_config(self.config)
        self.time_log = TimeLogStore(path=TIME_LOG_PATH)
        dp_state = load_day_plan(DAY_PLAN_CACHE_PATH, default_isolation=self.config.day_plan.isolation_enabled_default)
        self.day_plan.state = dp_state
        self.day_plan.update_config(self.config)
        self.scheduler.state = load_state(STATE_CACHE_PATH)
        self.scheduler.set_events([], None)
        self.scheduler.update_config(self.config)
        self.day_plan.set_calendar_context(
            coupure_events=[],
            busy_timed_events=[],
            busy_all_day_events=[],
            busy_last_sync=None,
        )
        self._refresh_ui()
        self._open_plan()
        return backup_dir

    def _should_show_welcome(self) -> bool:
        c_active, f_active = self._coupure_flags()
        suppressed = (
            c_active
            or f_active
            or self._screensaver_active
            or self.day_plan.state.free_day
            or (self.day_plan.get_active_task() is not None)
        )
        return self.config.features.guided_discovery and self.discovery.should_show_welcome(suppressed=suppressed)

    def _handle_welcome_action(self, action: str) -> None:
        if action == "complete":
            self.discovery.complete_welcome()
        elif action == "defer_today":
            self.discovery.defer_welcome_today()
        elif action == "open_nextcloud":
            self._open_prefs(1)
        self._refresh_ui()

    def _get_discovery_offer(self):
        c_active, f_active = self._coupure_flags()
        suppressed = (
            c_active
            or f_active
            or self._screensaver_active
            or self.day_plan.state.free_day
            or (self.day_plan.get_active_task() is not None)
        )
        return self.discovery.get_next_offer(
            self.config.features,
            suppressed=suppressed,
            completed_logs=self.time_log.completed_count(),
        )

    def _get_discovery_summary(self) -> dict:
        return self.discovery.get_progress_summary(
            self.config.features,
            completed_logs=self.time_log.completed_count(),
        )

    def _on_reservoir_task_done_log(self, task) -> None:
        if self.dry_run or task.total_actual_seconds < 300:
            return
        self.time_log.record_completion(
            log_key=task.id,
            title=task.title,
            category=task.theme or task.context_name,
            profile=task.default_profile or "focus",
            estimated_minutes=task.estimated_minutes,
            actual_minutes=task.total_actual_seconds / 60.0,
            estimated_bucket=task.estimated_bucket,
        )

    def _open_reservoir(self, initial_tab: int = 0) -> None:
        self.discovery.record_active_day()
        if self._reservoir_win is not None:
            self._reservoir_win.refresh()
            self._reservoir_win.present()
            return

        def on_close(*_) -> None:
            self._reservoir_win = None

        self._reservoir_win = ReservoirWindow(
            reservoir=self.reservoir,
            get_features=lambda: self.config.features,
            get_themes=lambda: self.config.reservoir.themes,
            get_conflicts=lambda: list(self._last_conflicts),
            on_send_to_today=lambda tid: self._pick_from_reservoir(tid),
            on_scan_inbox=lambda: self._scan_notes_inbox(),
            on_clear_inbox=lambda: clear_inbox(self.config, self.reservoir),
            on_changed=lambda: (self._schedule_overview_export(), self._refresh_ui()),
            initial_tab=initial_tab,
            get_calibration_hint=self._get_calibration_hint,
            on_task_done_log=self._on_reservoir_task_done_log,
        )
        self._reservoir_win.connect("destroy", on_close)

    def _open_capture(self, urgent: bool = False) -> None:
        self.discovery.record_active_day()
        if self._capture_win is not None:
            self._capture_win.destroy()
            self._capture_win = None

        def on_close(*_) -> None:
            self._capture_win = None

        active = self.day_plan.get_active_task()

        def _idea(txt: str) -> None:
            self.backend.append_parking_idea(txt, datetime.now().astimezone())
            self.backend.notify(_("Idea saved"), _("Added to idea parking: {txt}").format(txt=txt), urgency="low")

        def _tomorrow(txt: str) -> None:
            if self.config.features.reservoir:
                self.reservoir.add_for_tomorrow(txt)
                self._schedule_overview_export()
            else:
                self.day_plan.add_carry_over_for_tomorrow(txt)
            self._refresh_ui()
            self.backend.notify(_("Added for tomorrow"), txt, urgency="low")

        def _launch_urgent(title: str, mins: int, note: str) -> None:
            c_active, f_active = self._coupure_flags()
            self.day_plan.insert_urgent_task(
                title=title,
                minutes=mins,
                note_for_active=note,
                coupure_active=c_active,
                film_active=f_active,
            )
            self._schedule_overview_export()
            self._refresh_ui()

        self._capture_win = QuickCaptureDialog(
            active_task_title=active.title if active else None,
            on_idea=_idea,
            on_tomorrow=_tomorrow,
            on_preview_urgent=lambda mins: self.day_plan.preview_urgent_insertion(mins),
            on_launch_urgent=_launch_urgent,
            urgent_mode=urgent,
        )
        self._capture_win.connect("destroy", on_close)

    def _open_recap(self) -> None:
        self.discovery.record_active_day()
        if self._recap_win is not None:
            self._recap_win.refresh()
            self._recap_win.present()
            return

        def on_close(*_) -> None:
            self._recap_win = None

        self._recap_win = EveningRecapWindow(
            get_status=self.day_plan.get_status,
            on_defer_remaining=lambda: (
                res := self.day_plan.defer_all_remaining_to_tomorrow(),
                self._schedule_overview_export(),
                self._refresh_ui(),
                res,
            )[-1],
            on_parking_thought=lambda txt: self.backend.append_parking_idea(txt, datetime.now().astimezone()),
        )
        self._recap_win.connect("destroy", on_close)

    def _open_plan(self) -> None:
        self.discovery.record_active_day()
        if self._plan_win is not None:
            self._plan_win.refresh()
            self._plan_win.present()
            return

        def on_close(*_) -> None:
            self._plan_win = None

        def _add(title: str, profile: str, mins: int, ctx: str | None, res: str | None, start_now: bool) -> None:
            c_active, f_active = self._coupure_flags()
            self.day_plan.add_task(
                title=title,
                profile=profile,
                estimated_minutes=mins,
                context_name=ctx,
                resource_uri=res,
                start_now=start_now,
                coupure_active=c_active,
                film_active=f_active,
            )
            self._schedule_overview_export()
            self._refresh_ui()

        def _start(tid: str) -> None:
            c_active, f_active = self._coupure_flags()
            self.day_plan.start_task(tid, coupure_active=c_active, film_active=f_active)
            self._schedule_overview_export()
            self._refresh_ui()

        def _get_suggestions(nature: str, theme: str | None, energy: str | None) -> dict:
            exclude = {t.source_task_id for t in self.day_plan.state.tasks if t.source_task_id}
            return self.reservoir.get_suggestions(
                exclude_ids=exclude,
                nature=nature,
                theme=theme,
                energy=energy,
            )

        def _add_full(
            title: str,
            profile: str,
            mins: int,
            ctx: str | None,
            res: str | None,
            start_now: bool,
            steps_txt: str,
            ignition: bool,
        ) -> None:
            c_active, f_active = self._coupure_flags()
            subtasks = [s.to_dict() for s in parse_subtasks_text(steps_txt)] if steps_txt else []
            self.day_plan.add_task(
                title=title,
                profile=profile,
                estimated_minutes=mins,
                context_name=ctx,
                resource_uri=res,
                start_now=start_now,
                coupure_active=c_active,
                film_active=f_active,
                subtasks=subtasks,
                ignition=ignition,
            )
            self._schedule_overview_export()
            self._refresh_ui()

        self._plan_win = DayPlanWindow(
            get_status=self.day_plan.get_status,
            get_contexts=lambda: self.config.day_plan.contexts,
            on_add_task=_add,
            on_start_task=_start,
            on_delete_task=lambda tid: (self.day_plan.delete_task(tid), self._schedule_overview_export(), self._refresh_ui()),
            on_reorder_task=lambda tid, d: (self.day_plan.reorder_task(tid, d), self._schedule_overview_export(), self._refresh_ui()),
            on_update_profile=lambda tid, p: (self.day_plan.update_task_profile(tid, p), self._schedule_overview_export(), self._refresh_ui()),
            on_import_carry=lambda tid: (self.day_plan.import_carry_over(tid), self._schedule_overview_export(), self._refresh_ui()),
            on_dismiss_carry=lambda tid: (self.day_plan.dismiss_carry_over(tid), self._refresh_ui()),
            on_set_manual_busy=lambda m: (self.day_plan.set_manual_busy_minutes(m), self._refresh_ui()),
            on_set_all_day_blocked=lambda b: (self.day_plan.set_all_day_blocked(b), self._refresh_ui()),
            on_set_isolation=self._set_isolation,
            on_set_free_day=lambda b: (self.day_plan.set_free_day(b), self._refresh_ui()),
            on_open_sas=self._open_sas,
            get_features=lambda: self.config.features,
            get_themes=lambda: self.config.reservoir.themes,
            get_routines=lambda: self.config.reservoir.routines,
            get_discovery_offer=self._get_discovery_offer,
            on_discovery_action=self._handle_discovery_action,
            get_suggestions=_get_suggestions,
            on_pick_suggestion=lambda tid: self._pick_from_reservoir(tid),
            on_open_reservoir=lambda: self._open_reservoir(1),
            on_start_routine=self._start_routine,
            on_unstall_task=lambda tid, step: (self.reservoir.unstall_with_microstep(tid, step), self._schedule_overview_export(), self._refresh_ui()),
            on_park_stalled=lambda tid: (self.reservoir.park_stalled_task(tid), self._schedule_overview_export(), self._refresh_ui()),
            on_archive_stalled=lambda tid: (self.reservoir.archive_task(tid), self._schedule_overview_export(), self._refresh_ui()),
            get_calibration_hint=self._get_calibration_hint,
            on_add_task_full=_add_full,
            on_open_recap=self._open_recap,
            on_pause_resume=lambda tid, is_paused: (
                self.day_plan.resume_paused_task(tid) if is_paused else self.day_plan.pause_active_task("manual"),
                self._refresh_ui(),
            ),
            on_step_done=lambda _tid: self._complete_current_step(),
            on_task_done=lambda _tid: self._complete_active_task(),
            on_set_subtasks=lambda tid, txt: (
                self.day_plan.set_task_subtasks(tid, txt),
                self._schedule_overview_export(),
                self._refresh_ui(),
            ),
            on_open_discovery=lambda: self._open_prefs(4),
            get_discovery_summary=self._get_discovery_summary,
            should_show_welcome=self._should_show_welcome,
            on_welcome_action=self._handle_welcome_action,
            on_guide_feature=self._guide_feature,
            is_test_bar_visible=lambda: self._test_discovery_bar,
            on_sim_action=self._handle_sim_action,
        )
        self._plan_win.connect("destroy", on_close)

    def _open_quick_task(self) -> None:
        if self._quick_task_win is not None:
            self._quick_task_win.present()
            return

        def on_close(*_) -> None:
            self._quick_task_win = None

        def _launch(title: str, mins: int, profile: str, ctx: str | None, ignition: bool = False) -> None:
            c_active, f_active = self._coupure_flags()
            self.day_plan.add_task(
                title=title,
                profile=profile,
                estimated_minutes=mins,
                context_name=ctx,
                start_now=True,
                coupure_active=c_active,
                film_active=f_active,
                ignition=ignition,
            )
            self._refresh_ui()

        self._quick_task_win = QuickTaskDialog(
            contexts=self.config.day_plan.contexts,
            on_launch=lambda t, m, p, c: _launch(t, m, p, c, False),
            ignition_enabled=self.config.features.ignition_5min,
            on_launch_ignition=lambda t, m, p, c: _launch(t, m, p, c, True),
        )
        self._quick_task_win.connect("destroy", on_close)

    def _open_sas(self) -> None:
        if self._sas_win is not None:
            self._sas_win.refresh()
            self._sas_win.present()
            return

        def on_close(*_) -> None:
            self._sas_win = None

        def _apply_from(a_id: str | None, a_action: str | None, note: str) -> None:
            if not a_id or not a_action:
                return
            if a_action == "done":
                self.day_plan.complete_task(a_id, resume_note=note)
            elif a_action == "block_done":
                self.day_plan.finish_multisession_block(a_id, resume_note=note)
            elif a_action == "defer":
                self.day_plan.defer_task(a_id, resume_note=note)
            elif a_action == "later":
                self.day_plan.park_task_later_today(a_id, resume_note=note)
            self._schedule_overview_export()

        def _start_b(b_id: str, a_id: str | None, a_action: str | None, note: str, ignition: bool = False) -> None:
            c_active, f_active = self._coupure_flags()
            _apply_from(a_id, a_action, note)
            self.day_plan.start_task(b_id, coupure_active=c_active, film_active=f_active, ignition=ignition)
            self._refresh_ui()

        def _start_buf(b_id: str, a_id: str | None, a_action: str | None, note: str) -> None:
            c_active, f_active = self._coupure_flags()
            self.day_plan.start_buffer(
                next_task_id=b_id,
                from_task_id=a_id,
                from_action=a_action,
                resume_note=note,
                coupure_active=c_active,
                film_active=f_active,
            )
            self._refresh_ui()

        def _skip_buf() -> None:
            c_active, f_active = self._coupure_flags()
            self.day_plan.skip_buffer_and_start_now(coupure_active=c_active, film_active=f_active)
            self._refresh_ui()
            if self._sas_win is not None:
                self._sas_win.destroy()

        def _stop_all(a_id: str | None, a_action: str | None, note: str) -> None:
            _apply_from(a_id, a_action, note)
            self._refresh_ui()

        self._sas_win = TransitionSasWindow(
            get_status=self.day_plan.get_status,
            get_coupure_warning=lambda est: upcoming_coupure_warning(
                datetime.now().astimezone(), self.scheduler.events, est
            ),
            on_park_a=lambda tid, act, note: (_apply_from(tid, act, note), self._refresh_ui()),
            on_extend_a=lambda tid, mins: (self.day_plan.extend_active_task(mins, task_id=tid), self._refresh_ui()),
            on_start_b=_start_b,
            on_start_buffer=_start_buf,
            on_skip_buffer=_skip_buf,
            on_cancel_buffer=lambda: (self.day_plan.cancel_buffer(), self._refresh_ui()),
            on_stop_all=_stop_all,
            get_features=lambda: self.config.features,
            on_start_b_ignition=lambda b, a, act, n: _start_b(b, a, act, n, True),
            on_set_subtasks=lambda tid, txt: (self.day_plan.set_task_subtasks(tid, txt), self._schedule_overview_export(), self._refresh_ui()),
        )
        self._sas_win.connect("destroy", on_close)

    def _open_prefs(self, initial_tab: int = 0) -> None:
        if self._prefs_win is not None:
            self._prefs_win.select_tab(initial_tab)
            self._prefs_win.present()
            return

        def on_close(*_) -> None:
            self._prefs_win = None

        self._prefs_win = PreferencesWindow(
            config=self.config,
            get_status=self.scheduler.get_status,
            on_save_config=self._apply_new_config,
            on_snooze=self._snooze,
            on_toggle_film=self._toggle_film,
            on_quick_cutoff=lambda: self._quick_cutoff(20, 30),
            on_open_parking=self._open_parking,
            on_sync=self.trigger_sync,
            initial_tab=initial_tab,
            get_discovery_summary=self._get_discovery_summary,
            on_reset_discovery=lambda: (self.discovery.reset_dismissed_and_snoozes(), self._refresh_ui()),
            on_guide_feature=self._guide_feature,
            on_restart_onboarding=self._reset_discovery_live,
        )
        self._prefs_win.connect("destroy", on_close)

    def _apply_new_config(self, new_cfg: Config) -> None:
        old_lang = self.config.language
        save_config(new_cfg, DEFAULT_CONFIG_PATH)
        self.config = new_cfg
        if new_cfg.language != old_lang:
            set_language(new_cfg.language)
            self.tray.refresh_labels()
        if isinstance(self.backend, SystemActions):
            self.backend.config = new_cfg
        self.scheduler.update_config(new_cfg)
        self.day_plan.update_config(new_cfg)
        self.reservoir.update_config(new_cfg)
        if new_cfg.features.notes_bridge and not self.dry_run:
            ensure_notes_dir(new_cfg)
            self._scan_notes_inbox()
            self._schedule_overview_export()
        if new_cfg.features.templates_recurrences:
            self.reservoir.spawn_due_recurrences()
        self._schedule_sync_timer()
        self._trigger_busy_sync()
        self._refresh_ui()

    def _handle_ipc_threadsafe(self, req: dict) -> dict:
        """Exécute la commande IPC sur le thread GTK principal et renvoie le résultat."""
        done = threading.Event()
        result: dict = {"ok": False, "message": _("Internal timeout")}

        def run_on_main() -> bool:
            nonlocal result
            try:
                result = self._dispatch_command(req)
            except Exception as exc:
                result = {"ok": False, "message": str(exc)}
            finally:
                done.set()
            return False

        GLib.idle_add(run_on_main)
        done.wait(timeout=4.0)
        return result

    def _combined_status(self) -> dict:
        st = self.scheduler.get_status()
        st["day_plan"] = self.day_plan.get_status()
        st["features"] = asdict(self.config.features)
        st["reservoir_summary"] = self.reservoir.get_summary()
        return st

    def _dispatch_command(self, req: dict) -> dict:
        cmd = req.get("command", "")
        if cmd == "status":
            return {"ok": True, "status": self._combined_status()}
        if cmd == "snooze":
            minutes = int(req.get("minutes", 15))
            ok, msg = self._snooze(minutes)
            return {"ok": ok, "message": msg, "status": self._combined_status()}
        if cmd == "film":
            if req.get("cancel"):
                ok, msg = self.scheduler.cancel_film_mode()
            else:
                ok, msg = self.scheduler.activate_film_mode()
            self._refresh_ui()
            if ok:
                self.backend.notify(_("Film Mode"), msg, urgency="low")
            return {"ok": ok, "message": msg, "status": self._combined_status()}
        if cmd == "quick_cutoff":
            in_minutes = int(req.get("in_minutes", 20))
            duration_minutes = int(req.get("duration_minutes", 30))
            ok, msg = self._quick_cutoff(in_minutes, duration_minutes)
            return {"ok": ok, "message": msg, "status": self._combined_status()}
        if cmd == "open_plan":
            self._open_plan()
            return {"ok": True, "message": _("Day Plan opened.")}
        if cmd == "open_sas":
            self._open_sas()
            return {"ok": True, "message": _("Transition Sas opened.")}
        if cmd == "quick_task":
            mins = int(req.get("minutes", 25))
            profile = str(req.get("profile", "focus"))
            title = req.get("title")
            ignition = bool(req.get("ignition", False))
            ok, msg = self._start_quick_timer(mins, profile=profile, title=title, ignition=ignition)
            return {"ok": ok, "message": msg, "status": self._combined_status()}
        if cmd == "task_add":
            c_active, f_active = self._coupure_flags()
            task = self.day_plan.add_task(
                title=str(req.get("title", "")).strip() or _("Task"),
                profile=str(req.get("profile", "focus")),
                estimated_minutes=int(req.get("minutes", 30)),
                context_name=req.get("context") or None,
                resource_uri=req.get("resource") or None,
                start_now=bool(req.get("start", False)),
                coupure_active=c_active,
                film_active=f_active,
                ignition=bool(req.get("ignition", False)),
            )
            self._refresh_ui()
            return {
                "ok": True,
                "message": _("Task added: {title} ({m}m, {profile}).").format(
                    title=task.title, m=task.estimated_minutes, profile=task.profile
                ),
                "task": task.to_dict(),
                "status": self._combined_status(),
            }
        if cmd == "step_done":
            ok, msg = self._complete_current_step()
            return {"ok": ok, "message": msg, "status": self._combined_status()}
        if cmd == "open_capture":
            self._open_capture(urgent=bool(req.get("urgent", False)))
            return {"ok": True, "message": _("Quick capture opened.")}
        if cmd == "open_recap":
            self._open_recap()
            return {"ok": True, "message": _("Evening recap opened.")}
        if cmd == "stats":
            days = int(req.get("days", 30))
            return {"ok": True, "stats": self.time_log.compute_stats(days=days)}
        if cmd == "task_done":
            ok, msg = self._complete_active_task()
            return {"ok": ok, "message": msg, "status": self._combined_status()}
        if cmd == "isolation":
            mode = req.get("mode")
            if mode == "on":
                self._set_isolation(True)
            elif mode == "off":
                self._set_isolation(False)
            enabled = self.day_plan.state.isolation_enabled
            return {
                "ok": True,
                "message": _("Workspace isolation: {state}.").format(state=_("ON") if enabled else _("OFF")),
                "isolation_enabled": enabled,
            }
        if cmd == "open_reservoir":
            self._open_reservoir(int(req.get("tab", 0)))
            return {"ok": True, "message": _("Backlog window opened.")}
        if cmd == "inbox_add":
            txt = str(req.get("text", "")).strip()
            if not txt:
                return {"ok": False, "message": _("Empty text.")}
            if self.config.features.notes_bridge and not self.dry_run:
                append_inbox_line(self.config, txt)
            task = self.reservoir.add_task(title=txt, status="inbox")
            self._schedule_overview_export()
            self._refresh_ui()
            return {"ok": True, "message": _("Added to 'To triage': {title}").format(title=task.title)}
        if cmd == "inbox_sync":
            res = self._scan_notes_inbox()
            msg = _("Inbox scanned: {n} imported.").format(n=res["imported_count"])
            if res.get("skipped_too_fresh"):
                msg = _("Inbox skipped (modified too recently, mtime guard).")
            if res.get("conflicted_copies"):
                msg += _(" ⚠ Conflict(s): {files}").format(files=", ".join(res["conflicted_copies"]))
            return {"ok": True, "message": msg, "result": res}
        if cmd == "inbox_clear":
            ok, msg = clear_inbox(self.config, self.reservoir)
            self._schedule_overview_export()
            self._refresh_ui()
            return {"ok": ok, "message": msg}
        if cmd == "start_routine":
            ok, msg = self._start_routine(str(req.get("name", "")))
            return {"ok": ok, "message": msg, "status": self._combined_status()}
        if cmd == "features":
            return {"ok": True, "features": asdict(self.config.features)}
        if cmd == "set_feature":
            ok, msg = self._set_feature(str(req.get("key", "")), bool(req.get("enabled", True)))
            return {"ok": ok, "message": msg, "features": asdict(self.config.features)}
        if cmd == "export_overview":
            wrote, path = export_overview(self.config, self.day_plan.get_status(), self.reservoir.state)
            if path is None:
                return {"ok": False, "message": _("notes_bridge is disabled.")}
            return {
                "ok": True,
                "message": _("Overview updated: {path}").format(path=path)
                if wrote
                else _("Overview already up to date: {path}").format(path=path),
            }
        if cmd == "sync":
            if not self.config.is_configured:
                return {
                    "ok": False,
                    "message": _("Nextcloud is not configured. Open Preferences or run `adhdesktop login`."),
                }
            self.trigger_sync()
            return {"ok": True, "message": _("CalDAV sync triggered.")}
        if cmd == "open_parking":
            self._open_parking()
            return {"ok": True, "message": _("Opening {path}").format(path=self.config.parking_file)}
        if cmd == "open_prefs":
            tab = int(req.get("tab", 0))
            self._open_prefs(tab)
            return {"ok": True, "message": _("Preferences window opened.")}
        if cmd == "discovery_sim":
            sub = str(req.get("action", "status"))
            if sub == "advance":
                days = max(1, int(req.get("days", 2)))
                info = self.discovery.advance_simulated_days(days, record_active=True)
                self._test_discovery_bar = True
                self._refresh_ui()
                return {
                    "ok": True,
                    "message": _("Simulated +{d} day(s) → {date} (active day #{n}).").format(
                        d=days, date=info["effective_date"], n=info["active_days_count"]
                    ),
                    "summary": self._get_discovery_summary(),
                }
            if sub == "seed_logs":
                n = self._seed_demo_logs()
                self._test_discovery_bar = True
                self._refresh_ui()
                return {
                    "ok": True,
                    "message": _("Seeded {n} demo task log(s) (total: {tot}/3).").format(
                        n=n, tot=self.time_log.completed_count()
                    ),
                    "summary": self._get_discovery_summary(),
                }
            if sub == "bar":
                self._test_discovery_bar = bool(req.get("enabled", True))
                self._refresh_ui()
                if self._test_discovery_bar:
                    self._open_plan()
                return {
                    "ok": True,
                    "message": _("Delay test bar: {state}.").format(state=_("ON") if self._test_discovery_bar else _("OFF")),
                }
            if sub == "reset":
                self._reset_discovery_live()
                return {"ok": True, "message": _("Discovery reset to Day 1.")}
            summary = self._get_discovery_summary()
            return {"ok": True, "summary": {k: v for k, v in summary.items() if k not in ("steps", "next_offer")}, "next_offer": summary["next_offer"].feature_key if summary["next_offer"] else None}
        if cmd == "reset_discovery":
            self._reset_discovery_live()
            return {"ok": True, "message": _("Discovery reset to Day 1 (Day 1 welcome ready in Day Plan).")}
        if cmd == "reset_full":
            backup_dir = self._reset_full_live()
            return {
                "ok": True,
                "message": _("Full reset complete. Previous files backed up to: {path}").format(path=backup_dir),
                "backup_dir": str(backup_dir),
            }
        if cmd == "reload_config":
            self._apply_new_config(load_config(DEFAULT_CONFIG_PATH))
            return {"ok": True, "message": _("Configuration reloaded.")}
        return {"ok": False, "message": _("Unknown command: {cmd}").format(cmd=cmd)}

    def run(self) -> None:
        self._setup_dbus_signals()
        self.ipc.start()

        signal.signal(signal.SIGTERM, lambda *_: GLib.idle_add(self.quit))
        signal.signal(signal.SIGINT, lambda *_: GLib.idle_add(self.quit))

        self._tick()
        GLib.timeout_add_seconds(10, self._tick)
        self._schedule_sync_timer()
        if self.config.is_configured:
            GLib.timeout_add_seconds(2, lambda: (self.trigger_sync(), False)[1])

        logger.info("ADHDesktop started (dry_run=%s).", self.dry_run)
        Gtk.main()

    def quit(self) -> bool:
        logger.info("Clean shutdown of ADHDesktop.")
        self.day_plan.on_shutdown()
        if self._buffer_timer_id is not None:
            GLib.source_remove(self._buffer_timer_id)
            self._buffer_timer_id = None
        if self._overview_timer_id is not None:
            GLib.source_remove(self._overview_timer_id)
            self._overview_timer_id = None
        self.ipc.stop()
        self._restore_display()
        Gtk.main_quit()
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ADHDesktop daemon (multi-desktop tray + focus & breaks)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate lock and warm filter without system side effects")
    parser.add_argument("--test-discovery", action="store_true", help="Show the delay-testing bar in Day Plan")
    parser.add_argument("--debug", action="store_true", help="Verbose logging")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    lock_fh = None
    if not args.dry_run:
        lock_fh = acquire_instance_lock()
        if lock_fh is None:
            logger.warning("An instance of adhdesktop-daemon is already running.")
            print("adhdesktop-daemon is already running (lock active).", file=sys.stderr)
            return 1

    try:
        daemon = CoupureDaemon(dry_run=args.dry_run, test_discovery=args.test_discovery)
        daemon.run()
    finally:
        if lock_fh is not None:
            lock_fh.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
