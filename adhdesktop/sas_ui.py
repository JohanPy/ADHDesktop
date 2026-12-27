"""Interfaces GTK3 Phase 1 (V1.2) : Plan du jour, Tâche rapide et Sas de transition."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from adhdesktop.config import ContextPreset, FeaturesConfig, RoutinePreset, ThemeConfig
from adhdesktop.i18n import _
from adhdesktop.day_plan import (
    PROFILE_EMOJI,
    format_subtasks_text,
    get_current_subtask,
    normalize_subtasks,
)
from adhdesktop.ui_style import add_escape_close, install_app_css


def _profile_choices() -> list[tuple[str, str]]:
    return [
        ("urgent", _("🔴 Urgent")),
        ("focus", _("🟡 Focus")),
        ("reportable", _("🟢 Deferrable")),
    ]


_DURATION_CHOICES = [15, 30, 45, 60, 90]


def _fmt_min(minutes: int) -> str:
    mins = max(0, int(minutes))
    hours, rem = divmod(mins, 60)
    if hours > 0:
        return f"{hours}h{rem:02d}"
    return f"{rem} min"


def _fmt_sec(seconds: float) -> str:
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    return f"{mins}:{secs:02d}"


def _install_css() -> None:
    install_app_css()


def _disable_default_action(btn: Gtk.Button) -> Gtk.Button:
    """Empêche qu'un appui accidentel sur Entrée/Espace ne déclenche le bouton."""
    btn.set_can_default(False)
    btn.set_receives_default(False)
    return btn


class DayPlanWindow(Gtk.Window):
    """Fenêtre « Plan du jour » (Vitesse 3 — utilisable matin ou en cours de journée)."""

    def __init__(
        self,
        get_status: Callable[[], dict],
        get_contexts: Callable[[], list[ContextPreset]],
        on_add_task: Callable[[str, str, int, str | None, str | None, bool], None],
        on_start_task: Callable[[str], None],
        on_delete_task: Callable[[str], None],
        on_reorder_task: Callable[[str, int], None],
        on_update_profile: Callable[[str, str], None],
        on_import_carry: Callable[[str], None],
        on_dismiss_carry: Callable[[str], None],
        on_set_manual_busy: Callable[[int], None],
        on_set_all_day_blocked: Callable[[bool], None],
        on_set_isolation: Callable[[bool], None],
        on_set_free_day: Callable[[bool], None],
        on_open_sas: Callable[[], None],
        get_features: Callable[[], FeaturesConfig] | None = None,
        get_themes: Callable[[], list[ThemeConfig]] | None = None,
        get_routines: Callable[[], list[RoutinePreset]] | None = None,
        get_discovery_offer: Callable[[], object | None] | None = None,
        on_discovery_action: Callable[[str, str], None] | None = None,  # (action: enable|snooze|dismiss, feature_key)
        get_suggestions: Callable[[str, str | None, str | None], dict] | None = None,
        on_pick_suggestion: Callable[[str], None] | None = None,
        on_open_reservoir: Callable[[], None] | None = None,
        on_start_routine: Callable[[RoutinePreset], None] | None = None,
        on_unstall_task: Callable[[str, str], None] | None = None,
        on_park_stalled: Callable[[str], None] | None = None,
        on_archive_stalled: Callable[[str], None] | None = None,
        get_calibration_hint: Callable[[str | None, int], object | None] | None = None,
        on_add_task_full: Callable[[str, str, int, str | None, str | None, bool, str, bool], None] | None = None,
        on_open_recap: Callable[[], None] | None = None,
        on_pause_resume: Callable[[str, bool], None] | None = None,
        on_step_done: Callable[[str], None] | None = None,
        on_task_done: Callable[[str], None] | None = None,
        on_set_subtasks: Callable[[str, str], None] | None = None,
        on_open_discovery: Callable[[], None] | None = None,
        get_discovery_summary: Callable[[], dict] | None = None,
        should_show_welcome: Callable[[], bool] | None = None,
        on_welcome_action: Callable[[str], None] | None = None,
        on_guide_feature: Callable[[str], None] | None = None,
        is_test_bar_visible: Callable[[], bool] | None = None,
        on_sim_action: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(title=_("Day Plan — ADHDesktop"))
        self.set_default_size(720, 680)
        self.set_border_width(12)
        self.set_icon_name("view-list-symbolic")
        install_app_css()
        add_escape_close(self)

        self._get_status = get_status
        self._get_contexts = get_contexts
        self._on_add_task = on_add_task
        self._on_start_task = on_start_task
        self._on_delete_task = on_delete_task
        self._on_reorder_task = on_reorder_task
        self._on_update_profile = on_update_profile
        self._on_import_carry = on_import_carry
        self._on_dismiss_carry = on_dismiss_carry
        self._on_set_manual_busy = on_set_manual_busy
        self._on_set_all_day_blocked = on_set_all_day_blocked
        self._on_set_isolation = on_set_isolation
        self._on_set_free_day = on_set_free_day
        self._on_open_sas = on_open_sas
        self._get_features = get_features
        self._get_themes = get_themes
        self._get_routines = get_routines
        self._get_discovery_offer = get_discovery_offer
        self._on_discovery_action = on_discovery_action
        self._get_suggestions = get_suggestions
        self._on_pick_suggestion = on_pick_suggestion
        self._on_open_reservoir = on_open_reservoir
        self._on_start_routine = on_start_routine
        self._on_unstall_task = on_unstall_task
        self._on_park_stalled = on_park_stalled
        self._on_archive_stalled = on_archive_stalled
        self._get_calibration_hint = get_calibration_hint
        self._on_add_task_full = on_add_task_full
        self._on_open_recap = on_open_recap
        self._on_pause_resume = on_pause_resume
        self._on_step_done = on_step_done
        self._on_task_done = on_task_done
        self._on_set_subtasks = on_set_subtasks
        self._on_open_discovery = on_open_discovery
        self._get_discovery_summary = get_discovery_summary
        self._should_show_welcome = should_show_welcome
        self._on_welcome_action = on_welcome_action
        self._on_guide_feature = on_guide_feature
        self._is_test_bar_visible = is_test_bar_visible
        self._on_sim_action = on_sim_action
        self._last_cal_minutes: int | None = None
        self._highlighted_widgets: list[Gtk.Widget] = []

        # Fingerprints anti-scintillement pour les ticks 10 s du daemon
        self._tasks_fp: tuple | None = None
        self._sugg_fp: tuple | None = None
        self._carry_fp: tuple | None = None
        self._routines_fp: tuple | None = None
        self._disc_toast_text: str | None = None
        self._disc_toast_feature: str | None = None
        self._disc_toast_action_label: str | None = None
        self._disc_toast_action_cb: Callable[[], None] | None = None
        self._active_hero_task_id: str | None = None
        self._active_hero_is_paused: bool = False

        self._sugg_nature = "all"
        self._sugg_theme: str | None = None
        self._sugg_energy: str | None = None

        self._selected_profile = "focus"
        self._selected_duration = 30
        self._syncing_controls = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(root)

        # Barre de test des délais (visible uniquement en mode test)
        self._test_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._test_bar.get_style_context().add_class("test-bar")
        self._test_bar_lbl = Gtk.Label(xalign=0)
        self._test_bar.pack_start(self._test_bar_lbl, True, True, 0)
        for lbl_t, act in (
            (_("⏩ +1 d"), "advance_1"),
            (_("⏩ +2 d"), "advance_2"),
            (_("📊 +3 logs"), "seed_logs"),
            (_("↺ Day 1"), "reset_day1"),
        ):
            tb_sim = Gtk.Button(label=lbl_t)
            tb_sim.connect("clicked", lambda *_, a=act: self._handle_sim_action(a))
            self._test_bar.pack_start(tb_sim, False, False, 0)
        tb_close = Gtk.Button(label="✕")
        tb_close.set_tooltip_text(_("Hide test bar"))
        tb_close.connect("clicked", lambda *_: self._handle_sim_action("close_bar"))
        self._test_bar.pack_end(tb_close, False, False, 0)
        root.pack_start(self._test_bar, False, False, 0)

        # Bandeau d'accueil Jour 1 (zéro doc)
        self._welcome_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._welcome_box.get_style_context().add_class("welcome-banner")
        w_title = Gtk.Label(xalign=0)
        w_title.set_markup(f"<b>{GLib.markup_escape_text(_('👋 Welcome to ADHDesktop — the essentials in 20 s'))}</b>")
        w_body = Gtk.Label(xalign=0)
        w_body.set_line_wrap(True)
        w_body.set_markup(
            f"<small>"
            f"• {GLib.markup_escape_text(_('Breaks: protected automatically — no task ever pushes them back.'))}\n"
            f"• {GLib.markup_escape_text(_('Day Plan: pick 1 to 5 tasks against your real free time (or start a quick timer).'))}\n"
            f"• {GLib.markup_escape_text(_('Transition Sas: park where you left off and switch calmly.'))}"
            f"</small>"
        )
        w_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        w_try = Gtk.Button(label=_("▶ Quick try (1 task)"))
        w_try.get_style_context().add_class("suggested-action")
        w_try.connect("clicked", lambda *_: self._handle_welcome("quick_try"))
        w_later = Gtk.Button(label=_("🕒 Later"))
        w_later.connect("clicked", lambda *_: self._handle_welcome("defer_today"))
        w_ok = Gtk.Button(label=_("✓ Got it"))
        w_ok.connect("clicked", lambda *_: self._handle_welcome("complete"))
        w_nc = Gtk.Button(label=_("⚙️ Connect Nextcloud (optional)"))
        w_nc.connect("clicked", lambda *_: self._handle_welcome("open_nextcloud"))
        w_btns.pack_start(w_try, False, False, 0)
        w_btns.pack_start(w_later, False, False, 0)
        w_btns.pack_start(w_ok, False, False, 0)
        w_btns.pack_end(w_nc, False, False, 0)
        self._welcome_box.pack_start(w_title, False, False, 0)
        self._welcome_box.pack_start(w_body, False, False, 0)
        self._welcome_box.pack_start(w_btns, False, False, 0)
        root.pack_start(self._welcome_box, False, False, 0)

        # Bandeau discret repliable : Découverte guidée (Phase 2/3 — 2 niveaux concis)
        self._disc_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._disc_box.get_style_context().add_class("discovery-banner")
        self._disc_lbl = Gtk.Label(xalign=0)
        self._disc_lbl.set_line_wrap(True)
        self._disc_more = Gtk.Expander(label=_("How does it work? (15 s)"))
        self._disc_more_lbl = Gtk.Label(xalign=0)
        self._disc_more_lbl.set_line_wrap(True)
        self._disc_more.add(self._disc_more_lbl)
        disc_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._disc_enable_btn = Gtk.Button(label=_("✨ Enable & try"))
        self._disc_enable_btn.get_style_context().add_class("suggested-action")
        self._disc_now_btn = Gtk.Button(label=_("🕒 Not now"))
        self._disc_snooze2_btn = Gtk.Button(label=_("📅 +2 d"))
        self._disc_snooze7_btn = Gtk.Button(label=_("📅 +7 d"))
        self._disc_dismiss_btn = Gtk.Button(label=_("✕ Not for me"))
        self._disc_key: str | None = None
        self._disc_last_tip: str | None = None
        self._disc_enable_btn.connect("clicked", lambda *_: self._handle_disc("enable"))
        self._disc_now_btn.connect("clicked", lambda *_: self._handle_disc("defer_today"))
        self._disc_snooze2_btn.connect("clicked", lambda *_: self._handle_disc("snooze_2"))
        self._disc_snooze7_btn.connect("clicked", lambda *_: self._handle_disc("snooze_7"))
        self._disc_dismiss_btn.connect("clicked", lambda *_: self._handle_disc("dismiss"))
        disc_btns.pack_start(self._disc_enable_btn, False, False, 0)
        disc_btns.pack_start(self._disc_now_btn, False, False, 0)
        disc_btns.pack_start(self._disc_snooze2_btn, False, False, 0)
        disc_btns.pack_start(self._disc_snooze7_btn, False, False, 0)
        disc_btns.pack_end(self._disc_dismiss_btn, False, False, 0)
        self._disc_box.pack_start(self._disc_lbl, False, False, 0)
        self._disc_box.pack_start(self._disc_more, False, False, 0)
        self._disc_box.pack_start(disc_btns, False, False, 0)
        root.pack_start(self._disc_box, False, False, 0)

        # Toast vert de confirmation après activation guidée (avec action + annulation 1 clic)
        self._disc_toast_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._disc_toast_box.get_style_context().add_class("discovery-toast")
        self._disc_toast_lbl = Gtk.Label(xalign=0)
        self._disc_toast_lbl.set_line_wrap(True)
        self._disc_toast_action_btn = Gtk.Button(label=_("▶ Try now"))
        self._disc_toast_action_btn.connect("clicked", self._handle_disc_toast_action)
        self._disc_toast_undo_btn = Gtk.Button(label=_("↩️ Turn off"))
        self._disc_toast_undo_btn.connect("clicked", self._handle_disc_toast_undo)
        toast_close = Gtk.Button(label=_("OK"))
        toast_close.connect("clicked", self._dismiss_disc_toast)
        self._disc_toast_box.pack_start(self._disc_toast_lbl, True, True, 0)
        self._disc_toast_box.pack_end(toast_close, False, False, 0)
        self._disc_toast_box.pack_end(self._disc_toast_undo_btn, False, False, 0)
        self._disc_toast_box.pack_end(self._disc_toast_action_btn, False, False, 0)
        root.pack_start(self._disc_toast_box, False, False, 0)

        # Carte héro de la tâche active / en pause
        self._hero_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._hero_box.get_style_context().add_class("card-active")
        hero_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._hero_title_lbl = Gtk.Label(xalign=0)
        self._hero_title_lbl.set_line_wrap(True)
        self._hero_time_lbl = Gtk.Label(xalign=1)
        hero_top.pack_start(self._hero_title_lbl, True, True, 0)
        hero_top.pack_end(self._hero_time_lbl, False, False, 0)
        self._hero_step_lbl = Gtk.Label(xalign=0)
        self._hero_step_lbl.set_line_wrap(True)
        hero_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._hero_step_btn = Gtk.Button(label=_("✅ Step done"))
        self._hero_step_btn.connect("clicked", self._handle_hero_step_done)
        self._hero_pause_btn = Gtk.Button(label=_("⏸ Pause"))
        self._hero_pause_btn.connect("clicked", self._handle_hero_pause_resume)
        self._hero_sas_btn = Gtk.Button(label=_("🔀 Sas"))
        self._hero_sas_btn.connect("clicked", lambda *_: self._on_open_sas())
        self._hero_done_btn = Gtk.Button(label=_("✅ Complete"))
        self._hero_done_btn.get_style_context().add_class("suggested-action")
        self._hero_done_btn.connect("clicked", self._handle_hero_task_done)
        for hb in (self._hero_step_btn, self._hero_pause_btn, self._hero_sas_btn, self._hero_done_btn):
            hero_btns.pack_start(hb, False, False, 0)
        self._hero_box.pack_start(hero_top, False, False, 0)
        self._hero_box.pack_start(self._hero_step_lbl, False, False, 0)
        self._hero_box.pack_start(hero_btns, False, False, 0)
        root.pack_start(self._hero_box, False, False, 0)

        # Bandeau événements journée entière
        self._allday_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._allday_box.get_style_context().add_class("banner-allday")
        self._allday_lbl = Gtk.Label(xalign=0)
        self._allday_lbl.set_line_wrap(True)
        self._allday_check = Gtk.CheckButton(label=_("Day blocked"))
        self._allday_check.connect("toggled", self._handle_allday_toggled)
        self._allday_box.pack_start(self._allday_lbl, True, True, 0)
        self._allday_box.pack_end(self._allday_check, False, False, 0)
        root.pack_start(self._allday_box, False, False, 0)

        # En-tête budget temps réel
        budget_frame = Gtk.Frame(label=_("Available time budget"))
        b_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        b_box.set_border_width(8)
        budget_frame.add(b_box)

        self._budget_lbl = Gtk.Label(xalign=0)
        self._budget_lbl.set_line_wrap(True)
        b_box.pack_start(self._budget_lbl, False, False, 0)

        self._budget_bar = Gtk.ProgressBar()
        self._budget_bar.set_show_text(True)
        b_box.pack_start(self._budget_bar, False, False, 0)

        ctrl_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ctrl_row.pack_start(Gtk.Label(label=_("Unplanned meetings/events:")), False, False, 0)
        self._manual_btns: dict[int, Gtk.ToggleButton] = {}
        for mins, txt in ((0, "0"), (60, "1h"), (120, "2h")):
            tb = Gtk.ToggleButton(label=txt)
            tb.connect("toggled", self._handle_manual_busy, mins)
            self._manual_btns[mins] = tb
            ctrl_row.pack_start(tb, False, False, 0)

        iso_lbl = Gtk.Label(label=_("🖥️ Workspace isolation"))
        self._iso_switch = Gtk.Switch()
        self._iso_switch.connect("state-set", self._handle_isolation_switch)
        ctrl_row.pack_end(self._iso_switch, False, False, 0)
        ctrl_row.pack_end(iso_lbl, False, False, 4)
        b_box.pack_start(ctrl_row, False, False, 0)

        root.pack_start(budget_frame, False, False, 0)

        # Erreur éventuelle de synchro calendrier secondaire
        self._busy_err_lbl = Gtk.Label(xalign=0)
        self._busy_err_lbl.set_line_wrap(True)
        root.pack_start(self._busy_err_lbl, False, False, 0)

        # Section carry_over de la veille
        self._carry_frame = Gtk.Frame(label=_("Unfinished yesterday (1-click import)"))
        self._carry_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._carry_list.set_border_width(6)
        self._carry_frame.add(self._carry_list)
        root.pack_start(self._carry_frame, False, False, 0)

        # Barre de routines 1-clic (conditionnelle : features.routines_bar)
        self._routines_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        root.pack_start(self._routines_box, False, False, 0)

        # Panneau Suggestions du réservoir (conditionnel : features.reservoir)
        self._sugg_frame = Gtk.Frame(label=_("Backlog suggestions"))
        sugg_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        sugg_vbox.set_border_width(6)
        self._sugg_frame.add(sugg_vbox)

        sugg_filters = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._sugg_nat_cb = Gtk.ComboBoxText()
        for k, lbl in (("all", _("All")), ("pro", _("Work")), ("domestic", _("Home"))):
            self._sugg_nat_cb.append(k, lbl)
        self._sugg_nat_cb.set_active_id("all")
        self._sugg_nat_cb.connect("changed", self._handle_sugg_filter)

        self._sugg_theme_cb = Gtk.ComboBoxText()
        self._sugg_theme_cb.append("", _("All themes"))
        if self._get_themes:
            for th in self._get_themes():
                self._sugg_theme_cb.append(th.name, th.name)
        self._sugg_theme_cb.set_active(0)
        self._sugg_theme_cb.connect("changed", self._handle_sugg_filter)

        self._sugg_en_cb = Gtk.ComboBoxText()
        self._sugg_en_cb.append("", "🧠/⚙️")
        self._sugg_en_cb.append("high", _("🧠 Fresh"))
        self._sugg_en_cb.append("low", _("⚙️ Auto"))
        self._sugg_en_cb.set_active(0)
        self._sugg_en_cb.connect("changed", self._handle_sugg_filter)

        btn_open_res = Gtk.Button(label=_("🗂️ Open full backlog…"))
        btn_open_res.connect("clicked", lambda *_: self._on_open_reservoir() if self._on_open_reservoir else None)
        sugg_filters.pack_start(self._sugg_nat_cb, False, False, 0)
        sugg_filters.pack_start(self._sugg_theme_cb, False, False, 0)
        sugg_filters.pack_start(self._sugg_en_cb, False, False, 0)
        sugg_filters.pack_end(btn_open_res, False, False, 0)
        sugg_vbox.pack_start(sugg_filters, False, False, 0)

        self._sugg_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sugg_vbox.pack_start(self._sugg_list, False, False, 0)

        self._stalled_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sugg_vbox.pack_start(self._stalled_list, False, False, 0)

        root.pack_start(self._sugg_frame, False, False, 0)

        # Liste des tâches du jour
        today_tasks_hdr = GLib.markup_escape_text(_("Today's tasks"))
        list_lbl = Gtk.Label(label=f"<b>{today_tasks_hdr}</b>", xalign=0)
        list_lbl.set_use_markup(True)
        root.pack_start(list_lbl, False, False, 0)

        self._tasks_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.add(self._tasks_box)
        root.pack_start(scrolled, True, True, 0)

        # Ajout ultra-rapide
        add_frame = Gtk.Frame(label=_("Quick add"))
        add_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        add_box.set_border_width(8)
        add_frame.add(add_box)

        row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._title_entry = Gtk.Entry()
        self._title_entry.set_placeholder_text(_("E.g. Review project specs…"))
        self._title_entry.connect("activate", lambda *_: self._handle_add(start_now=False))
        row1.pack_start(self._title_entry, True, True, 0)

        self._prof_btns: dict[str, Gtk.ToggleButton] = {}
        for key, txt in _profile_choices():
            tb = Gtk.ToggleButton(label=txt)
            tb.set_active(key == self._selected_profile)
            tb.connect("toggled", self._handle_profile_pick, key)
            self._prof_btns[key] = tb
            row1.pack_start(tb, False, False, 0)
        add_box.pack_start(row1, False, False, 0)

        row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._dur_btns: dict[int, Gtk.ToggleButton] = {}
        for mins in _DURATION_CHOICES:
            tb = Gtk.ToggleButton(label=f"{mins}m")
            tb.set_active(mins == self._selected_duration)
            tb.connect("toggled", self._handle_dur_pick, mins)
            self._dur_btns[mins] = tb
            row2.pack_start(tb, False, False, 0)

        self._dur_spin = Gtk.SpinButton.new_with_range(5, 240, 5)
        self._dur_spin.set_value(self._selected_duration)
        self._dur_spin.set_width_chars(3)
        self._dur_spin.set_tooltip_text(_("Custom duration (minutes)"))
        self._dur_spin.connect("value-changed", self._handle_dur_spin_changed)
        row2.pack_start(self._dur_spin, False, False, 0)

        self._ctx_combo = Gtk.ComboBoxText()
        self._populate_contexts()
        self._ctx_combo.connect("changed", lambda *_: self._refresh_calibration_hint())
        row2.pack_start(self._ctx_combo, False, False, 4)

        self._res_entry = Gtk.Entry()
        self._res_entry.set_placeholder_text(_("URL / file (opt.)"))
        row2.pack_start(self._res_entry, True, True, 0)
        add_box.pack_start(row2, False, False, 0)

        # Repère neutre de calibration (time_calibration)
        self._cal_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._cal_lbl = Gtk.Label(xalign=0)
        self._cal_lbl.get_style_context().add_class("dim-label")
        self._cal_apply_btn = Gtk.Button(label=_("Apply"))
        self._cal_apply_btn.connect("clicked", self._handle_apply_calibration)
        self._cal_box.pack_start(self._cal_lbl, True, True, 0)
        self._cal_box.pack_end(self._cal_apply_btn, False, False, 0)
        add_box.pack_start(self._cal_box, False, False, 0)

        # Champ multi-lignes repliable pour sous-tâches en tunnel (subtasks_tunnel)
        self._steps_expander = Gtk.Expander(label=_("✂️ Split into steps (1 per line, opt.)"))
        self._steps_view = Gtk.TextView()
        self._steps_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        st_sc = Gtk.ScrolledWindow()
        st_sc.set_min_content_height(60)
        st_sc.set_shadow_type(Gtk.ShadowType.IN)
        st_sc.add(self._steps_view)
        self._steps_expander.add(st_sc)
        add_box.pack_start(self._steps_expander, False, False, 0)

        row3 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_add = Gtk.Button(label=_("➕ Add to plan"))
        btn_add.connect("clicked", lambda *_: self._handle_add(start_now=False, ignition=False))
        self._btn_add_ignition = Gtk.Button(label=_("🚀 Just 5 min"))
        self._btn_add_ignition.connect("clicked", lambda *_: self._handle_add(start_now=True, ignition=True))
        btn_add_start = Gtk.Button(label=_("▶ Add and start"))
        btn_add_start.get_style_context().add_class("suggested-action")
        btn_add_start.connect("clicked", lambda *_: self._handle_add(start_now=True, ignition=False))
        row3.pack_end(btn_add_start, False, False, 0)
        row3.pack_end(self._btn_add_ignition, False, False, 0)
        row3.pack_end(btn_add, False, False, 0)
        add_box.pack_start(row3, False, False, 0)

        root.pack_start(add_frame, False, False, 0)

        # Barre d'actions finale
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._free_btn = Gtk.ToggleButton(label=_("🔋 Free day"))
        self._free_btn.connect("toggled", self._handle_free_day_toggled)
        btn_sas = Gtk.Button(label=_("🔀 Open Sas"))
        btn_sas.connect("clicked", lambda *_: self._on_open_sas())
        self._recap_btn = Gtk.Button(label=_("🌅 Evening recap"))
        self._recap_btn.connect("clicked", lambda *_: self._on_open_recap() if self._on_open_recap else None)
        self._disc_footer_btn = Gtk.Button(label=_("✨ Discovery"))
        self._disc_footer_btn.connect("clicked", lambda *_: self._on_open_discovery() if self._on_open_discovery else None)
        self._start_next_btn = Gtk.Button(label=_("▶ Start 1st task"))
        self._start_next_btn.get_style_context().add_class("suggested-action")
        self._start_next_btn.connect("clicked", self._handle_start_first)
        btn_close = Gtk.Button(label=_("Close"))
        btn_close.connect("clicked", lambda *_: self.destroy())

        footer.pack_start(self._free_btn, False, False, 0)
        footer.pack_start(btn_sas, False, False, 0)
        footer.pack_start(self._recap_btn, False, False, 0)
        footer.pack_start(self._disc_footer_btn, False, False, 0)
        footer.pack_end(btn_close, False, False, 0)
        footer.pack_end(self._start_next_btn, False, False, 0)
        root.pack_start(footer, False, False, 0)

        self.show_all()
        self.refresh()
        self._title_entry.grab_focus()

    def _populate_contexts(self) -> None:
        self._ctx_combo.remove_all()
        self._ctx_combo.append("", _("Context: none"))
        for ctx in self._get_contexts():
            ws_txt = (
                f" ({_('desktop {n}').format(n=ctx.workspace_index + 1)})"
                if ctx.workspace_index is not None
                else ""
            )
            self._ctx_combo.append(ctx.name, f"{ctx.name}{ws_txt}")
        self._ctx_combo.set_active(0)

    def _handle_profile_pick(self, btn: Gtk.ToggleButton, key: str) -> None:
        if not btn.get_active():
            if self._selected_profile == key:
                btn.set_active(True)
            return
        self._selected_profile = key
        for k, other in self._prof_btns.items():
            if k != key and other.get_active():
                other.set_active(False)

    def _set_duration_value(self, mins: int) -> None:
        val = max(5, min(240, int(mins)))
        self._selected_duration = val
        prev = self._syncing_controls
        self._syncing_controls = True
        try:
            self._dur_spin.set_value(val)
            for m, other in self._dur_btns.items():
                other.set_active(m == val)
        finally:
            self._syncing_controls = prev
        self._refresh_calibration_hint()

    def _handle_dur_pick(self, btn: Gtk.ToggleButton, mins: int) -> None:
        if self._syncing_controls:
            return
        if not btn.get_active():
            if self._selected_duration == mins:
                self._syncing_controls = True
                btn.set_active(True)
                self._syncing_controls = False
            return
        self._set_duration_value(mins)

    def _handle_dur_spin_changed(self, spin: Gtk.SpinButton) -> None:
        if self._syncing_controls:
            return
        self._set_duration_value(int(spin.get_value()))

    def _handle_manual_busy(self, btn: Gtk.ToggleButton, mins: int) -> None:
        if self._syncing_controls:
            return
        if btn.get_active():
            self._syncing_controls = True
            for m, other in self._manual_btns.items():
                if m != mins:
                    other.set_active(False)
            self._syncing_controls = False
            self._on_set_manual_busy(mins)
        elif all(not b.get_active() for b in self._manual_btns.values()):
            self._syncing_controls = True
            self._manual_btns[0].set_active(True)
            self._syncing_controls = False
            self._on_set_manual_busy(0)

    def _handle_allday_toggled(self, btn: Gtk.CheckButton) -> None:
        if self._syncing_controls:
            return
        self._on_set_all_day_blocked(btn.get_active())

    def _handle_isolation_switch(self, _sw: Gtk.Switch, state: bool) -> bool:
        if self._syncing_controls:
            return False
        self._on_set_isolation(bool(state))
        return False

    def _handle_free_day_toggled(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing_controls:
            return
        self._on_set_free_day(btn.get_active())

    def _handle_apply_calibration(self, *_) -> None:
        if self._last_cal_minutes is None:
            return
        self._set_duration_value(self._last_cal_minutes)

    def _refresh_calibration_hint(self) -> None:
        feats = self._get_features() if self._get_features else None
        if not feats or not feats.time_calibration or not self._get_calibration_hint:
            self._cal_box.set_visible(False)
            self._last_cal_minutes = None
            return
        cat = self._ctx_combo.get_active_id() or None
        hint = self._get_calibration_hint(cat, self._selected_duration)
        if hint is None:
            self._cal_box.set_visible(False)
            self._last_cal_minutes = None
            return
        self._last_cal_minutes = hint.suggested_minutes
        self._cal_lbl.set_text(hint.format_neutral(cat or _("General")))
        self._cal_apply_btn.set_label(_("Apply {m}m").format(m=hint.suggested_minutes))
        self._cal_box.set_visible(True)

    def _handle_add(self, start_now: bool, ignition: bool = False) -> None:
        title = self._title_entry.get_text().strip()
        if not title:
            return
        ctx_id = self._ctx_combo.get_active_id() or None
        res = self._res_entry.get_text().strip() or None
        buf = self._steps_view.get_buffer()
        steps_txt = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False).strip()
        if self._on_add_task_full is not None:
            self._on_add_task_full(
                title, self._selected_profile, self._selected_duration, ctx_id, res, start_now, steps_txt, ignition
            )
        else:
            self._on_add_task(title, self._selected_profile, self._selected_duration, ctx_id, res, start_now)
        self._title_entry.set_text("")
        self._res_entry.set_text("")
        buf.set_text("")
        self._title_entry.grab_focus()

    def _handle_start_first(self, *_) -> None:
        st = self._get_status()
        pending = [t for t in st.get("tasks", []) if t.get("status") == "pending"]
        if pending:
            self._on_start_task(pending[0]["id"])
        elif self._title_entry.get_text().strip():
            self._handle_add(start_now=True)

    def _clear_highlights(self) -> None:
        for w in self._highlighted_widgets:
            w.get_style_context().remove_class("guided-highlight")
        self._highlighted_widgets.clear()

    def _highlight(self, widget: Gtk.Widget) -> None:
        widget.get_style_context().add_class("guided-highlight")
        if widget not in self._highlighted_widgets:
            self._highlighted_widgets.append(widget)

    def _handle_sim_action(self, action: str) -> None:
        if self._on_sim_action:
            self._on_sim_action(action)
        self.refresh()

    def _handle_welcome(self, action: str) -> None:
        if action == "quick_try":
            if self._on_welcome_action:
                self._on_welcome_action("complete")
            self._set_duration_value(15)
            self._title_entry.set_placeholder_text(_("E.g. Try a 15-minute focus block"))
            self._highlight(self._title_entry)
            self._title_entry.grab_focus()
        elif self._on_welcome_action:
            self._on_welcome_action(action)
        self.refresh()

    def guide_feature(
        self,
        feature_key: str,
        message: str,
        action_label: str | None = None,
        action_cb: Callable[[], None] | None = None,
    ) -> None:
        """Apply contextual spotlight + toast with 1-click undo after feature activation."""
        self._clear_highlights()
        self._disc_toast_text = message
        self._disc_toast_feature = feature_key
        self._disc_toast_action_label = action_label
        self._disc_toast_action_cb = action_cb

        if feature_key == "ignition_5min":
            self._btn_add_ignition.set_visible(True)
            self._highlight(self._btn_add_ignition)
            self._title_entry.set_placeholder_text(_("Write a dreaded task, then click '🚀 Just 5 min'"))
            self._title_entry.grab_focus()
        elif feature_key == "subtasks_tunnel":
            self._steps_expander.set_visible(True)
            self._steps_expander.set_expanded(True)
            self._highlight(self._steps_expander)
            buf = self._steps_view.get_buffer()
            if not buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False).strip():
                buf.set_text(_("Open the file\nWrite the outline\nSend a quick check"))
            self._steps_view.grab_focus()
        elif feature_key == "routines_bar":
            self._highlight(self._routines_box)
        elif feature_key == "time_calibration":
            self._highlight(self._dur_spin)

        self.refresh()

    def _handle_disc(self, action: str) -> None:
        if self._disc_key and self._on_discovery_action:
            key = self._disc_key
            tip = self._disc_last_tip
            self._on_discovery_action(action, key)
            if action == "enable" and not self._disc_toast_text and tip:
                self._disc_toast_text = _("✨ Enabled! Try today: {tip}").format(tip=tip)
                self._disc_toast_feature = key
                self._disc_toast_action_label = None
                self._disc_toast_action_cb = None
        self.refresh()

    def _handle_disc_toast_action(self, *_) -> None:
        if self._disc_toast_action_cb is not None:
            self._disc_toast_action_cb()
        elif self._disc_toast_feature and self._on_guide_feature:
            self._on_guide_feature(self._disc_toast_feature)

    def _handle_disc_toast_undo(self, *_) -> None:
        key = self._disc_toast_feature
        self._clear_highlights()
        self._disc_toast_text = None
        self._disc_toast_feature = None
        self._disc_toast_action_label = None
        self._disc_toast_action_cb = None
        if key and self._on_discovery_action:
            self._on_discovery_action("undo", key)
        self.refresh()

    def _dismiss_disc_toast(self, *_) -> None:
        self._clear_highlights()
        self._disc_toast_text = None
        self._disc_toast_feature = None
        self._disc_toast_action_label = None
        self._disc_toast_action_cb = None
        self._disc_toast_box.set_visible(False)

    def _handle_hero_step_done(self, *_) -> None:
        if self._active_hero_task_id and self._on_step_done:
            self._on_step_done(self._active_hero_task_id)

    def _handle_hero_pause_resume(self, *_) -> None:
        if self._active_hero_task_id and self._on_pause_resume:
            self._on_pause_resume(self._active_hero_task_id, self._active_hero_is_paused)

    def _handle_hero_task_done(self, *_) -> None:
        if self._active_hero_task_id and self._on_task_done:
            self._on_task_done(self._active_hero_task_id)

    def _prompt_edit_subtasks(self, task_id: str, existing_subtasks: list) -> None:
        if self._on_set_subtasks is None:
            return
        dlg = Gtk.Dialog(title=_("Task steps (1 per line)"), transient_for=self, flags=0)
        dlg.add_buttons(_("Cancel"), Gtk.ResponseType.CANCEL, _("Save"), Gtk.ResponseType.OK)
        tv = Gtk.TextView()
        tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        tv.get_buffer().set_text(format_subtasks_text(existing_subtasks))
        sc = Gtk.ScrolledWindow()
        sc.set_min_content_width(380)
        sc.set_min_content_height(130)
        sc.add(tv)
        dlg.get_content_area().pack_start(sc, True, True, 8)
        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            buf = tv.get_buffer()
            txt = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
            self._on_set_subtasks(task_id, txt)
        dlg.destroy()

    def _handle_sugg_filter(self, *_) -> None:
        self._sugg_nature = self._sugg_nat_cb.get_active_id() or "all"
        self._sugg_theme = self._sugg_theme_cb.get_active_id() or None
        self._sugg_energy = self._sugg_en_cb.get_active_id() or None
        self._sugg_fp = None
        self._render_suggestions()

    def _prompt_microstep(self, task_id: str) -> None:
        dlg = Gtk.Dialog(title=_("Define 1st micro-step"), transient_for=self, flags=0)
        dlg.add_buttons(_("Cancel"), Gtk.ResponseType.CANCEL, _("Confirm"), Gtk.ResponseType.OK)
        entry = Gtk.Entry()
        entry.set_placeholder_text(_("E.g. Open the file and write 3 lines"))
        ca = dlg.get_content_area()
        ca.set_border_width(10)
        ca.pack_start(entry, False, False, 0)
        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK and self._on_unstall_task:
            self._on_unstall_task(task_id, entry.get_text().strip())
        dlg.destroy()

    def _render_suggestions(self) -> None:
        feats = self._get_features() if self._get_features else None
        if not feats or not feats.reservoir or not self._get_suggestions:
            self._sugg_frame.set_visible(False)
            return
        self._sugg_frame.set_visible(True)
        data = self._get_suggestions(self._sugg_nature, self._sugg_theme, self._sugg_energy)
        suggestions = data.get("suggestions", [])
        stalled = data.get("stalled_tasks", [])

        fp = (
            self._sugg_nature,
            self._sugg_theme,
            self._sugg_energy,
            tuple((it["task"].id, it["task"].title, it["block_minutes"], tuple(it.get("badges", []))) for it in suggestions[:6]),
            tuple((t.id, t.title, t.deferred_days) for t in stalled[:3]),
        )
        if fp == self._sugg_fp:
            return
        self._sugg_fp = fp

        for ch in self._sugg_list.get_children():
            self._sugg_list.remove(ch)
        for ch in self._stalled_list.get_children():
            self._stalled_list.remove(ch)

        if not suggestions:
            lbl = Gtk.Label(label=_("No suggestions for this filter."), xalign=0)
            lbl.get_style_context().add_class("dim-label")
            self._sugg_list.pack_start(lbl, False, False, 2)
        else:
            for item in suggestions[:6]:
                t = item["task"]
                badges = " · ".join(item.get("badges", []))
                extra = f" [{badges}]" if badges else ""
                en = "🧠 " if t.energy == "high" else ("⚙️ " if t.energy == "low" else "")
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                row.pack_start(
                    Gtk.Label(label=f"{en}{t.title} ({item['block_minutes']}m){extra}", xalign=0),
                    True, True, 0,
                )
                b_pick = Gtk.Button(label=_("➕ Today"))
                b_pick.connect("clicked", lambda *_, tid=t.id: self._on_pick_suggestion(tid) if self._on_pick_suggestion else None)
                row.pack_end(b_pick, False, False, 0)
                self._sugg_list.pack_start(row, False, False, 0)

        if stalled:
            hdr = Gtk.Label(label=f"<b>{GLib.markup_escape_text(_('Stalled (≥ 2 defers)'))}</b>", xalign=0)
            hdr.set_use_markup(True)
            self._stalled_list.pack_start(hdr, False, False, 2)
            for t in stalled[:3]:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                row.pack_start(Gtk.Label(label=f"{t.title} ({t.deferred_days}{_('d')})", xalign=0), True, True, 0)
                b1 = Gtk.Button(label=_("✂️ Micro-step"))
                b1.connect("clicked", lambda *_, tid=t.id: self._prompt_microstep(tid))
                b2 = Gtk.Button(label=_("📥 Park"))
                b2.connect("clicked", lambda *_, tid=t.id: self._on_park_stalled(tid) if self._on_park_stalled else None)
                b3 = Gtk.Button(label="🗑️")
                b3.connect("clicked", lambda *_, tid=t.id: self._on_archive_stalled(tid) if self._on_archive_stalled else None)
                row.pack_start(b1, False, False, 0)
                row.pack_start(b2, False, False, 0)
                row.pack_start(b3, False, False, 0)
                self._stalled_list.pack_start(row, False, False, 0)

        self._sugg_list.show_all()
        self._stalled_list.show_all()

    def refresh(self, status: dict | None = None) -> None:
        st = status or self._get_status()
        budget = st.get("budget", {})

        # Barre de test des délais (mode test uniquement)
        dsum = self._get_discovery_summary() if self._get_discovery_summary else None
        show_test = bool(self._is_test_bar_visible and self._is_test_bar_visible())
        self._test_bar.set_visible(show_test)
        if show_test and dsum:
            off = dsum.get("simulated_day_offset", 0)
            off_txt = f" (+{off}d)" if off else ""
            self._test_bar_lbl.set_markup(
                f"<b>{_('🧪 Delay test')}</b> · "
                + _("Day #{day} · {date}{off} · {logs}/3 logs").format(
                    day=dsum["active_days_count"],
                    date=dsum.get("effective_date", ""),
                    off=off_txt,
                    logs=dsum["completed_logs"],
                )
            )

        # Accueil Jour 1 (prioritaire, jamais empilé avec une étape découverte)
        show_welcome = bool(self._should_show_welcome and self._should_show_welcome())
        self._welcome_box.set_visible(show_welcome)

        # Découverte guidée (2 niveaux ultra-concis)
        offer = None if show_welcome else (self._get_discovery_offer() if self._get_discovery_offer else None)
        if offer is not None:
            if self._disc_key != offer.feature_key:
                self._disc_more.set_expanded(False)
            self._disc_key = offer.feature_key
            self._disc_last_tip = offer.try_today_tip
            hdr = _("✨ Discovery · Step {n}/9 — {title}").format(n=offer.order, title=offer.title)
            self._disc_lbl.set_markup(
                f"<b>{GLib.markup_escape_text(hdr)}</b>\n"
                f"<small>{GLib.markup_escape_text(offer.short_pitch)}</small>"
            )
            self._disc_more_lbl.set_markup(
                f"<small>{GLib.markup_escape_text(offer.how_it_works)}\n"
                f"<b>{GLib.markup_escape_text(_('10s try:'))}</b> {GLib.markup_escape_text(offer.try_today_tip)}</small>"
            )
            self._disc_box.set_visible(True)
        else:
            self._disc_key = None
            self._disc_last_tip = None
            self._disc_box.set_visible(False)

        if self._disc_toast_text:
            self._disc_toast_lbl.set_text(self._disc_toast_text)
            if self._disc_toast_action_label:
                self._disc_toast_action_btn.set_label(self._disc_toast_action_label)
                self._disc_toast_action_btn.set_visible(True)
            else:
                self._disc_toast_action_btn.set_visible(False)
            self._disc_toast_undo_btn.set_visible(bool(self._disc_toast_feature))
            self._disc_toast_box.set_visible(True)
        else:
            self._disc_toast_box.set_visible(False)

        if dsum and self._on_open_discovery:
            self._disc_footer_btn.set_label(
                _("✨ Discovery ({on}/{total})").format(on=dsum["enabled_count"], total=dsum["total_count"])
            )
            self._disc_footer_btn.set_visible(True)
        else:
            self._disc_footer_btn.set_visible(bool(self._on_open_discovery))

        # Carte héro tâche active / en pause
        feats = self._get_features() if self._get_features else None
        hero = st.get("active_task") or st.get("paused_task")
        if hero is not None:
            self._active_hero_task_id = hero["id"]
            self._active_hero_is_paused = hero.get("status") == "paused"
            emoji = PROFILE_EMOJI.get(hero.get("profile", "focus"), "🟡")
            ign_tag = f" · {_('🚀 ignition')}" if hero.get("ignition_active") else ""
            state_lbl = _("⏸ Paused") if self._active_hero_is_paused else _("▶ In progress")
            if hero.get("status") == "overtime":
                state_lbl = _("⏰ Overtime")
                time_txt = f"+{max(1, int(hero.get('overtime_seconds', 0) // 60))}m"
            else:
                time_txt = _fmt_sec(hero.get("budget_remaining_seconds", 0))
            self._hero_title_lbl.set_markup(
                f"<b>{emoji} {GLib.markup_escape_text(hero['title'])}</b> <small>({GLib.markup_escape_text(state_lbl + ign_tag)})</small>"
            )
            self._hero_time_lbl.set_markup(f'<span size="large"><b>{time_txt}</b></span>')
            cur_step = get_current_subtask(hero)
            if cur_step is not None:
                step_txt = _("Step [{idx}/{total}]: {text}").format(
                    idx=cur_step[0], total=cur_step[1], text=cur_step[2]["text"]
                )
                self._hero_step_lbl.set_markup(f"<small>{GLib.markup_escape_text(step_txt)}</small>")
                self._hero_step_lbl.set_visible(True)
                self._hero_step_btn.set_visible(bool(feats and feats.subtasks_tunnel and self._on_step_done))
            else:
                self._hero_step_lbl.set_visible(False)
                self._hero_step_btn.set_visible(False)
            self._hero_pause_btn.set_label(_("▶ Resume") if self._active_hero_is_paused else _("⏸ Pause"))
            self._hero_pause_btn.set_visible(self._on_pause_resume is not None)
            self._hero_done_btn.set_visible(self._on_task_done is not None)
            self._hero_box.set_visible(True)
        else:
            self._active_hero_task_id = None
            self._hero_box.set_visible(False)

        # Routines bar (fingerprinted)
        routines_list = self._get_routines() if (feats and feats.routines_bar and self._get_routines and self._on_start_routine) else []
        rt_fp = tuple((r.name, r.duration_minutes) for r in routines_list)
        if rt_fp != self._routines_fp:
            self._routines_fp = rt_fp
            for ch in self._routines_box.get_children():
                self._routines_box.remove(ch)
            for rt in routines_list:
                btn = Gtk.Button(label=f"{rt.name} ({rt.duration_minutes}m)")
                btn.connect("clicked", lambda *_, r=rt: self._on_start_routine(r))
                self._routines_box.pack_start(btn, False, False, 0)
            if routines_list:
                self._routines_box.show_all()
        self._routines_box.set_visible(bool(routines_list))

        self._render_suggestions()
        self._btn_add_ignition.set_visible(bool(feats and feats.ignition_5min))
        self._steps_expander.set_visible(bool(feats and feats.subtasks_tunnel))
        self._recap_btn.set_visible(bool(feats and feats.evening_recap))
        self._refresh_calibration_hint()

        self._syncing_controls = True
        try:
            manual = int(budget.get("manual_busy_minutes", 0))
            for m, btn in self._manual_btns.items():
                btn.set_active(m == manual)
            self._allday_check.set_active(bool(budget.get("all_day_blocked")))
            self._iso_switch.set_active(bool(st.get("isolation_enabled", True)))
            self._free_btn.set_active(bool(st.get("free_day", False)))
        finally:
            self._syncing_controls = False

        # All-day banner
        all_day = budget.get("all_day_events", [])
        if all_day:
            titles = ", ".join(e.get("summary", _("Event")) for e in all_day)
            self._allday_lbl.set_text(_("📅 All day: {titles}").format(titles=titles))
            self._allday_box.set_visible(True)
        else:
            self._allday_box.set_visible(False)

        # Erreur calendrier secondaire
        busy_err = st.get("busy_sync_error")
        if busy_err:
            escaped = GLib.markup_escape_text(str(busy_err))
            hdr_err = GLib.markup_escape_text(_("⚠ Secondary calendar offline (cache kept):"))
            self._busy_err_lbl.set_markup(f'<span color="#c01c28">{hdr_err} {escaped}</span>')
            self._busy_err_lbl.set_visible(True)
        else:
            self._busy_err_lbl.set_visible(False)

        # Budget bar
        net_free = int(budget.get("net_free_minutes", 0))
        rec = int(budget.get("recommended_minutes", 0))
        planned = int(budget.get("planned_minutes", 0))
        busy = int(budget.get("merged_busy_minutes", 0)) + int(budget.get("manual_busy_minutes", 0))
        src = budget.get("day_end_source", "")
        pct = int(round((1 - budget.get("buffer_ratio", 0.3)) * 100))
        self._budget_lbl.set_markup(
            f"<b>{GLib.markup_escape_text(_('Net free:'))}</b> {_fmt_min(net_free)} "
            f"({GLib.markup_escape_text(_('busy:'))} {_fmt_min(busy)}) · "
            f"<b>{GLib.markup_escape_text(_('Recommended ({pct}%):').format(pct=pct))}</b> {_fmt_min(rec)} · "
            f"<b>{GLib.markup_escape_text(_('Planned:'))}</b> {_fmt_min(planned)}\n"
            f"<small>{GLib.markup_escape_text(_('Cutoff:'))} {GLib.markup_escape_text(src)}</small>"
        )
        denom = max(1, net_free if net_free > 0 else max(1, planned))
        frac = min(1.0, planned / denom) if planned > 0 else 0.0
        self._budget_bar.set_fraction(frac)
        self._budget_bar.set_text(
            _("{planned} / {rec} recommended").format(planned=_fmt_min(planned), rec=_fmt_min(rec))
        )
        sc = self._budget_bar.get_style_context()
        sc.remove_class("budget-ok")
        sc.remove_class("budget-warn")
        sc.add_class("budget-warn" if budget.get("overloaded") else "budget-ok")

        # Carry over (fingerprinted)
        carry = st.get("carry_over", [])
        carry_fp = tuple((i["id"], i["title"], i.get("profile"), i.get("estimated_minutes")) for i in carry)
        if carry_fp != self._carry_fp:
            self._carry_fp = carry_fp
            for child in self._carry_list.get_children():
                self._carry_list.remove(child)
            for item in carry:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                emoji = PROFILE_EMOJI.get(item.get("profile", "focus"), "🟡")
                lbl = Gtk.Label(
                    label=f"{emoji} {item['title']} ({item.get('estimated_minutes', 30)}m)",
                    xalign=0,
                )
                b_imp = Gtk.Button(label=_("Import"))
                b_imp.connect("clicked", lambda *_, tid=item["id"]: self._on_import_carry(tid))
                b_dis = Gtk.Button(label=_("Dismiss"))
                b_dis.connect("clicked", lambda *_, tid=item["id"]: self._on_dismiss_carry(tid))
                row.pack_start(lbl, True, True, 0)
                row.pack_end(b_dis, False, False, 0)
                row.pack_end(b_imp, False, False, 0)
                self._carry_list.pack_start(row, False, False, 0)
            if carry:
                self._carry_frame.show_all()
        self._carry_frame.set_visible(bool(carry))

        # Tasks list (fingerprinted pour préserver le scroll pendant les ticks 10 s)
        tasks = st.get("tasks", [])
        has_pending = any(t.get("status") == "pending" for t in tasks)
        self._start_next_btn.set_sensitive(has_pending)

        tunnel_on = bool(feats and feats.subtasks_tunnel)
        tasks_fp = (
            tunnel_on,
            tuple(
                (
                    t["id"],
                    t.get("status"),
                    t.get("profile"),
                    t.get("title"),
                    t.get("context_name"),
                    bool(t.get("projected_overflow")),
                    int(t.get("estimated_minutes", 30)),
                    int(t.get("budget_remaining_seconds", 0) // 60) if t.get("status") in ("active", "paused") else 0,
                    int(t.get("overtime_seconds", 0) // 60) if t.get("status") == "overtime" else 0,
                    tuple((s.get("text"), bool(s.get("done"))) for s in normalize_subtasks(t.get("subtasks"))),
                )
                for t in tasks
            ),
        )
        if tasks_fp != self._tasks_fp:
            self._tasks_fp = tasks_fp
            for child in self._tasks_box.get_children():
                self._tasks_box.remove(child)
            if not tasks:
                empty = Gtk.Label(
                    label=_("No tasks planned yet. Add 1 to 5 tasks below to get started."),
                    xalign=0,
                )
                empty.get_style_context().add_class("dim-label")
                self._tasks_box.pack_start(empty, False, False, 8)
            else:
                for idx, t in enumerate(tasks):
                    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                    tid = t["id"]
                    status_t = t.get("status", "pending")
                    prof = t.get("profile", "focus")
                    emoji = PROFILE_EMOJI.get(prof, "🟡")
                    status_prefix = {
                        "active": "▶ ",
                        "overtime": "⏰ ",
                        "paused": "⏸ ",
                        "done": "✅ ",
                        "deferred": "📅 ",
                    }.get(status_t, "")
                    ctx = f" [{t['context_name']}]" if t.get("context_name") else ""
                    dur_txt = f"{t.get('estimated_minutes', 30)}m"
                    if status_t == "overtime":
                        dur_txt = f"+{max(1, int(t.get('overtime_seconds', 0) // 60))}m"
                    elif status_t in ("active", "paused"):
                        dur_txt = _fmt_sec(t.get("budget_remaining_seconds", 0))

                    norm_steps = normalize_subtasks(t.get("subtasks"))
                    step_badge = ""
                    if norm_steps:
                        done_n = sum(1 for s in norm_steps if s["done"])
                        step_badge = f" [{done_n}/{len(norm_steps)}]"

                    title_lbl = Gtk.Label(xalign=0)
                    title_esc = GLib.markup_escape_text(f"{status_prefix}{t['title']}{ctx}{step_badge} · {dur_txt}")
                    if status_t == "done":
                        title_lbl.set_markup(f"<s>{title_esc}</s>")
                    else:
                        title_lbl.set_markup(title_esc)
                    row.pack_start(title_lbl, True, True, 0)

                    if t.get("projected_overflow"):
                        badge = Gtk.Label(label=_("→ Tomorrow"))
                        badge.get_style_context().add_class("overflow-badge")
                        row.pack_start(badge, False, False, 4)

                    next_prof = {"urgent": "focus", "focus": "reportable", "reportable": "urgent"}[prof]
                    b_prof = Gtk.Button(label=emoji)
                    b_prof.set_tooltip_text(_("Switch profile (🔴/🟡/🟢)"))
                    b_prof.connect("clicked", lambda *_, i=tid, np=next_prof: self._on_update_profile(i, np))
                    row.pack_start(b_prof, False, False, 0)

                    if tunnel_on and self._on_set_subtasks is not None and status_t not in ("done", "deferred"):
                        b_cut = Gtk.Button(label="✂️")
                        b_cut.set_tooltip_text(_("Add / edit steps"))
                        b_cut.connect("clicked", lambda *_, i=tid, ss=norm_steps: self._prompt_edit_subtasks(i, ss))
                        row.pack_start(b_cut, False, False, 0)

                    if status_t not in ("done", "deferred"):
                        b_start = Gtk.Button(label="▶")
                        b_start.set_tooltip_text(_("Start this task"))
                        b_start.connect("clicked", lambda *_, i=tid: self._on_start_task(i))
                        row.pack_start(b_start, False, False, 0)

                    b_up = Gtk.Button(label="↑")
                    b_up.set_sensitive(idx > 0)
                    b_up.connect("clicked", lambda *_, i=tid: self._on_reorder_task(i, -1))
                    b_dn = Gtk.Button(label="↓")
                    b_dn.set_sensitive(idx < len(tasks) - 1)
                    b_dn.connect("clicked", lambda *_, i=tid: self._on_reorder_task(i, 1))
                    b_del = Gtk.Button(label="✕")
                    b_del.connect("clicked", lambda *_, i=tid: self._on_delete_task(i))
                    row.pack_start(b_up, False, False, 0)
                    row.pack_start(b_dn, False, False, 0)
                    row.pack_start(b_del, False, False, 0)

                    self._tasks_box.pack_start(row, False, False, 0)
            self._tasks_box.show_all()


class QuickTaskDialog(Gtk.Window):
    """Mini-fenêtre Vitesse 2 : lancer une tâche isolée en 10 s."""

    def __init__(
        self,
        contexts: list[ContextPreset],
        on_launch: Callable[[str, int, str, str | None], None],
        ignition_enabled: bool = False,
        on_launch_ignition: Callable[[str, int, str, str | None], None] | None = None,
    ) -> None:
        super().__init__(title=_("Start a task — ADHDesktop"))
        self.set_default_size(440, 220)
        self.set_border_width(14)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon_name("media-playback-start-symbolic")
        install_app_css()
        add_escape_close(self)

        self._on_launch = on_launch
        self._on_launch_ignition = on_launch_ignition
        self._duration = 30
        self._profile = "focus"

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(root)

        self._title_entry = Gtk.Entry()
        self._title_entry.set_placeholder_text(_("Task title…"))
        self._title_entry.connect("activate", lambda *_: self._submit())
        root.pack_start(self._title_entry, False, False, 0)

        dur_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        dur_row.pack_start(Gtk.Label(label=_("Duration:")), False, False, 0)
        self._dur_btns: dict[int, Gtk.ToggleButton] = {}
        for mins in _DURATION_CHOICES:
            tb = Gtk.ToggleButton(label=f"{mins}m")
            tb.set_active(mins == self._duration)
            tb.connect("toggled", self._pick_dur, mins)
            self._dur_btns[mins] = tb
            dur_row.pack_start(tb, True, True, 0)
        root.pack_start(dur_row, False, False, 0)

        prof_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        prof_row.pack_start(Gtk.Label(label=_("Profile:")), False, False, 0)
        self._prof_btns: dict[str, Gtk.ToggleButton] = {}
        for key, label in _profile_choices():
            tb = Gtk.ToggleButton(label=label)
            tb.set_active(key == self._profile)
            tb.connect("toggled", self._pick_prof, key)
            self._prof_btns[key] = tb
            prof_row.pack_start(tb, True, True, 0)
        root.pack_start(prof_row, False, False, 0)

        ctx_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        ctx_row.pack_start(Gtk.Label(label=_("Context (opt.):")), False, False, 0)
        self._ctx_combo = Gtk.ComboBoxText()
        self._ctx_combo.append("", _("None (current desktop)"))
        for ctx in contexts:
            ws_txt = (
                f" ({_('desktop {n}').format(n=ctx.workspace_index + 1)})"
                if ctx.workspace_index is not None
                else ""
            )
            self._ctx_combo.append(ctx.name, f"{ctx.name}{ws_txt}")
        self._ctx_combo.set_active(0)
        ctx_row.pack_start(self._ctx_combo, True, True, 0)
        root.pack_start(ctx_row, False, False, 0)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_cancel = Gtk.Button(label=_("Cancel"))
        btn_cancel.connect("clicked", lambda *_: self.destroy())
        btn_go = Gtk.Button(label=_("▶ Start"))
        btn_go.get_style_context().add_class("suggested-action")
        btn_go.connect("clicked", lambda *_: self._submit(ignition=False))
        btn_ign = Gtk.Button(label=_("🚀 Just 5 min"))
        btn_ign.connect("clicked", lambda *_: self._submit(ignition=True))
        btn_row.pack_end(btn_go, False, False, 0)
        if ignition_enabled and on_launch_ignition is not None:
            btn_row.pack_end(btn_ign, False, False, 0)
        btn_row.pack_end(btn_cancel, False, False, 0)
        root.pack_end(btn_row, False, False, 0)

        self.show_all()
        self._title_entry.grab_focus()

    def _pick_dur(self, btn: Gtk.ToggleButton, mins: int) -> None:
        if not btn.get_active():
            if self._duration == mins:
                btn.set_active(True)
            return
        self._duration = mins
        for m, other in self._dur_btns.items():
            if m != mins and other.get_active():
                other.set_active(False)

    def _pick_prof(self, btn: Gtk.ToggleButton, key: str) -> None:
        if not btn.get_active():
            if self._profile == key:
                btn.set_active(True)
            return
        self._profile = key
        for k, other in self._prof_btns.items():
            if k != key and other.get_active():
                other.set_active(False)

    def _submit(self, ignition: bool = False) -> None:
        title = self._title_entry.get_text().strip() or _("Quick task ({m}m)").format(m=self._duration)
        ctx = self._ctx_combo.get_active_id() or None
        if ignition and self._on_launch_ignition is not None:
            self._on_launch_ignition(title, self._duration, self._profile, ctx)
        else:
            self._on_launch(title, self._duration, self._profile, ctx)
        self.destroy()


class TransitionSasWindow(Gtk.Window):
    """Sas de transition (sticky multi-bureaux, focus sécurisé, mode Tampon compact)."""

    def __init__(
        self,
        get_status: Callable[[], dict],
        get_coupure_warning: Callable[[int], str | None],
        on_park_a: Callable[[str, str, str], None],       # (task_id, action: later|defer|done, note)
        on_extend_a: Callable[[str, int | None], None],
        on_start_b: Callable[[str, str | None, str | None, str], None],  # (b_id, a_id, a_action, note)
        on_start_buffer: Callable[[str, str | None, str | None, str], None],
        on_skip_buffer: Callable[[], None],
        on_cancel_buffer: Callable[[], None],
        on_stop_all: Callable[[str | None, str | None, str], None],
        get_features: Callable[[], FeaturesConfig] | None = None,
        on_start_b_ignition: Callable[[str, str | None, str | None, str], None] | None = None,
        on_set_subtasks: Callable[[str, str], None] | None = None,
    ) -> None:
        super().__init__(title=_("Transition Sas — ADHDesktop"))
        self.set_default_size(560, 470)
        self.set_border_width(14)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon_name("system-switch-user-symbolic")
        self.set_keep_above(True)
        self.stick()
        _install_css()
        add_escape_close(self)

        self._get_status = get_status
        self._get_coupure_warning = get_coupure_warning
        self._on_park_a = on_park_a
        self._on_extend_a = on_extend_a
        self._on_start_b = on_start_b
        self._on_start_buffer = on_start_buffer
        self._on_skip_buffer = on_skip_buffer
        self._on_cancel_buffer = on_cancel_buffer
        self._on_stop_all = on_stop_all
        self._get_features = get_features
        self._on_start_b_ignition = on_start_b_ignition
        self._on_set_subtasks = on_set_subtasks

        self._from_task_id: str | None = None
        self._from_action: str = "done"
        self._selected_b_id: str | None = None
        self._b_fp: tuple | None = None
        self._b_has_steps: dict[str, bool] = {}

        self._stack = Gtk.Stack()
        self.add(self._stack)

        # ---- Vue 1 : Sas complet ----
        self._full_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._step1_frame = Gtk.Frame(label=_("Step 1 — Park the current task"))
        s1_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        s1_box.set_border_width(10)
        self._step1_frame.add(s1_box)

        self._task_a_lbl = Gtk.Label(xalign=0)
        self._task_a_lbl.set_line_wrap(True)
        s1_box.pack_start(self._task_a_lbl, False, False, 0)

        self._task_a_steps_lbl = Gtk.Label(xalign=0)
        self._task_a_steps_lbl.set_line_wrap(True)
        self._task_a_steps_lbl.get_style_context().add_class("dim-label")
        s1_box.pack_start(self._task_a_steps_lbl, False, False, 0)

        note_lbl = Gtk.Label(label=_("Where I left off / next micro-step to resume:"), xalign=0)
        s1_box.pack_start(note_lbl, False, False, 0)

        self._note_view = Gtk.TextView()
        self._note_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        note_scroll = Gtk.ScrolledWindow()
        note_scroll.set_min_content_height(80)
        note_scroll.set_shadow_type(Gtk.ShadowType.IN)
        note_scroll.add(self._note_view)
        s1_box.pack_start(note_scroll, False, True, 0)

        self._a_action_btns: dict[str, Gtk.ToggleButton] = {}
        pill_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for act_id, label in (
            ("later", _("↩️ Later today")),
            ("block_done", _("⏭️ Block done (continue later)")),
            ("defer", _("📅 Tomorrow")),
            ("done", _("✅ Done")),
        ):
            tb = Gtk.ToggleButton(label=label)
            _disable_default_action(tb)
            tb.set_active(act_id == self._from_action)
            tb.connect("toggled", self._pick_a_action, act_id)
            self._a_action_btns[act_id] = tb
            pill_row.pack_start(tb, True, True, 0)
        s1_box.pack_start(pill_row, False, False, 0)

        self._extend_btn = _disable_default_action(Gtk.Button(label=_("+10 min")))
        self._extend_btn.connect("clicked", self._handle_extend_a)
        s1_box.pack_start(self._extend_btn, False, False, 0)
        self._full_box.pack_start(self._step1_frame, False, False, 0)

        # Étape 2 : Amorcer B
        self._step2_frame = Gtk.Frame(label=_("Step 2 — Start what comes next"))
        s2_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        s2_box.set_border_width(10)
        self._step2_frame.add(s2_box)

        self._b_choices_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        s2_box.pack_start(self._b_choices_box, False, False, 0)

        self._warn_lbl = Gtk.Label(xalign=0)
        self._warn_lbl.set_line_wrap(True)
        self._warn_lbl.get_style_context().add_class("banner-warn")
        s2_box.pack_start(self._warn_lbl, False, False, 0)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._btn_start_b = _disable_default_action(Gtk.Button(label=_("▶ Start B")))
        self._btn_start_b.connect("clicked", self._handle_start_b)
        self._btn_ign_b = _disable_default_action(Gtk.Button(label=_("🚀 Just 5 min")))
        self._btn_ign_b.connect("clicked", self._handle_start_b_ignition)
        self._btn_split_b = _disable_default_action(Gtk.Button(label=_("✂️ Split into steps")))
        self._btn_split_b.connect("clicked", self._handle_split_b)
        self._btn_buffer = _disable_default_action(Gtk.Button(label=_("☕ 3 min buffer before B")))
        self._btn_buffer.connect("clicked", self._handle_start_buffer)
        self._btn_stop = _disable_default_action(Gtk.Button(label=_("🛑 Stop without chaining")))
        self._btn_stop.connect("clicked", self._handle_stop_all)
        btn_row.pack_start(self._btn_start_b, True, True, 0)
        btn_row.pack_start(self._btn_ign_b, False, False, 0)
        btn_row.pack_start(self._btn_split_b, False, False, 0)
        btn_row.pack_start(self._btn_buffer, True, True, 0)
        btn_row.pack_start(self._btn_stop, True, True, 0)
        s2_box.pack_start(btn_row, False, False, 0)
        self._full_box.pack_start(self._step2_frame, False, False, 0)

        self._stack.add_named(self._full_box, "full")

        # ---- Vue 2 : Mode compact Tampon 3 min ----
        self._buf_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._buf_box.set_valign(Gtk.Align.CENTER)
        self._buf_title = Gtk.Label(xalign=0.5)
        self._buf_title.set_line_wrap(True)
        self._buf_countdown = Gtk.Label(xalign=0.5)
        self._buf_box.pack_start(self._buf_title, False, False, 0)
        self._buf_box.pack_start(self._buf_countdown, False, False, 0)
        buf_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        b_now = _disable_default_action(Gtk.Button(label=_("▶ Start now")))
        b_now.connect("clicked", lambda *_: self._on_skip_buffer())
        b_cancel = _disable_default_action(Gtk.Button(label=_("Cancel")))
        b_cancel.connect("clicked", lambda *_: self._handle_cancel_buffer())
        buf_btns.pack_start(b_now, True, True, 0)
        buf_btns.pack_start(b_cancel, False, False, 0)
        self._buf_box.pack_start(buf_btns, False, False, 0)
        self._stack.add_named(self._buf_box, "buffer")

        self.show_all()
        self.refresh()
        self.present_with_time(Gdk.CURRENT_TIME)
        self._note_view.grab_focus()

    def _get_note_text(self) -> str:
        buf = self._note_view.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False).strip()

    def _pick_a_action(self, btn: Gtk.ToggleButton, act_id: str) -> None:
        if not btn.get_active():
            if self._from_action == act_id:
                btn.set_active(True)
            return
        self._from_action = act_id
        for k, other in self._a_action_btns.items():
            if k != act_id and other.get_active():
                other.set_active(False)

    def _handle_extend_a(self, *_) -> None:
        if not self._from_task_id:
            return
        self._on_extend_a(self._from_task_id, None)
        self.destroy()

    def _handle_start_b(self, *_) -> None:
        if not self._selected_b_id:
            return
        self._on_start_b(
            self._selected_b_id,
            self._from_task_id,
            self._from_action if self._from_task_id else None,
            self._get_note_text(),
        )
        self.destroy()

    def _handle_start_b_ignition(self, *_) -> None:
        if not self._selected_b_id or self._on_start_b_ignition is None:
            return
        self._on_start_b_ignition(
            self._selected_b_id,
            self._from_task_id,
            self._from_action if self._from_task_id else None,
            self._get_note_text(),
        )
        self.destroy()

    def _handle_split_b(self, *_) -> None:
        if not self._selected_b_id or self._on_set_subtasks is None:
            return
        dlg = Gtk.Dialog(title=_("Split into steps (1 per line)"), transient_for=self, flags=0)
        dlg.add_buttons(_("Cancel"), Gtk.ResponseType.CANCEL, _("Save"), Gtk.ResponseType.OK)
        tv = Gtk.TextView()
        tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        sc = Gtk.ScrolledWindow()
        sc.set_min_content_width(360)
        sc.set_min_content_height(120)
        sc.add(tv)
        dlg.get_content_area().pack_start(sc, True, True, 8)
        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            buf = tv.get_buffer()
            txt = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
            self._on_set_subtasks(self._selected_b_id, txt)
        dlg.destroy()
        self.refresh()

    def _handle_start_buffer(self, *_) -> None:
        if not self._selected_b_id:
            return
        self._on_start_buffer(
            self._selected_b_id,
            self._from_task_id,
            self._from_action if self._from_task_id else None,
            self._get_note_text(),
        )
        self.refresh()

    def _handle_cancel_buffer(self) -> None:
        self._on_cancel_buffer()
        self.destroy()

    def _handle_stop_all(self, *_) -> None:
        self._on_stop_all(
            self._from_task_id,
            self._from_action if self._from_task_id else None,
            self._get_note_text(),
        )
        self.destroy()

    def _pick_b(self, btn: Gtk.RadioButton, tid: str, est_min: int) -> None:
        if not btn.get_active():
            return
        self._selected_b_id = tid
        self._update_warning(est_min)
        feats = self._get_features() if self._get_features else None
        has_steps = self._b_has_steps.get(tid, False)
        self._btn_split_b.set_visible(bool(feats and feats.subtasks_tunnel and not has_steps))

    def _update_warning(self, est_min: int) -> None:
        warn = self._get_coupure_warning(est_min)
        if warn:
            self._warn_lbl.set_text(warn)
            self._warn_lbl.set_visible(True)
        else:
            self._warn_lbl.set_visible(False)

    def refresh(self, status: dict | None = None) -> None:
        st = status or self._get_status()
        if st.get("buffer_active"):
            nxt = st.get("buffer_next_task") or {}
            nxt_title = nxt.get("title", _("Next task"))
            rem = _fmt_sec(st.get("buffer_remaining_seconds", 0))
            buf_hdr = GLib.markup_escape_text(_("☕ Stand up / drink water"))
            buf_nxt = GLib.markup_escape_text(_("Next: {title}").format(title=nxt_title))
            self._buf_title.set_markup(f"<b>{buf_hdr}</b>\n{buf_nxt}")
            self._buf_countdown.set_markup(f'<span size="xx-large"><b>{rem}</b></span>')
            self._stack.set_visible_child_name("buffer")
            self.resize(360, 160)
            self.stick()
            return

        self._stack.set_visible_child_name("full")
        task_a = st.get("active_task") or st.get("paused_task")
        if task_a is not None:
            self._from_task_id = task_a["id"]
            prof = task_a.get("profile", "focus")
            emoji = PROFILE_EMOJI.get(prof, "🟡")
            snoozes = int(task_a.get("snooze_count", 0))
            report_txt = _(" · defer #{n}").format(n=snoozes) if (prof == "focus" and snoozes >= 2) else ""
            if task_a.get("status") == "overtime":
                over_m = max(1, int(task_a.get("overtime_seconds", 0) // 60))
                t_info = f"⏰ +{over_m}m"
            else:
                t_info = _fmt_sec(task_a.get("budget_remaining_seconds", 0))
            self._task_a_lbl.set_markup(
                f"<b>{emoji} {GLib.markup_escape_text(task_a['title'])}</b> ({t_info}{report_txt})"
            )
            rem_steps = [s["text"] for s in normalize_subtasks(task_a.get("subtasks")) if not s["done"]]
            if rem_steps:
                preview = " · ".join(rem_steps[:3])
                more = f" (+{len(rem_steps) - 3})" if len(rem_steps) > 3 else ""
                self._task_a_steps_lbl.set_text(
                    _("Remaining steps: {steps}").format(steps=f"{preview}{more}")
                )
                self._task_a_steps_lbl.set_visible(True)
            else:
                self._task_a_steps_lbl.set_visible(False)
            self._step1_frame.set_visible(True)
            is_multi = bool(task_a.get("is_multisession") or (task_a.get("source_task_id") and task_a.get("actual_seconds", 0) > 0))
            if "block_done" in self._a_action_btns:
                self._a_action_btns["block_done"].set_visible(is_multi)
            if "done" in self._a_action_btns:
                self._a_action_btns["done"].set_label(_("🏁 Task finished") if is_multi else _("✅ Done"))
            if not is_multi and self._from_action == "block_done":
                self._a_action_btns["done"].set_active(True)
            if prof == "urgent":
                self._extend_btn.set_label(_("+15 min (elastic cap)"))
                self._extend_btn.set_visible(True)
            elif prof == "focus":
                rep = _(" — defer #{n}").format(n=snoozes + 1) if snoozes >= 1 else ""
                self._extend_btn.set_label(_("+10 min{rep}").format(rep=rep))
                self._extend_btn.set_visible(True)
            else:
                if task_a.get("reportable_grace_used"):
                    self._extend_btn.set_visible(False)
                else:
                    self._extend_btn.set_label(_("+5 min (one-time grace to wrap up)"))
                    self._extend_btn.set_visible(True)
        else:
            self._from_task_id = None
            self._step1_frame.set_visible(False)

        # Next task candidates (max 3), avec priorité à la tâche interrompue par un imprévu urgent
        all_tasks = st.get("tasks", [])
        interrupted_id = st.get("interrupted_task_id")
        candidates = [
            t for t in all_tasks
            if t.get("status") in ("pending", "paused") and t.get("id") != self._from_task_id
        ]
        candidates.sort(key=lambda t: (0 if t.get("id") == interrupted_id else 1, 0 if t.get("status") == "pending" else 1))
        pending = candidates[:3]
        feats = self._get_features() if self._get_features else None
        self._btn_ign_b.set_visible(bool(feats and feats.ignition_5min and self._on_start_b_ignition))

        b_fp = (
            interrupted_id,
            bool(feats and feats.subtasks_tunnel),
            tuple((t["id"], t.get("title"), t.get("estimated_minutes"), bool(t.get("subtasks"))) for t in pending),
        )
        if b_fp != self._b_fp:
            self._b_fp = b_fp
            self._b_has_steps = {t["id"]: bool(t.get("subtasks")) for t in pending}
            for child in self._b_choices_box.get_children():
                self._b_choices_box.remove(child)

            if not pending:
                self._selected_b_id = None
                self._b_choices_box.pack_start(
                    Gtk.Label(label=_("No other pending task in today's plan."), xalign=0),
                    False, False, 0,
                )
                self._btn_start_b.set_sensitive(False)
                self._btn_ign_b.set_sensitive(False)
                self._btn_split_b.set_visible(False)
                self._btn_buffer.set_sensitive(False)
                self._warn_lbl.set_visible(False)
            else:
                group = None
                if self._selected_b_id not in {t["id"] for t in pending}:
                    self._selected_b_id = pending[0]["id"]
                selected_est = pending[0].get("estimated_minutes", 30)
                for t in pending:
                    emoji = PROFILE_EMOJI.get(t.get("profile", "focus"), "🟡")
                    est = int(t.get("estimated_minutes", 30))
                    prefix = _("↩️ Resume: ") if t.get("id") == interrupted_id else ""
                    rb = Gtk.RadioButton.new_with_label_from_widget(
                        group, f"{prefix}{emoji} {t['title']} ({est} min)"
                    )
                    _disable_default_action(rb)
                    if group is None:
                        group = rb
                    if t["id"] == self._selected_b_id:
                        rb.set_active(True)
                        selected_est = est
                    rb.connect("toggled", self._pick_b, t["id"], est)
                    self._b_choices_box.pack_start(rb, False, False, 0)
                self._btn_start_b.set_sensitive(True)
                self._btn_ign_b.set_sensitive(True)
                self._btn_split_b.set_visible(
                    bool(feats and feats.subtasks_tunnel and not self._b_has_steps.get(self._selected_b_id, False))
                )
                self._btn_buffer.set_sensitive(True)
                self._update_warning(selected_est)
            self._b_choices_box.show_all()


class QuickCaptureDialog(Gtk.Window):
    """Capture éclair 1 ligne (Idée parking / Pour demain / Imprévu urgent avec aperçu d'impact)."""

    def __init__(
        self,
        active_task_title: str | None,
        on_idea: Callable[[str], None],
        on_tomorrow: Callable[[str], None],
        on_preview_urgent: Callable[[int], dict],
        on_launch_urgent: Callable[[str, int, str], None],
        urgent_mode: bool = False,
    ) -> None:
        super().__init__(title=_("Quick capture — ADHDesktop"))
        self.set_default_size(500, 170)
        self.set_border_width(14)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_keep_above(True)
        self.stick()
        _install_css()
        add_escape_close(self)

        self._on_idea = on_idea
        self._on_tomorrow = on_tomorrow
        self._on_preview_urgent = on_preview_urgent
        self._on_launch_urgent = on_launch_urgent
        self._urg_minutes = 30

        self.connect("key-press-event", self._on_key_press)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(root)

        self._entry = Gtk.Entry()
        self._entry.set_placeholder_text(_("Idea, task for tomorrow, or urgent interrupt…"))
        self._entry.connect("activate", self._handle_enter)
        root.pack_start(self._entry, False, False, 0)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        b_idea = Gtk.Button(label=_("📝 Idea → idea parking"))
        b_idea.connect("clicked", lambda *_: self._submit_idea())
        b_tmr = Gtk.Button(label=_("📅 For tomorrow"))
        b_tmr.connect("clicked", lambda *_: self._submit_tomorrow())
        self._b_urg_toggle = Gtk.ToggleButton(label=_("🚨 Urgent interrupt now"))
        self._b_urg_toggle.set_active(urgent_mode)
        self._b_urg_toggle.connect("toggled", self._toggle_urgent_panel)
        btn_row.pack_start(b_idea, True, True, 0)
        btn_row.pack_start(b_tmr, True, True, 0)
        btn_row.pack_start(self._b_urg_toggle, True, True, 0)
        root.pack_start(btn_row, False, False, 0)

        # Panneau dépliable Imprévu urgent
        self._urg_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        dur_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        dur_row.pack_start(Gtk.Label(label=_("Duration:")), False, False, 0)
        self._dur_btns: dict[int, Gtk.ToggleButton] = {}
        for mins in (15, 30, 45, 60):
            tb = Gtk.ToggleButton(label=f"{mins}m")
            tb.set_active(mins == self._urg_minutes)
            tb.connect("toggled", self._pick_urg_dur, mins)
            self._dur_btns[mins] = tb
            dur_row.pack_start(tb, True, True, 0)
        self._urg_box.pack_start(dur_row, False, False, 0)

        self._note_entry = Gtk.Entry()
        if active_task_title:
            self._note_entry.set_placeholder_text(
                _("Quick note on '{title}' (opt.)").format(title=active_task_title)
            )
            self._urg_box.pack_start(self._note_entry, False, False, 0)

        self._impact_lbl = Gtk.Label(xalign=0)
        self._impact_lbl.set_line_wrap(True)
        self._impact_lbl.get_style_context().add_class("banner-warn")
        self._urg_box.pack_start(self._impact_lbl, False, False, 0)

        b_go = Gtk.Button(label=_("🚨 Launch interrupt"))
        b_go.get_style_context().add_class("suggested-action")
        b_go.connect("clicked", lambda *_: self._submit_urgent())
        self._urg_box.pack_start(b_go, False, False, 0)
        root.pack_start(self._urg_box, False, False, 0)

        hint_lbl = Gtk.Label(label=_("Enter: submit · Esc: close"), xalign=1)
        hint_lbl.get_style_context().add_class("kbd-hint")
        root.pack_start(hint_lbl, False, False, 0)

        self.show_all()
        self._urg_box.set_visible(urgent_mode)
        if urgent_mode:
            self._refresh_impact()
        self.present_with_time(Gdk.CURRENT_TIME)
        self._entry.grab_focus()

    def _on_key_press(self, _w, event) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        return False

    def _handle_enter(self, *_) -> None:
        if self._b_urg_toggle.get_active():
            self._submit_urgent()
        else:
            self._submit_idea()

    def _toggle_urgent_panel(self, btn: Gtk.ToggleButton) -> None:
        show = btn.get_active()
        self._urg_box.set_visible(show)
        if show:
            self._refresh_impact()

    def _pick_urg_dur(self, btn: Gtk.ToggleButton, mins: int) -> None:
        if not btn.get_active():
            if self._urg_minutes == mins:
                btn.set_active(True)
            return
        self._urg_minutes = mins
        for m, other in self._dur_btns.items():
            if m != mins and other.get_active():
                other.set_active(False)
        self._refresh_impact()

    def _refresh_impact(self) -> None:
        info = self._on_preview_urgent(self._urg_minutes)
        self._impact_lbl.set_text(info.get("summary", ""))

    def _submit_idea(self) -> None:
        txt = self._entry.get_text().strip()
        if txt:
            self._on_idea(txt)
        self.destroy()

    def _submit_tomorrow(self) -> None:
        txt = self._entry.get_text().strip()
        if txt:
            self._on_tomorrow(txt)
        self.destroy()

    def _submit_urgent(self) -> None:
        txt = self._entry.get_text().strip() or _("Urgent interrupt")
        note = self._note_entry.get_text().strip() if self._note_entry.get_parent() else ""
        self._on_launch_urgent(txt, self._urg_minutes, note)
        self.destroy()


class EveningRecapWindow(Gtk.Window):
    """Micro-bilan du soir (30 s, factuel, zéro score, report 1-clic)."""

    def __init__(
        self,
        get_status: Callable[[], dict],
        on_defer_remaining: Callable[[], tuple[int, str]],
        on_parking_thought: Callable[[str], None],
    ) -> None:
        super().__init__(title=_("Evening recap — ADHDesktop"))
        self.set_default_size(500, 380)
        self.set_border_width(14)
        self.set_position(Gtk.WindowPosition.CENTER)
        install_app_css()
        add_escape_close(self)

        self._get_status = get_status
        self._on_defer_remaining = on_defer_remaining
        self._on_parking_thought = on_parking_thought

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(root)

        self._done_lbl = Gtk.Label(xalign=0)
        self._done_lbl.set_line_wrap(True)
        done_frame = Gtk.Frame(label=_("Today's progress"))
        done_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        done_box.set_border_width(8)
        done_box.pack_start(self._done_lbl, False, False, 0)
        done_frame.add(done_box)
        root.pack_start(done_frame, True, True, 0)

        self._rem_lbl = Gtk.Label(xalign=0)
        self._rem_lbl.set_line_wrap(True)
        self._defer_btn = Gtk.Button(label=_("📅 Defer remaining to tomorrow"))
        self._defer_btn.connect("clicked", self._handle_defer)
        rem_frame = Gtk.Frame(label=_("Still open today"))
        rem_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        rem_box.set_border_width(8)
        rem_box.pack_start(self._rem_lbl, False, False, 0)
        rem_box.pack_start(self._defer_btn, False, False, 0)
        rem_frame.add(rem_box)
        root.pack_start(rem_frame, False, False, 0)

        thought_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._thought_entry = Gtk.Entry()
        self._thought_entry.set_placeholder_text(_("Thought to park before stopping (→ idea parking)"))
        self._thought_entry.connect("activate", self._handle_thought)
        b_save = Gtk.Button(label=_("Save"))
        b_save.connect("clicked", self._handle_thought)
        thought_row.pack_start(self._thought_entry, True, True, 0)
        thought_row.pack_start(b_save, False, False, 0)
        root.pack_start(thought_row, False, False, 0)

        self._feedback = Gtk.Label(xalign=0)
        root.pack_start(self._feedback, False, False, 0)

        b_close = Gtk.Button(label=_("Close"))
        b_close.connect("clicked", lambda *_: self.destroy())
        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        btn_row.pack_end(b_close, False, False, 0)
        root.pack_start(btn_row, False, False, 0)

        self.show_all()
        self.refresh()

    def _handle_defer(self, *_) -> None:
        _, msg = self._on_defer_remaining()
        self._feedback.set_text(msg)
        self.refresh()

    def _handle_thought(self, *_) -> None:
        txt = self._thought_entry.get_text().strip()
        if not txt:
            return
        self._on_parking_thought(txt)
        self._thought_entry.set_text("")
        self._feedback.set_text(_("Thought saved to your idea parking file."))

    def refresh(self) -> None:
        st = self._get_status()
        tasks = st.get("tasks", [])
        done_or_prog = [t for t in tasks if t.get("status") == "done" or t.get("actual_seconds", 0) > 0]
        remaining = [
            t for t in tasks
            if t.get("status") in ("pending", "active", "paused", "overtime")
            and not t.get("is_quick_timer")
            and not t.get("is_routine")
        ]

        if done_or_prog:
            total_min = int(round(sum(t.get("actual_seconds", 0) for t in done_or_prog) / 60.0))
            lines = [_("Time logged today: {dur}").format(dur=_fmt_min(total_min)), ""]
            for t in done_or_prog:
                est = int(t.get("estimated_minutes", 30))
                act = int(round(t.get("actual_seconds", 0) / 60.0))
                mark = "✅" if t.get("status") == "done" else "·"
                lines.append(
                    _("{mark} {title} — est. {est}m / actual {act}m").format(
                        mark=mark, title=t["title"], est=est, act=act
                    )
                )
            self._done_lbl.set_text("\n".join(lines))
        else:
            self._done_lbl.set_text(_("No tasks logged today."))

        if remaining:
            self._rem_lbl.set_text("\n".join(f"• {t['title']}" for t in remaining))
            self._defer_btn.set_label(_("📅 Defer {n} remaining to tomorrow").format(n=len(remaining)))
            self._defer_btn.set_sensitive(True)
        else:
            self._rem_lbl.set_text(_("Nothing left to defer — day wrapped up cleanly."))
            self._defer_btn.set_label(_("📅 Defer remaining to tomorrow"))
            self._defer_btn.set_sensitive(False)
