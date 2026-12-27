"""GTK3 Preferences window: Dashboard, optional Nextcloud Login Flow v2, Settings, Planning & Discovery."""

from __future__ import annotations

from datetime import datetime
import threading
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from adhdesktop.calendar_sync import list_calendars, test_connection
from adhdesktop.config import (
    Config,
    ContextPreset,
    DayPlanConfig,
    FeaturesConfig,
    ReservoirConfig,
    is_autostart_enabled,
    server_url_from_caldav,
    set_autostart_enabled,
)
from adhdesktop.desktop_env import WarmFilterController, detect_desktop_env, keyboard_settings_command
from adhdesktop.discovery import DISCOVERY_STEPS, FEATURE_PACKS
from adhdesktop.i18n import LANGUAGE_LABELS, SUPPORTED_LANGUAGES, _
from adhdesktop.nextcloud_auth import (
    LoginFlowError,
    open_in_browser,
    poll_login_flow,
    start_login_flow,
)
from adhdesktop.ui_style import add_escape_close, install_app_css, make_pill_label


def _row(label_text: str, widget: Gtk.Widget) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    lbl = Gtk.Label(label=label_text, xalign=0)
    lbl.set_size_request(220, -1)
    box.pack_start(lbl, False, False, 0)
    box.pack_start(widget, True, True, 0)
    return box


class PreferencesWindow(Gtk.Window):
    """Interface complète permettant de tout piloter sans éditer de fichier."""

    def __init__(
        self,
        config: Config,
        get_status: Callable[[], dict],
        on_save_config: Callable[[Config], None],
        on_snooze: Callable[[int], tuple[bool, str]],
        on_toggle_film: Callable[[], tuple[bool, str]],
        on_quick_cutoff: Callable[[], tuple[bool, str]],
        on_open_parking: Callable[[], None],
        on_sync: Callable[[], None],
        initial_tab: int = 0,
        get_discovery_summary: Callable[[], dict] | None = None,
        on_reset_discovery: Callable[[], None] | None = None,
        on_guide_feature: Callable[[str], None] | None = None,
        on_restart_onboarding: Callable[[], None] | None = None,
        warm_filter: WarmFilterController | None = None,
    ) -> None:
        super().__init__(title=_("ADHDesktop — Dashboard & Preferences"))
        self.set_default_size(720, 620)
        self.set_border_width(12)
        self.set_icon_name("preferences-system-time")
        install_app_css()
        add_escape_close(self)

        self._config = config
        self._desktop_info = detect_desktop_env()
        self._warm_preview = warm_filter if warm_filter is not None else WarmFilterController(desktop_info=self._desktop_info)
        self._preview_timer_id: int | None = None
        self._get_status = get_status
        self._on_save_config = on_save_config
        self._on_snooze = on_snooze
        self._on_toggle_film = on_toggle_film
        self._on_quick_cutoff = on_quick_cutoff
        self._on_open_parking = on_open_parking
        self._on_sync = on_sync
        self._get_discovery_summary = get_discovery_summary
        self._on_reset_discovery = on_reset_discovery
        self._on_guide_feature = on_guide_feature
        self._on_restart_onboarding = on_restart_onboarding
        self._syncing_features = False
        self._disc_status_pills: dict[str, Gtk.Label] = {}
        self._login_cancel: threading.Event | None = None
        self._calendar_urls: list[str] = []
        self._busy_calendar_urls: list[str] = []
        self._context_rows: list[tuple[Gtk.Box, Gtk.Entry, Gtk.ComboBoxText]] = []

        self.connect("destroy", self._on_destroy)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(root)

        self._notebook = Gtk.Notebook()
        root.pack_start(self._notebook, True, True, 0)

        self._notebook.append_page(self._build_dashboard_tab(), Gtk.Label(label=_("Dashboard")))
        self._notebook.append_page(self._build_nextcloud_tab(), Gtk.Label(label=_("Nextcloud (optional)")))
        self._notebook.append_page(self._build_prefs_tab(), Gtk.Label(label=_("Preferences")))
        self._notebook.append_page(self._build_day_plan_tab(), Gtk.Label(label=_("Planning & Contexts")))
        self._notebook.append_page(self._build_discovery_tab(), Gtk.Label(label=_("✨ Discovery")))

        self._feedback = Gtk.Label(label="", xalign=0)
        self._feedback.set_line_wrap(True)
        root.pack_start(self._feedback, False, False, 0)

        btn_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_btn = Gtk.Button(label=_("Save settings"))
        save_btn.get_style_context().add_class("suggested-action")
        save_btn.connect("clicked", self._handle_save)
        close_btn = Gtk.Button(label=_("Close"))
        close_btn.connect("clicked", lambda *_: self.destroy())
        btn_bar.pack_end(save_btn, False, False, 0)
        btn_bar.pack_end(close_btn, False, False, 0)
        root.pack_start(btn_bar, False, False, 0)

        self.refresh_status()
        self.show_all()
        self._notebook.set_current_page(initial_tab)
        self._cancel_login_btn.set_visible(False)
        self._login_spinner.set_visible(False)

    def select_tab(self, tab_index: int) -> None:
        self._notebook.set_current_page(max(0, min(self._notebook.get_n_pages() - 1, int(tab_index))))

    def _set_feedback(self, text: str, is_error: bool = False) -> None:
        prefix = "⚠ " if is_error else "✓ "
        self._feedback.set_text(prefix + text if text else "")

    def _on_destroy(self, *_) -> None:
        if self._login_cancel is not None:
            self._login_cancel.set()
        if self._preview_timer_id is not None:
            GLib.source_remove(self._preview_timer_id)
            self._preview_timer_id = None
            if not self._get_status().get("warm_filter_active"):
                self._warm_preview.restore()

    def sync_config(self, config: Config) -> None:
        """Synchronize live config changes (e.g. from Discovery banner or CLI) into open widgets."""
        self._config = config
        self._syncing_features = True
        try:
            self._guided_switch.set_active(bool(config.features.guided_discovery))
            for key, sw in self._feat_switches.items():
                sw.set_active(bool(getattr(config.features, key, False)))
        finally:
            self._syncing_features = False
        self._refresh_discovery_progress()

    # ---------------- Onglet 1 : Tableau de bord ----------------

    def _build_dashboard_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_border_width(12)

        self._dash_status = Gtk.Label(xalign=0)
        self._dash_status.set_line_wrap(True)
        self._dash_sync = Gtk.Label(xalign=0)
        self._dash_sync.get_style_context().add_class("dim-label")
        self._dash_error = Gtk.Label(xalign=0)
        self._dash_error.set_line_wrap(True)
        box.pack_start(self._dash_status, False, False, 0)
        box.pack_start(self._dash_sync, False, False, 0)
        box.pack_start(self._dash_error, False, False, 0)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        b15 = Gtk.Button(label="⏸ +15m")
        b15.connect("clicked", lambda *_: self._dash_action(lambda: self._on_snooze(15)))
        b30 = Gtk.Button(label="⏸ +30m")
        b30.connect("clicked", lambda *_: self._dash_action(lambda: self._on_snooze(30)))
        self._dash_film_btn = Gtk.Button(label=_("🎬 Film Mode"))
        self._dash_film_btn.connect("clicked", lambda *_: self._dash_action(self._on_toggle_film))
        b_quick = Gtk.Button(label=_("⚡ Break 20m"))
        b_quick.connect("clicked", lambda *_: self._dash_action(self._on_quick_cutoff))
        b_park = Gtk.Button(label=_("📝 Parking"))
        b_park.connect("clicked", lambda *_: self._on_open_parking())
        self._sync_btn = Gtk.Button(label=_("🔄 Sync"))
        self._sync_btn.connect("clicked", self._handle_manual_sync)
        for btn in (b15, b30, self._dash_film_btn, b_quick, b_park, self._sync_btn):
            actions.pack_start(btn, True, True, 0)
        box.pack_start(actions, False, False, 0)

        lbl = Gtk.Label(
            label=f"<b>{GLib.markup_escape_text(_('Upcoming breaks cached (48h + quick breaks)'))}</b>",
            xalign=0,
        )
        lbl.set_use_markup(True)
        box.pack_start(lbl, False, False, 4)

        self._events_store = Gtk.ListStore(str, str, str)
        tree = Gtk.TreeView(model=self._events_store)
        for idx, title in enumerate((_("Start"), _("End"), _("Event"))):
            renderer = Gtk.CellRendererText()
            col = Gtk.TreeViewColumn(title, renderer, text=idx)
            col.set_expand(idx == 2)
            tree.append_column(col)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.add(tree)
        box.pack_start(scrolled, True, True, 0)
        return box

    def _dash_action(self, fn: Callable[[], tuple[bool, str]]) -> None:
        ok, msg = fn()
        self._set_feedback(msg, is_error=not ok)
        self.refresh_status()

    def _handle_manual_sync(self, *_) -> None:
        self._sync_btn.set_sensitive(False)
        self._set_feedback(_("CalDAV sync in progress…"))
        self._on_sync()

    def on_sync_finished(self, ok: bool, message: str) -> None:
        """Appelé par le daemon dès la fin réelle du thread CalDAV."""
        self._sync_btn.set_sensitive(True)
        self._set_feedback(message, is_error=not ok)
        self.refresh_status()

    def refresh_status(self, status: dict | None = None) -> None:
        st = status or self._get_status()
        self._dash_status.set_markup(f"<b>{GLib.markup_escape_text(st.get('summary_line', ''))}</b>")
        last_sync = st.get("last_sync")
        if last_sync:
            try:
                dt = datetime.fromisoformat(last_sync)
                sync_txt = _("Last sync: {ts}").format(ts=dt.strftime("%Y-%m-%d %H:%M:%S"))
            except ValueError:
                sync_txt = _("Last sync: {ts}").format(ts=last_sync)
        else:
            sync_txt = _("Last sync: never")
        if not st.get("configured", True):
            sync_txt += "  —  " + _("Local mode — Nextcloud Calendar optional")
        self._dash_sync.set_text(sync_txt)

        sync_error = st.get("last_sync_error")
        if sync_error:
            escaped = GLib.markup_escape_text(sync_error)
            hdr = GLib.markup_escape_text(_("⚠ Offline / sync error (48h cache active):"))
            self._dash_error.set_markup(f'<span color="#c01c28"><b>{hdr}</b> {escaped}</span>')
            self._dash_error.set_visible(True)
        else:
            self._dash_error.set_text("")
            self._dash_error.set_visible(False)

        if st.get("film_active"):
            self._dash_film_btn.set_label(_("↩ Cancel Film"))
        else:
            self._dash_film_btn.set_label(_("🎬 Film Mode"))

        self._events_store.clear()
        for evt in st.get("events", []):
            try:
                s = datetime.fromisoformat(evt["start"]).strftime("%a %Y-%m-%d %H:%M")
                e = datetime.fromisoformat(evt["end"]).strftime("%a %Y-%m-%d %H:%M")
            except ValueError:
                s, e = evt.get("start", ""), evt.get("end", "")
            prefix = "⚡ " if str(evt.get("uid", "")).startswith("local-") else ""
            self._events_store.append([s, e, prefix + evt.get("summary", _("Break"))])

    # ---------------- Onglet 2 : Nextcloud ----------------

    def _build_nextcloud_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(12)

        intro = Gtk.Label(
            label=_(
                "Optional: connect Nextcloud to sync scheduled breaks and busy time automatically "
                "(2FA-friendly browser login creating a revocable app password)."
            ),
            xalign=0,
        )
        intro.set_line_wrap(True)
        box.pack_start(intro, False, False, 0)

        self._caldav_entry = Gtk.Entry()
        self._caldav_entry.set_placeholder_text("https://cloud.example.org/remote.php/dav/calendars/...")
        self._caldav_entry.set_text(self._config.caldav_url)
        box.pack_start(_row(_("Calendar CalDAV URL:"), self._caldav_entry), False, False, 0)

        cal_picker_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._cal_combo = Gtk.ComboBoxText()
        self._cal_combo.connect("changed", self._handle_calendar_selected)
        self._load_cals_btn = Gtk.Button(label=_("Load my calendars"))
        self._load_cals_btn.connect("clicked", self._handle_load_calendars)
        cal_picker_box.pack_start(self._cal_combo, True, True, 0)
        cal_picker_box.pack_start(self._load_cals_btn, False, False, 0)
        box.pack_start(_row(_("Pick a calendar:"), cal_picker_box), False, False, 0)

        self._busy_cal_combo = Gtk.ComboBoxText()
        self._busy_cal_combo.append_text(_("None"))
        self._busy_cal_combo.set_active(0)
        self._busy_cal_combo.connect("changed", self._handle_busy_calendar_selected)
        box.pack_start(_row(_("Busy calendar (read-only):"), self._busy_cal_combo), False, False, 0)

        self._busy_url_entry = Gtk.Entry()
        self._busy_url_entry.set_placeholder_text(_("Optional — CalDAV URL for meetings/classes"))
        self._busy_url_entry.set_text(self._config.day_plan.busy_calendar_url)
        box.pack_start(_row(_("Busy calendar URL:"), self._busy_url_entry), False, False, 0)

        self._busy_email_entry = Gtk.Entry()
        self._busy_email_entry.set_placeholder_text(_("Optional — filter out declined invites"))
        self._busy_email_entry.set_text(self._config.day_plan.busy_user_email)
        box.pack_start(_row(_("My email (PARTSTAT:DECLINED):"), self._busy_email_entry), False, False, 0)

        auth_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._browser_login_btn = Gtk.Button(label=_("🌐 Connect via browser (Nextcloud)"))
        self._browser_login_btn.get_style_context().add_class("suggested-action")
        self._browser_login_btn.connect("clicked", self._handle_browser_login)
        self._cancel_login_btn = Gtk.Button(label=_("Cancel"))
        self._cancel_login_btn.connect("clicked", self._handle_cancel_login)
        self._login_spinner = Gtk.Spinner()
        auth_box.pack_start(self._browser_login_btn, False, False, 0)
        auth_box.pack_start(self._cancel_login_btn, False, False, 0)
        auth_box.pack_start(self._login_spinner, False, False, 0)
        box.pack_start(auth_box, False, False, 4)

        self._login_status = Gtk.Label(label="", xalign=0)
        self._login_status.set_line_wrap(True)
        box.pack_start(self._login_status, False, False, 0)

        box.pack_start(Gtk.Separator(), False, False, 6)

        manual_lbl = Gtk.Label(
            label=f"<b>{GLib.markup_escape_text(_('Or enter credentials manually (app password)'))}</b>",
            xalign=0,
        )
        manual_lbl.set_use_markup(True)
        box.pack_start(manual_lbl, False, False, 0)

        self._user_entry = Gtk.Entry()
        self._user_entry.set_text(self._config.username)
        box.pack_start(_row(_("Nextcloud username:"), self._user_entry), False, False, 0)

        self._pass_entry = Gtk.Entry()
        self._pass_entry.set_visibility(False)
        self._pass_entry.set_invisible_char("•")
        self._pass_entry.set_text(self._config.app_password)
        box.pack_start(_row(_("App password:"), self._pass_entry), False, False, 0)

        test_btn = Gtk.Button(label=_("Test CalDAV connection"))
        test_btn.connect("clicked", self._handle_test_connection)
        test_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        test_box.pack_start(test_btn, False, False, 0)
        box.pack_start(test_box, False, False, 4)

        note = Gtk.Label(
            label=_("Credentials are stored locally in ~/.config/adhdesktop/config.toml (mode 600)."),
            xalign=0,
        )
        note.get_style_context().add_class("dim-label")
        box.pack_end(note, False, False, 0)
        return box

    def _handle_load_calendars(self, *_) -> None:
        server = server_url_from_caldav(self._caldav_entry.get_text())
        user = self._user_entry.get_text().strip()
        pwd = self._pass_entry.get_text().strip()
        if not server or not user or not pwd:
            self._set_feedback(_("Connect to Nextcloud first to list your calendars."), is_error=True)
            return

        self._load_cals_btn.set_sensitive(False)
        self._set_feedback(_("Loading calendar list…"))

        def worker() -> None:
            try:
                items = list_calendars(server, user, pwd)
            except Exception as exc:
                GLib.idle_add(self._on_calendars_loaded, None, str(exc))
                return
            GLib.idle_add(self._on_calendars_loaded, items, None)

        threading.Thread(target=worker, daemon=True, name="caldav-list").start()

    def _on_calendars_loaded(self, items: list[tuple[str, str]] | None, err: str | None) -> bool:
        self._load_cals_btn.set_sensitive(True)
        if err:
            self._set_feedback(_("Unable to list calendars: {error}").format(error=err), is_error=True)
            return False
        self._cal_combo.remove_all()
        self._calendar_urls = []
        self._busy_cal_combo.remove_all()
        self._busy_calendar_urls = [""]
        self._busy_cal_combo.append_text(_("None"))

        current = self._caldav_entry.get_text().strip().rstrip("/")
        current_busy = self._busy_url_entry.get_text().strip().rstrip("/")
        active_idx = -1
        busy_active_idx = 0
        for idx, (name, url) in enumerate(items or []):
            self._cal_combo.append_text(name)
            self._calendar_urls.append(url)
            self._busy_cal_combo.append_text(name)
            self._busy_calendar_urls.append(url)
            if url.rstrip("/") == current:
                active_idx = idx
            if current_busy and url.rstrip("/") == current_busy:
                busy_active_idx = idx + 1
        if active_idx >= 0:
            self._cal_combo.set_active(active_idx)
        self._busy_cal_combo.set_active(busy_active_idx)
        self._set_feedback(_("{n} calendar(s) found.").format(n=len(self._calendar_urls)))
        return False

    def _handle_calendar_selected(self, combo: Gtk.ComboBoxText) -> None:
        idx = combo.get_active()
        if 0 <= idx < len(self._calendar_urls):
            self._caldav_entry.set_text(self._calendar_urls[idx])

    def _handle_busy_calendar_selected(self, combo: Gtk.ComboBoxText) -> None:
        idx = combo.get_active()
        if 0 <= idx < len(self._busy_calendar_urls):
            self._busy_url_entry.set_text(self._busy_calendar_urls[idx])

    def _handle_browser_login(self, *_) -> None:
        server = server_url_from_caldav(self._caldav_entry.get_text())
        if not server:
            self._set_feedback(_("Invalid CalDAV URL."), is_error=True)
            return

        cancel = threading.Event()
        self._login_cancel = cancel
        self._browser_login_btn.set_sensitive(False)
        self._cancel_login_btn.set_visible(True)
        self._login_spinner.set_visible(True)
        self._login_spinner.start()
        self._login_status.set_text(_("Opening browser… approve access then return here."))

        def worker() -> None:
            try:
                session = start_login_flow(server)
                open_in_browser(session.login_url)
                creds = poll_login_flow(session, cancel_event=cancel)
            except LoginFlowError as exc:
                GLib.idle_add(self._on_login_done, None, str(exc))
                return
            GLib.idle_add(self._on_login_done, creds, None)

        threading.Thread(target=worker, daemon=True, name="nextcloud-login").start()

    def _handle_cancel_login(self, *_) -> None:
        if self._login_cancel is not None:
            self._login_cancel.set()

    def _on_login_done(self, creds, err: str | None) -> bool:
        self._login_spinner.stop()
        self._login_spinner.set_visible(False)
        self._cancel_login_btn.set_visible(False)
        self._browser_login_btn.set_sensitive(True)
        self._login_cancel = None

        if err:
            self._login_status.set_text(err)
            self._set_feedback(err, is_error=True)
            return False

        self._user_entry.set_text(creds.login_name)
        self._pass_entry.set_text(creds.app_password)
        self._login_status.set_text(
            _("Connected as {user}. Saving automatically…").format(user=creds.login_name)
        )
        self._handle_save()
        self._handle_load_calendars()
        self._on_sync()
        return False

    def _handle_test_connection(self, *_) -> None:
        candidate = self._collect_config()
        self._set_feedback(_("Testing CalDAV connection…"))

        def worker() -> None:
            try:
                msg = test_connection(candidate)
            except Exception as exc:
                GLib.idle_add(self._set_feedback, str(exc), True)
                return
            GLib.idle_add(self._set_feedback, msg, False)

        threading.Thread(target=worker, daemon=True, name="caldav-test").start()

    # ---------------- Onglet 3 : Préférences ----------------

    def _build_prefs_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(12)

        self._lang_combo = Gtk.ComboBoxText()
        for code in SUPPORTED_LANGUAGES:
            lbl = _("System default") if code == "auto" else LANGUAGE_LABELS[code]
            self._lang_combo.append(code, lbl)
        self._lang_combo.set_active_id(self._config.language)
        if self._lang_combo.get_active_id() is None:
            self._lang_combo.set_active_id("auto")
        box.pack_start(_row(_("Language:"), self._lang_combo), False, False, 0)

        park_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._parking_entry = Gtk.Entry()
        self._parking_entry.set_text(self._config.parking_file)
        browse_btn = Gtk.Button(label=_("Browse…"))
        browse_btn.connect("clicked", self._handle_browse_parking)
        park_box.pack_start(self._parking_entry, True, True, 0)
        park_box.pack_start(browse_btn, False, False, 0)
        box.pack_start(_row(_("Idea parking file:"), park_box), False, False, 0)

        self._editor_entry = Gtk.Entry()
        self._editor_entry.set_placeholder_text(_("Auto-detected per desktop"))
        self._editor_entry.set_text(self._config.editor)
        box.pack_start(_row(_("Text/Markdown editor:"), self._editor_entry), False, False, 0)

        self._spin_pre = Gtk.SpinButton.new_with_range(2, 120, 1)
        self._spin_pre.set_value(self._config.pre_landing_minutes)
        box.pack_start(_row(_("Pre-landing (min before):"), self._spin_pre), False, False, 0)

        self._spin_landing = Gtk.SpinButton.new_with_range(1, 60, 1)
        self._spin_landing.set_value(self._config.landing_minutes)
        box.pack_start(_row(_("Parking landing (min):"), self._spin_landing), False, False, 0)

        self._spin_relock = Gtk.SpinButton.new_with_range(1, 30, 1)
        self._spin_relock.set_value(self._config.relock_delay_minutes)
        box.pack_start(_row(_("Anti-relapse relock (min):"), self._spin_relock), False, False, 0)

        self._spin_sync = Gtk.SpinButton.new_with_range(1, 60, 1)
        self._spin_sync.set_value(self._config.sync_interval_minutes)
        box.pack_start(_row(_("Sync interval (min):"), self._spin_sync), False, False, 0)

        self._spin_horizon = Gtk.SpinButton.new_with_range(1, 24, 1)
        self._spin_horizon.set_value(self._config.countdown_horizon_hours)
        box.pack_start(_row(_("Show countdown horizon (h):"), self._spin_horizon), False, False, 0)

        self._spin_film = Gtk.SpinButton.new_with_range(15, 240, 5)
        self._spin_film.set_value(self._config.film_mode_window_minutes)
        box.pack_start(_row(_("Film Mode window (min before):"), self._spin_film), False, False, 0)

        self._warm_switch = Gtk.Switch()
        self._warm_switch.set_active(self._config.warm_filter_enabled)
        self._warm_switch.set_halign(Gtk.Align.START)
        box.pack_start(_row(_("Warm screen filter (pre-break):"), self._warm_switch), False, False, 0)

        self._spin_ramp = Gtk.SpinButton.new_with_range(0, 20, 1)
        self._spin_ramp.set_value(self._config.warm_filter_ramp_minutes)
        box.pack_start(_row(_("Warm filter ramp (min, 0=instant):"), self._spin_ramp), False, False, 0)

        gamma_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._gamma_entry = Gtk.Entry()
        self._gamma_entry.set_text(self._config.warm_filter_gamma)
        test_gamma = Gtk.Button(label=_("Test (3 s)"))
        test_gamma.connect("clicked", self._handle_test_gamma)
        gamma_box.pack_start(self._gamma_entry, True, True, 0)
        gamma_box.pack_start(test_gamma, False, False, 0)
        box.pack_start(_row(_("Warm filter RGB gamma:"), gamma_box), False, False, 0)

        self._media_switch = Gtk.Switch()
        self._media_switch.set_active(self._config.media_detection_enabled)
        self._media_switch.set_halign(Gtk.Align.START)
        box.pack_start(_row(_("Video / call detection (Film Mode):"), self._media_switch), False, False, 0)

        self._autostart_switch = Gtk.Switch()
        self._autostart_switch.set_active(is_autostart_enabled())
        self._autostart_switch.set_halign(Gtk.Align.START)
        box.pack_start(_row(_("Launch on session startup:"), self._autostart_switch), False, False, 0)

        return box

    def _handle_browse_parking(self, *_) -> None:
        dialog = Gtk.FileChooserDialog(
            title=_("Choose idea parking file"),
            parent=self,
            action=Gtk.FileChooserAction.SAVE,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL,
            Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OK,
            Gtk.ResponseType.OK,
        )
        dialog.set_filename(self._parking_entry.get_text())
        if dialog.run() == Gtk.ResponseType.OK and dialog.get_filename():
            self._parking_entry.set_text(dialog.get_filename())
        dialog.destroy()

    def _handle_test_gamma(self, *_) -> None:
        if self._get_status().get("warm_filter_active"):
            self._set_feedback(_("A break warm filter is already active."), is_error=False)
            return
        if self._preview_timer_id is not None:
            GLib.source_remove(self._preview_timer_id)
            self._preview_timer_id = None
        gamma = self._gamma_entry.get_text().strip() or "1.0:0.86:0.72"
        if not self._warm_preview.apply(True, target_gamma=gamma, intensity=1.0):
            self._set_feedback(
                _("Unable to apply warm filter on {de} (check RGB gamma or display backend).").format(
                    de=self._desktop_info.display_name
                ),
                is_error=True,
            )
            return
        self._set_feedback(_("Warm filter preview ({gamma}) for 3 seconds…").format(gamma=gamma))

        def restore() -> bool:
            self._preview_timer_id = None
            st = self._get_status()
            if not st.get("warm_filter_active"):
                self._warm_preview.restore()
            return False

        self._preview_timer_id = GLib.timeout_add(3000, restore)

    # ---------------- Onglet 4 : Planification & Contextes ----------------

    def _build_day_plan_tab(self) -> Gtk.Widget:
        dp = self._config.day_plan
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(12)

        self._dp_enabled = Gtk.Switch()
        self._dp_enabled.set_active(dp.enabled)
        self._dp_enabled.set_halign(Gtk.Align.START)
        box.pack_start(_row(_("Enable Day Plan:"), self._dp_enabled), False, False, 0)

        self._dp_buffer_ratio = Gtk.SpinButton.new_with_range(0, 80, 5)
        self._dp_buffer_ratio.set_value(int(round(dp.buffer_ratio * 100)))
        box.pack_start(_row(_("Day buffer margin (%):"), self._dp_buffer_ratio), False, False, 0)

        days_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._dp_day_checks: dict[int, Gtk.CheckButton] = {}
        for day_idx, short_lbl in enumerate((_("Mon"), _("Tue"), _("Wed"), _("Thu"), _("Fri"), _("Sat"), _("Sun"))):
            cb = Gtk.CheckButton(label=short_lbl)
            cb.set_active(day_idx in dp.workdays)
            self._dp_day_checks[day_idx] = cb
            days_box.pack_start(cb, False, False, 0)
        box.pack_start(_row(_("Workdays:"), days_box), False, False, 0)

        self._dp_t5 = Gtk.SpinButton.new_with_range(0, 30, 1)
        self._dp_t5.set_value(dp.task_t5_minutes)
        box.pack_start(_row(_("Task pre-alert T-X (min):"), self._dp_t5), False, False, 0)

        self._dp_buf_min = Gtk.SpinButton.new_with_range(1, 20, 1)
        self._dp_buf_min.set_value(dp.buffer_minutes)
        box.pack_start(_row(_("Transition buffer (min):"), self._dp_buf_min), False, False, 0)

        self._dp_afk_min = Gtk.SpinButton.new_with_range(0, 60, 1)
        self._dp_afk_min.set_value(dp.afk_pause_minutes)
        box.pack_start(_row(_("Idle AFK pause (min, 0=OFF):"), self._dp_afk_min), False, False, 0)

        self._dp_iso_default = Gtk.Switch()
        self._dp_iso_default.set_active(dp.isolation_enabled_default)
        self._dp_iso_default.set_halign(Gtk.Align.START)
        box.pack_start(_row(_("Workspace isolation by default:"), self._dp_iso_default), False, False, 0)

        self._dp_browser_cmd = Gtk.Entry()
        self._dp_browser_cmd.set_text(" ".join(dp.browser_new_window_cmd))
        box.pack_start(_row(_("Isolated browser command:"), self._dp_browser_cmd), False, False, 0)

        ctx_hdr = Gtk.Label(
            label=f"<b>{GLib.markup_escape_text(_('Contexts & virtual desktops (1-based)'))}</b>",
            xalign=0,
        )
        ctx_hdr.set_use_markup(True)
        box.pack_start(ctx_hdr, False, False, 4)

        self._contexts_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.add(self._contexts_box)
        box.pack_start(scrolled, True, True, 0)

        for ctx in dp.contexts:
            self._append_context_row(ctx.name, ctx.workspace_index)

        add_ctx_btn = Gtk.Button(label=_("➕ Add a context"))
        add_ctx_btn.connect("clicked", lambda *_: self._append_context_row("", None))
        btn_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        btn_wrap.pack_start(add_ctx_btn, False, False, 0)
        box.pack_start(btn_wrap, False, False, 0)

        sc_frame = Gtk.Frame(
            label=_("Recommended keyboard shortcuts ({de})").format(de=self._desktop_info.display_name)
        )
        sc_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sc_box.set_border_width(8)
        sc_frame.add(sc_box)
        for cmd, desc in (
            ("adhdesktop capture", _("1-line quick capture")),
            ("adhdesktop urgent", _("Urgent interrupt now")),
            ("adhdesktop sas", _("Transition Sas")),
            ("adhdesktop step-done", _("Check current step")),
        ):
            r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            r.pack_start(Gtk.Label(label=f"{desc}: {cmd}", xalign=0), True, True, 0)
            bc = Gtk.Button(label=_("📋 Copy"))
            bc.connect("clicked", lambda *_, c=cmd: self._copy_to_clipboard(c))
            r.pack_end(bc, False, False, 0)
            sc_box.pack_start(r, False, False, 0)
        b_kbd = Gtk.Button(
            label=_("⌨️ Open keyboard settings ({de})").format(de=self._desktop_info.display_name)
        )
        b_kbd.connect("clicked", self._open_keyboard_settings)
        sc_box.pack_start(b_kbd, False, False, 2)
        box.pack_start(sc_frame, False, False, 4)

        return box

    def _copy_to_clipboard(self, text: str) -> None:
        from gi.repository import Gdk

        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        cb.set_text(text, -1)
        cb.store()
        self._set_feedback(_("Copied: {text}").format(text=text))

    def _open_keyboard_settings(self, *_) -> None:
        import subprocess

        cmd = keyboard_settings_command(self._desktop_info)
        if cmd:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            self._set_feedback(_("Keyboard settings tool not found for this desktop."), is_error=True)

    def _append_context_row(self, name: str, workspace_index: int | None) -> None:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        entry = Gtk.Entry()
        entry.set_placeholder_text(_("Context name (e.g. Deep Work)"))
        entry.set_text(name)

        combo = Gtk.ComboBoxText()
        combo.append("none", _("Current (do not switch)"))
        for ws in range(1, 9):
            combo.append(str(ws - 1), _("Desktop {n}").format(n=ws))
        if workspace_index is None:
            combo.set_active_id("none")
        else:
            combo.set_active_id(str(workspace_index))
            if combo.get_active_id() is None:
                combo.set_active_id("none")

        del_btn = Gtk.Button(label="✕")
        row.pack_start(entry, True, True, 0)
        row.pack_start(combo, False, False, 0)
        row.pack_start(del_btn, False, False, 0)

        record = (row, entry, combo)
        self._context_rows.append(record)

        def _remove(*_) -> None:
            if record in self._context_rows:
                self._context_rows.remove(record)
            self._contexts_box.remove(row)

        del_btn.connect("clicked", _remove)
        self._contexts_box.pack_start(row, False, False, 0)
        self._contexts_box.show_all()

    # ---------------- Onglet 5 : Découverte progressive ----------------

    def _build_discovery_tab(self) -> Gtk.Widget:
        feat = self._config.features
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(12)

        # Carte de progression + packs rapides
        prog_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        prog_card.get_style_context().add_class("card")
        prog_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._disc_prog_lbl = Gtk.Label(xalign=0)
        self._disc_meta_lbl = Gtk.Label(xalign=1)
        self._disc_meta_lbl.get_style_context().add_class("dim-label")
        prog_top.pack_start(self._disc_prog_lbl, True, True, 0)
        prog_top.pack_end(self._disc_meta_lbl, False, False, 0)
        self._disc_prog_bar = Gtk.ProgressBar()
        self._disc_prog_bar.get_style_context().add_class("budget-ok")
        prog_card.pack_start(prog_top, False, False, 0)
        prog_card.pack_start(self._disc_prog_bar, False, False, 0)

        packs_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._guided_switch = Gtk.Switch()
        self._guided_switch.set_active(feat.guided_discovery)
        self._guided_switch.set_valign(Gtk.Align.CENTER)
        packs_row.pack_start(Gtk.Label(label=_("Guided discovery prompts:"), xalign=0), False, False, 0)
        packs_row.pack_start(self._guided_switch, False, False, 0)

        b_ess = Gtk.Button(label=_("🎯 Essential"))
        b_ess.set_tooltip_text(_("Disable progressive options (core Day Plan)"))
        b_ess.connect("clicked", lambda *_: self._apply_feature_pack("essential"))
        b_foc = Gtk.Button(label=_("🚀 Focus Pack"))
        b_foc.set_tooltip_text(_("5m Ignition + Tunnel subtasks + Quick capture"))
        b_foc.connect("clicked", lambda *_: self._apply_feature_pack("focus"))
        b_all = Gtk.Button(label=_("✨ Enable all"))
        b_all.get_style_context().add_class("suggested-action")
        b_all.connect("clicked", lambda *_: self._apply_feature_pack("all"))
        self._disc_reset_btn = Gtk.Button(label=_("↺ Reset skipped"))
        self._disc_reset_btn.connect("clicked", self._handle_reset_discovery)
        self._disc_restart_btn = Gtk.Button(label=_("↺ Restart Day 1"))
        self._disc_restart_btn.set_tooltip_text(_("Turn off progressive features and replay the Day 1 onboarding"))
        self._disc_restart_btn.connect("clicked", self._handle_restart_onboarding)

        packs_row.pack_end(b_all, False, False, 0)
        packs_row.pack_end(b_foc, False, False, 0)
        packs_row.pack_end(b_ess, False, False, 0)
        packs_row.pack_end(self._disc_restart_btn, False, False, 0)
        packs_row.pack_end(self._disc_reset_btn, False, False, 0)
        prog_card.pack_start(packs_row, False, False, 2)
        box.pack_start(prog_card, False, False, 0)

        self._feat_switches: dict[str, Gtk.Switch] = {}
        self._disc_status_pills = {}
        steps_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for step in DISCOVERY_STEPS:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            card.get_style_context().add_class("card")
            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            num_pill = make_pill_label(str(step.order), "step-num-badge")
            lbl = Gtk.Label(xalign=0)
            lbl.set_markup(f"<b>{GLib.markup_escape_text(step.title)}</b>")
            status_pill = make_pill_label("", "badge-muted")
            self._disc_status_pills[step.feature_key] = status_pill
            sw = Gtk.Switch()
            sw.set_active(bool(getattr(feat, step.feature_key, False)))
            sw.connect("state-set", self._handle_feature_switch_toggled, step)
            self._feat_switches[step.feature_key] = sw
            guide_btn = Gtk.Button(label=_("▶ Guide"))
            guide_btn.set_tooltip_text(_("Open a short guided try for this feature"))
            guide_btn.connect("clicked", lambda *_, k=step.feature_key: self._handle_guide_click(k))
            hdr.pack_start(num_pill, False, False, 0)
            hdr.pack_start(lbl, True, True, 0)
            hdr.pack_start(status_pill, False, False, 0)
            hdr.pack_end(sw, False, False, 0)
            hdr.pack_end(guide_btn, False, False, 0)
            card.pack_start(hdr, False, False, 0)

            why = Gtk.Label(label=step.short_pitch, xalign=0)
            why.set_line_wrap(True)
            why.get_style_context().add_class("dim-label")
            card.pack_start(why, False, False, 0)

            exp = Gtk.Expander(label=_("How it works"))
            det = Gtk.Label(
                label=f"{step.why_adhd}\n\n{step.how_it_works}\n{_('Try today:')} {step.try_today_tip}",
                xalign=0,
            )
            det.set_line_wrap(True)
            exp.add(det)
            card.pack_start(exp, False, False, 0)
            steps_box.pack_start(card, False, False, 0)

        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.add(steps_box)
        box.pack_start(sc, True, True, 0)

        self._notes_dir_entry = Gtk.Entry()
        self._notes_dir_entry.set_text(self._config.reservoir.notes_dir)
        box.pack_start(_row(_("Nextcloud Notes folder:"), self._notes_dir_entry), False, False, 0)

        self._refresh_discovery_progress()
        return box

    def _handle_feature_switch_toggled(self, _sw: Gtk.Switch, state: bool, step) -> bool:
        if self._syncing_features:
            return False
        self._syncing_features = True
        try:
            if state and step.requires:
                auto_enabled: list[str] = []
                for req in step.requires:
                    req_sw = self._feat_switches.get(req)
                    if req_sw is not None and not req_sw.get_active():
                        req_sw.set_active(True)
                        auto_enabled.append(req)
                if auto_enabled:
                    self._set_feedback(
                        _("Dependency enabled automatically: {deps} (required by {key}).").format(
                            deps=", ".join(auto_enabled), key=step.feature_key
                        )
                    )
        finally:
            self._syncing_features = False
        self._refresh_discovery_progress()
        return False

    def _apply_feature_pack(self, pack_name: str) -> None:
        pack = FEATURE_PACKS.get(pack_name)
        if not pack:
            return
        self._syncing_features = True
        try:
            for key, val in pack.items():
                if key == "guided_discovery":
                    self._guided_switch.set_active(val)
                elif key in self._feat_switches:
                    self._feat_switches[key].set_active(val)
        finally:
            self._syncing_features = False
        self._refresh_discovery_progress()
        label_map = {
            "essential": _("Essential"),
            "focus": _("Focus Pack"),
            "all": _("Enable all"),
        }
        self._set_feedback(
            _("Preset '{name}' applied — click 'Save settings' to confirm.").format(
                name=label_map.get(pack_name, pack_name)
            )
        )

    def _handle_guide_click(self, feature_key: str) -> None:
        if self._on_guide_feature is not None:
            self._on_guide_feature(feature_key)

    def _handle_restart_onboarding(self, *_) -> None:
        if self._on_restart_onboarding is None:
            return
        dlg = Gtk.MessageDialog(
            transient_for=self,
            flags=0,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text=_("Restart Day 1 onboarding?"),
        )
        dlg.format_secondary_text(
            _("All 9 progressive options will be turned off and discovery will restart from Day 1. "
              "Your tasks, Nextcloud settings, and calendar stay untouched.")
        )
        resp = dlg.run()
        dlg.destroy()
        if resp == Gtk.ResponseType.YES:
            self._on_restart_onboarding()
            self._syncing_features = True
            try:
                for sw in self._feat_switches.values():
                    sw.set_active(False)
                self._guided_switch.set_active(True)
            finally:
                self._syncing_features = False
            self._refresh_discovery_progress()
            self._set_feedback(_("Discovery reset to Day 1."))

    def _handle_reset_discovery(self, *_) -> None:
        if self._on_reset_discovery is not None:
            self._on_reset_discovery()
        self._refresh_discovery_progress()
        self._set_feedback(_("Dismissed and snoozed steps reset."))

    def _refresh_discovery_progress(self) -> None:
        total = len(DISCOVERY_STEPS)
        enabled = sum(1 for sw in self._feat_switches.values() if sw.get_active())
        prog_txt = _("{on} / {total} features enabled").format(on=enabled, total=total)
        self._disc_prog_lbl.set_markup(f"<b>{GLib.markup_escape_text(prog_txt)}</b>")
        self._disc_prog_bar.set_fraction(enabled / max(1, total))

        summary = self._get_discovery_summary() if self._get_discovery_summary else None
        status_by_key = {row["step"].feature_key: row for row in (summary["steps"] if summary else [])}
        if summary:
            meta = _("{days} active day(s) · {logs}/3 calibration logs").format(
                days=summary["active_days_count"],
                logs=summary["completed_logs"],
            )
            if summary.get("simulated_day_offset"):
                meta += f" · 🧪 +{summary['simulated_day_offset']}d ({summary.get('effective_date', '')})"
            self._disc_meta_lbl.set_text(meta)
            self._disc_reset_btn.set_visible(bool(summary.get("has_skipped")))
        else:
            self._disc_meta_lbl.set_text("")
            self._disc_reset_btn.set_visible(False)

        for step in DISCOVERY_STEPS:
            pill = self._disc_status_pills.get(step.feature_key)
            if pill is None:
                continue
            sc = pill.get_style_context()
            for cls in ("badge-active", "badge-ready", "badge-locked", "badge-muted"):
                sc.remove_class(cls)
            if self._feat_switches[step.feature_key].get_active():
                pill.set_text(_("✓ Active"))
                sc.add_class("badge-active")
                continue
            row = status_by_key.get(step.feature_key)
            if row:
                st = row["status"]
                if st == "ready":
                    pill.set_text(_("✨ Ready"))
                    sc.add_class("badge-ready")
                elif st == "dismissed":
                    pill.set_text(_("✕ Hidden"))
                    sc.add_class("badge-muted")
                elif st == "deferred_today":
                    pill.set_text(_("🕒 Tomorrow"))
                    sc.add_class("badge-muted")
                elif st == "snoozed":
                    pill.set_text(f"⏸ {row.get('snoozed_until') or _('snoozed')}")
                    sc.add_class("badge-muted")
                else:
                    missing = [r for r in step.requires if not self._feat_switches[r].get_active()]
                    if missing:
                        pill.set_text(_("🔒 Requires {dep}").format(dep=missing[0]))
                    else:
                        pill.set_text(_("⏳ In {d} d").format(d=row.get("days_remaining", 0)))
                    sc.add_class("badge-locked")
            else:
                pill.set_text(_("Inactive"))
                sc.add_class("badge-muted")

    # ---------------- Sauvegarde ----------------

    def _collect_config(self) -> Config:
        import shlex

        cmd_raw = self._dp_browser_cmd.get_text().strip()
        cmd_parts = shlex.split(cmd_raw) if cmd_raw else ["firefox", "--new-window"]
        ctxs: list[ContextPreset] = []
        for _, entry, combo in self._context_rows:
            cname = entry.get_text().strip()
            if not cname:
                continue
            ws_id = combo.get_active_id()
            ws_idx = None if (ws_id is None or ws_id == "none") else int(ws_id)
            ctxs.append(ContextPreset(name=cname, workspace_index=ws_idx))

        workdays = [idx for idx, cb in self._dp_day_checks.items() if cb.get_active()]
        dp = DayPlanConfig(
            enabled=self._dp_enabled.get_active(),
            buffer_ratio=float(self._dp_buffer_ratio.get_value()) / 100.0,
            workdays=workdays,
            busy_calendar_url=self._busy_url_entry.get_text().strip(),
            busy_user_email=self._busy_email_entry.get_text().strip(),
            task_t5_minutes=int(self._dp_t5.get_value()),
            buffer_minutes=int(self._dp_buf_min.get_value()),
            afk_pause_minutes=int(self._dp_afk_min.get_value()),
            isolation_enabled_default=self._dp_iso_default.get_active(),
            browser_new_window_cmd=cmd_parts,
            contexts=ctxs,
            ignition_minutes=self._config.day_plan.ignition_minutes,
            ignition_auto_continue_seconds=self._config.day_plan.ignition_auto_continue_seconds,
            calibration_min_samples=self._config.day_plan.calibration_min_samples,
            calibration_window_size=self._config.day_plan.calibration_window_size,
        ).normalized()

        features = FeaturesConfig(
            reservoir=self._feat_switches["reservoir"].get_active(),
            notes_bridge=self._feat_switches["notes_bridge"].get_active(),
            templates_recurrences=self._feat_switches["templates_recurrences"].get_active(),
            routines_bar=self._feat_switches["routines_bar"].get_active(),
            ignition_5min=self._feat_switches["ignition_5min"].get_active(),
            subtasks_tunnel=self._feat_switches["subtasks_tunnel"].get_active(),
            quick_capture=self._feat_switches["quick_capture"].get_active(),
            evening_recap=self._feat_switches["evening_recap"].get_active(),
            time_calibration=self._feat_switches["time_calibration"].get_active(),
            guided_discovery=self._guided_switch.get_active(),
        ).normalized()
        reservoir_cfg = ReservoirConfig(
            notes_dir=self._notes_dir_entry.get_text().strip() or self._config.reservoir.notes_dir,
            inbox_filename=self._config.reservoir.inbox_filename,
            overview_filename=self._config.reservoir.overview_filename,
            inbox_min_age_seconds=self._config.reservoir.inbox_min_age_seconds,
            default_multisession_block_minutes=self._config.reservoir.default_multisession_block_minutes,
            themes=list(self._config.reservoir.themes),
            routines=list(self._config.reservoir.routines),
        ).normalized()

        return Config(
            language=self._lang_combo.get_active_id() or "auto",
            caldav_url=self._caldav_entry.get_text(),
            username=self._user_entry.get_text(),
            app_password=self._pass_entry.get_text(),
            parking_file=self._parking_entry.get_text(),
            editor=self._editor_entry.get_text(),
            pre_landing_minutes=int(self._spin_pre.get_value()),
            landing_minutes=int(self._spin_landing.get_value()),
            relock_delay_minutes=int(self._spin_relock.get_value()),
            sync_interval_minutes=int(self._spin_sync.get_value()),
            countdown_horizon_hours=int(self._spin_horizon.get_value()),
            film_mode_window_minutes=int(self._spin_film.get_value()),
            warm_filter_enabled=self._warm_switch.get_active(),
            warm_filter_gamma=self._gamma_entry.get_text(),
            warm_filter_ramp_minutes=int(self._spin_ramp.get_value()),
            media_detection_enabled=self._media_switch.get_active(),
            day_plan=dp,
            features=features,
            reservoir=reservoir_cfg,
        ).normalized()

    def _handle_save(self, *_) -> None:
        new_cfg = self._collect_config()
        set_autostart_enabled(self._autostart_switch.get_active())
        self._config = new_cfg
        self._on_save_config(new_cfg)
        self._set_feedback(_("Settings saved (config.toml mode 600) and applied."))
