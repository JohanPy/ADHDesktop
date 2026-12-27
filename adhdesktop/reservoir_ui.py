"""Fenêtre GTK3 « Réservoir & Inbox » (3 onglets légers conditionnés par [features])."""

from __future__ import annotations

from datetime import timedelta
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from adhdesktop.config import FeaturesConfig, ThemeConfig
from adhdesktop.i18n import _
from adhdesktop.reservoir import ReservoirEngine
from adhdesktop.ui_style import add_escape_close, install_app_css

_BUCKETS = ["15m", "30m", "1h", "2h+"]
_PROFILES = [("urgent", "🔴"), ("focus", "🟡"), ("reportable", "🟢")]
_ENERGIES = [("high", "🧠"), ("low", "⚙️")]
def _day_names() -> tuple[str, ...]:
    return (_("Mon"), _("Tue"), _("Wed"), _("Thu"), _("Fri"), _("Sat"), _("Sun"))


class ReservoirWindow(Gtk.Window):
    """Gestion visuelle légère : Inbox (À trier), Réservoir, Modèles & Récurrences."""

    def __init__(
        self,
        reservoir: ReservoirEngine,
        get_features: Callable[[], FeaturesConfig],
        get_themes: Callable[[], list[ThemeConfig]],
        get_conflicts: Callable[[], list[str]],
        on_send_to_today: Callable[[str], None],
        on_scan_inbox: Callable[[], None],
        on_clear_inbox: Callable[[], tuple[bool, str]],
        on_changed: Callable[[], None],
        initial_tab: int = 0,
        get_calibration_hint: Callable[[str | None, int], object | None] | None = None,
        on_task_done_log: Callable[[object], None] | None = None,
    ) -> None:
        super().__init__(title=_("Task Backlog — ADHDesktop"))
        self.set_default_size(780, 640)
        self.set_border_width(12)
        self.set_icon_name("view-list-symbolic")
        install_app_css()
        add_escape_close(self)

        self._reservoir = reservoir
        self._get_features = get_features
        self._get_themes = get_themes
        self._get_conflicts = get_conflicts
        self._on_send_to_today = on_send_to_today
        self._on_scan_inbox = on_scan_inbox
        self._on_clear_inbox = on_clear_inbox
        self._on_changed = on_changed
        self._get_calibration_hint = get_calibration_hint
        self._on_task_done_log = on_task_done_log

        self._filter_status = "active"  # active | waiting | dormant | done
        self._filter_theme = ""
        self._filter_energy = ""
        self._filter_query = ""
        # Fingerprints pour ne jamais effacer une saisie en cours lors d'un tick daemon 10 s
        self._inbox_fp: tuple | None = None
        self._res_fp: tuple | None = None
        self._tpl_fp: tuple | None = None

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add(root)

        self._conflict_lbl = Gtk.Label(xalign=0)
        self._conflict_lbl.set_line_wrap(True)
        root.pack_start(self._conflict_lbl, False, False, 0)

        self._notebook = Gtk.Notebook()
        root.pack_start(self._notebook, True, True, 0)

        self._inbox_page = self._build_inbox_tab()
        self._res_page = self._build_reservoir_tab()
        self._tpl_page = self._build_templates_tab()

        self._inbox_tab_lbl = Gtk.Label(label=_("📥 To triage"))
        self._notebook.append_page(self._inbox_page, self._inbox_tab_lbl)
        self._notebook.append_page(self._res_page, Gtk.Label(label=_("🗂️ Backlog")))
        self._notebook.append_page(self._tpl_page, Gtk.Label(label=_("♻️ Templates & Recurrences")))

        self._feedback = Gtk.Label(label="", xalign=0)
        self._feedback.set_line_wrap(True)
        root.pack_start(self._feedback, False, False, 0)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_close = Gtk.Button(label=_("Close"))
        btn_close.connect("clicked", lambda *_: self.destroy())
        footer.pack_end(btn_close, False, False, 0)
        root.pack_start(footer, False, False, 0)

        self.show_all()
        self.refresh()
        self._notebook.set_current_page(min(initial_tab, 2))

    def _set_feedback(self, msg: str, is_error: bool = False) -> None:
        prefix = "⚠ " if is_error else "✓ "
        self._feedback.set_text(prefix + msg if msg else "")

    # ---------------- Onglet 1 : Inbox (À trier) ----------------

    def _build_inbox_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(10)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._inbox_entry = Gtk.Entry()
        self._inbox_entry.set_placeholder_text(_("Dump an idea quickly…"))
        self._inbox_entry.connect("activate", self._handle_inbox_quick_add)
        btn_add = Gtk.Button(label=_("➕ Add"))
        btn_add.connect("clicked", self._handle_inbox_quick_add)
        btn_sync = Gtk.Button(label=_("🔄 Scan inbox"))
        btn_sync.connect("clicked", lambda *_: (self._on_scan_inbox(), self.refresh()))
        btn_clear = Gtk.Button(label=_("🧹 Clear inbox-tasks.md"))
        btn_clear.connect("clicked", self._handle_clear_inbox)
        top.pack_start(self._inbox_entry, True, True, 0)
        top.pack_start(btn_add, False, False, 0)
        top.pack_start(btn_sync, False, False, 0)
        top.pack_start(btn_clear, False, False, 0)
        box.pack_start(top, False, False, 0)

        self._inbox_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.add(self._inbox_list)
        box.pack_start(sc, True, True, 0)
        return box

    def _handle_inbox_quick_add(self, *_) -> None:
        txt = self._inbox_entry.get_text().strip()
        if not txt:
            return
        self._reservoir.add_task(title=txt, status="inbox")
        self._inbox_entry.set_text("")
        self._on_changed()
        self.refresh()

    def _handle_clear_inbox(self, *_) -> None:
        ok, msg = self._on_clear_inbox()
        self._set_feedback(msg, is_error=not ok)
        self.refresh()

    def _render_inbox(self) -> None:
        items = [t for t in self._reservoir.state.tasks if t.status == "inbox"]
        fp = tuple((t.id, t.title, t.theme, t.estimated_bucket, t.default_profile, t.energy) for t in items)
        if fp == self._inbox_fp:
            return
        self._inbox_fp = fp

        for ch in self._inbox_list.get_children():
            self._inbox_list.remove(ch)

        if not items:
            lbl = Gtk.Label(label=_("Inbox is empty. Take a breath!"), xalign=0)
            lbl.get_style_context().add_class("dim-label")
            self._inbox_list.pack_start(lbl, False, False, 6)
            self._inbox_list.show_all()
            return

        themes = self._get_themes()
        for task in items:
            card = Gtk.Frame()
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            vbox.set_border_width(8)
            card.add(vbox)

            title_lbl = Gtk.Label(xalign=0)
            title_lbl.set_markup(f"<b>📥 {GLib.markup_escape_text(task.title)}</b>")
            title_lbl.set_line_wrap(True)
            vbox.pack_start(title_lbl, False, False, 0)

            row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            theme_cb = Gtk.ComboBoxText()
            theme_cb.append("", _("Theme…"))
            for th in themes:
                theme_cb.append(th.name, th.name)
            theme_cb.set_active_id(task.theme or "")
            if theme_cb.get_active_id() is None:
                theme_cb.set_active(0)

            dur_cb = Gtk.ComboBoxText()
            for b in _BUCKETS:
                dur_cb.append(b, b)
            dur_cb.set_active_id(task.estimated_bucket or "30m")

            prof_cb = Gtk.ComboBoxText()
            for k, em in _PROFILES:
                prof_cb.append(k, em)
            prof_cb.set_active_id(task.default_profile or "focus")

            en_cb = Gtk.ComboBoxText()
            en_cb.append("", _("Energy…"))
            for k, em in _ENERGIES:
                en_cb.append(k, em)
            en_cb.set_active_id(task.energy or "")
            if en_cb.get_active_id() is None:
                en_cb.set_active(0)

            row1.pack_start(theme_cb, False, False, 0)
            row1.pack_start(dur_cb, False, False, 0)
            row1.pack_start(prof_cb, False, False, 0)
            row1.pack_start(en_cb, False, False, 0)
            vbox.pack_start(row1, False, False, 0)

            row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            tgt_e = Gtk.Entry()
            tgt_e.set_placeholder_text(_("Target YYYY-MM-DD"))
            tgt_e.set_width_chars(14)
            due_e = Gtk.Entry()
            due_e.set_placeholder_text(_("Due YYYY-MM-DD"))
            due_e.set_width_chars(14)
            nb_e = Gtk.Entry()
            nb_e.set_placeholder_text(_("Not before YYYY-MM-DD"))
            nb_e.set_width_chars(14)
            step_e = Gtk.Entry()
            step_e.set_placeholder_text(_("1st micro-step (opt.)"))
            row2.pack_start(tgt_e, False, False, 0)
            row2.pack_start(due_e, False, False, 0)
            row2.pack_start(nb_e, False, False, 0)
            row2.pack_start(step_e, True, True, 0)
            vbox.pack_start(row2, False, False, 0)

            today = self._reservoir._today()
            qdate_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            qdate_row.pack_start(Gtk.Label(label=_("Quick target:"), xalign=0), False, False, 0)
            for lbl_d, days_off in ((_("Today"), 0), (_("Tomorrow"), 1), (_("+7 d"), 7)):
                target_iso = (today + timedelta(days=days_off)).isoformat()
                bd = Gtk.Button(label=lbl_d)
                bd.connect("clicked", lambda *_, e=tgt_e, d=target_iso: e.set_text(d))
                qdate_row.pack_start(bd, False, False, 0)
            vbox.pack_start(qdate_row, False, False, 0)

            row3 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            tid = task.id

            def _promote(send_today: bool, tid=tid, tcb=theme_cb, dcb=dur_cb, pcb=prof_cb, ecb=en_cb, tg=tgt_e, du=due_e, nb=nb_e, st=step_e):
                self._reservoir.promote_inbox_task(
                    tid,
                    theme=tcb.get_active_id() or None,
                    estimated_bucket=dcb.get_active_id() or "30m",
                    default_profile=pcb.get_active_id() or "focus",
                    energy=ecb.get_active_id() or None,
                    target_date=tg.get_text().strip() or None,
                    due_date=du.get_text().strip() or None,
                    not_before=nb.get_text().strip() or None,
                    first_subtask=st.get_text().strip() or None,
                )
                if send_today:
                    self._on_send_to_today(tid)
                self._on_changed()
                self.refresh()

            b_val = Gtk.Button(label=_("✅ Save to backlog"))
            b_val.connect("clicked", lambda *_, fn=_promote: fn(False))
            b_tod = Gtk.Button(label=_("➕ Send to today"))
            b_tod.get_style_context().add_class("suggested-action")
            b_tod.connect("clicked", lambda *_, fn=_promote: fn(True))
            b_del = Gtk.Button(label=_("🗑️ Delete"))
            b_del.connect("clicked", lambda *_, i=tid: (self._reservoir.delete_task(i), self._on_changed(), self.refresh()))
            row3.pack_start(b_val, False, False, 0)
            row3.pack_start(b_tod, False, False, 0)
            row3.pack_end(b_del, False, False, 0)
            vbox.pack_start(row3, False, False, 0)

            self._inbox_list.pack_start(card, False, False, 0)

        self._inbox_list.show_all()

    # ---------------- Onglet 2 : Réservoir ----------------

    def _build_reservoir_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(10)

        tip_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        tip_box.get_style_context().add_class("banner-allday")
        tip_lbl = Gtk.Label(
            label=_("💡 Dump tasks here — each morning, pick only 3 to 5 suggestions in the Day Plan."),
            xalign=0,
        )
        tip_lbl.set_line_wrap(True)
        tip_close = Gtk.Button(label="✕")
        tip_close.set_relief(Gtk.ReliefStyle.NONE)
        tip_close.connect("clicked", lambda *_: tip_box.set_visible(False))
        tip_box.pack_start(tip_lbl, True, True, 0)
        tip_box.pack_end(tip_close, False, False, 0)
        box.pack_start(tip_box, False, False, 0)

        filters = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._res_status_cb = Gtk.ComboBoxText()
        for k, lbl in (
            ("active", _("Active")),
            ("waiting", _("Waiting")),
            ("dormant", _("Dormant (Not before)")),
            ("done", _("Done")),
        ):
            self._res_status_cb.append(k, lbl)
        self._res_status_cb.set_active_id("active")
        self._res_status_cb.connect("changed", self._handle_res_filter)

        self._res_theme_cb = Gtk.ComboBoxText()
        self._res_theme_cb.append("", _("All themes"))
        for th in self._get_themes():
            self._res_theme_cb.append(th.name, th.name)
        self._res_theme_cb.set_active(0)
        self._res_theme_cb.connect("changed", self._handle_res_filter)

        self._res_en_cb = Gtk.ComboBoxText()
        self._res_en_cb.append("", _("Any energy"))
        self._res_en_cb.append("high", _("🧠 Fresh mind"))
        self._res_en_cb.append("low", _("⚙️ Autopilot"))
        self._res_en_cb.set_active(0)
        self._res_en_cb.connect("changed", self._handle_res_filter)

        self._res_search_entry = Gtk.SearchEntry()
        self._res_search_entry.set_placeholder_text(_("Search…"))
        self._res_search_entry.connect("search-changed", self._handle_res_filter)

        filters.pack_start(self._res_status_cb, False, False, 0)
        filters.pack_start(self._res_theme_cb, False, False, 0)
        filters.pack_start(self._res_en_cb, False, False, 0)
        filters.pack_start(self._res_search_entry, True, True, 0)
        box.pack_start(filters, False, False, 0)

        # Ajout rapide au réservoir
        add_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._res_add_entry = Gtk.Entry()
        self._res_add_entry.set_placeholder_text(_("New task in backlog…"))
        self._res_add_entry.connect("activate", self._handle_res_add)
        self._res_add_theme = Gtk.ComboBoxText()
        self._res_add_theme.append("", _("Theme…"))
        for th in self._get_themes():
            self._res_add_theme.append(th.name, th.name)
        self._res_add_theme.set_active(0)
        self._res_add_dur = Gtk.ComboBoxText()
        for b in _BUCKETS:
            self._res_add_dur.append(b, b)
        self._res_add_dur.set_active_id("30m")
        self._res_add_theme.connect("changed", lambda *_: self._refresh_cal_hint())
        self._res_add_dur.connect("changed", lambda *_: self._refresh_cal_hint())
        btn_add = Gtk.Button(label=_("➕ Add"))
        btn_add.connect("clicked", self._handle_res_add)
        add_row.pack_start(self._res_add_entry, True, True, 0)
        add_row.pack_start(self._res_add_theme, False, False, 0)
        add_row.pack_start(self._res_add_dur, False, False, 0)
        add_row.pack_start(btn_add, False, False, 0)
        box.pack_start(add_row, False, False, 0)

        self._res_cal_lbl = Gtk.Label(xalign=0)
        self._res_cal_lbl.get_style_context().add_class("dim-label")
        box.pack_start(self._res_cal_lbl, False, False, 0)

        self._res_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.add(self._res_list)
        box.pack_start(sc, True, True, 0)
        return box

    def _handle_res_filter(self, *_) -> None:
        self._filter_status = self._res_status_cb.get_active_id() or "active"
        self._filter_theme = self._res_theme_cb.get_active_id() or ""
        self._filter_energy = self._res_en_cb.get_active_id() or ""
        self._filter_query = self._res_search_entry.get_text().strip().lower()
        self._res_fp = None
        self._render_reservoir()

    def _handle_res_add(self, *_) -> None:
        title = self._res_add_entry.get_text().strip()
        if not title:
            return
        self._reservoir.add_task(
            title=title,
            theme=self._res_add_theme.get_active_id() or None,
            estimated_bucket=self._res_add_dur.get_active_id() or "30m",
            status="open",
        )
        self._res_add_entry.set_text("")
        self._on_changed()
        self.refresh()

    def _handle_mark_done(self, task_id: str) -> None:
        task = self._reservoir.get_task(task_id)
        if self._reservoir.mark_done(task_id):
            if task is not None and self._on_task_done_log is not None:
                self._on_task_done_log(task)
            self._on_changed()
            self.refresh()

    def _prompt_waiting(self, task_id: str) -> None:
        dlg = Gtk.Dialog(title=_("Set as waiting"), transient_for=self, flags=0)
        dlg.add_buttons(_("Cancel"), Gtk.ResponseType.CANCEL, _("Confirm"), Gtk.ResponseType.OK)
        ca = dlg.get_content_area()
        ca.set_spacing(6)
        ca.set_border_width(10)
        who_e = Gtk.Entry()
        who_e.set_placeholder_text(_("Waiting for (person, team, email…)"))
        fw_e = Gtk.Entry()
        fw_e.set_placeholder_text(_("Follow-up date YYYY-MM-DD (optional)"))
        q_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        today = self._reservoir._today()
        for lbl_d, days_off in ((_("Today"), 0), (_("Tomorrow"), 1), (_("+7 d"), 7)):
            iso = (today + timedelta(days=days_off)).isoformat()
            bd = Gtk.Button(label=lbl_d)
            bd.connect("clicked", lambda *_, e=fw_e, d=iso: e.set_text(d))
            q_row.pack_start(bd, False, False, 0)
        ca.pack_start(who_e, False, False, 0)
        ca.pack_start(fw_e, False, False, 0)
        ca.pack_start(q_row, False, False, 0)
        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            self._reservoir.set_waiting(task_id, who_e.get_text(), fw_e.get_text().strip() or None)
            self._on_changed()
            self.refresh()
        dlg.destroy()

    def _render_reservoir(self) -> None:
        today_str = self._reservoir._today().isoformat()
        shown = []
        for t in self._reservoir.state.tasks:
            if self._filter_theme and (t.theme or "") != self._filter_theme:
                continue
            if self._filter_energy and (t.energy or "") != self._filter_energy:
                continue
            if self._filter_query:
                hay = f"{t.title} {t.theme or ''} {t.waiting_for} {' '.join(t.next_subtasks)}".lower()
                if self._filter_query not in hay:
                    continue
            if self._filter_status == "active":
                if t.status not in ("open", "in_progress"):
                    continue
                if t.not_before and t.not_before > today_str:
                    continue
            elif self._filter_status == "waiting":
                if t.status != "waiting":
                    continue
            elif self._filter_status == "dormant":
                if not (t.status in ("open", "in_progress") and t.not_before and t.not_before > today_str):
                    continue
            elif self._filter_status == "done":
                if t.status != "done":
                    continue
            shown.append(t)

        fp = (
            self._filter_status,
            self._filter_theme,
            self._filter_energy,
            self._filter_query,
            tuple(
                (t.id, t.title, t.status, t.theme, t.energy, t.estimated_bucket, t.due_date, t.waiting_for, t.waiting_followup_date, t.not_before, tuple(t.next_subtasks))
                for t in shown
            ),
        )
        if fp == self._res_fp:
            return
        self._res_fp = fp

        for ch in self._res_list.get_children():
            self._res_list.remove(ch)

        if not shown:
            lbl = Gtk.Label(label=_("No tasks match this filter."), xalign=0)
            lbl.get_style_context().add_class("dim-label")
            self._res_list.pack_start(lbl, False, False, 6)
            self._res_list.show_all()
            return

        for t in shown:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            en = "🧠 " if t.energy == "high" else ("⚙️ " if t.energy == "low" else "")
            th = f"[{t.theme}] " if t.theme else ""
            dur = t.estimated_bucket or f"{t.estimated_minutes}m"
            extra = ""
            if t.status == "waiting":
                extra = f" · ⏳ {t.waiting_for or '?'}" + (f" ({_('follow-up')} {t.waiting_followup_date})" if t.waiting_followup_date else "")
            elif t.due_date:
                extra = f" · {_('due')} {t.due_date}"
            elif t.not_before and t.not_before > today_str:
                extra = f" · {_('wake')} {t.not_before}"
            if t.next_subtasks:
                extra += f" · {_('next:')} {t.next_subtasks[0]}"
            lbl = Gtk.Label(label=f"{en}{th}{t.title} ({dur}){extra}", xalign=0)
            lbl.set_line_wrap(True)
            row.pack_start(lbl, True, True, 0)

            tid = t.id
            if t.status != "done":
                b_tod = Gtk.Button(label=_("➕ Today"))
                b_tod.connect("clicked", lambda *_, i=tid: (self._on_send_to_today(i), self._on_changed(), self.refresh()))
                b_wait = Gtk.Button(label="⏳")
                b_wait.set_tooltip_text(_("Set as waiting…"))
                b_wait.connect("clicked", lambda *_, i=tid: self._prompt_waiting(i))
                b_done = Gtk.Button(label="✅")
                b_done.set_tooltip_text(_("Mark done"))
                b_done.connect("clicked", lambda *_, i=tid: self._handle_mark_done(i))
                row.pack_start(b_tod, False, False, 0)
                row.pack_start(b_wait, False, False, 0)
                row.pack_start(b_done, False, False, 0)
            b_arch = Gtk.Button(label="🗑️")
            b_arch.set_tooltip_text(_("Archive"))
            b_arch.connect("clicked", lambda *_, i=tid: (self._reservoir.archive_task(i), self._on_changed(), self.refresh()))
            row.pack_start(b_arch, False, False, 0)
            self._res_list.pack_start(row, False, False, 0)

        self._res_list.show_all()

    # ---------------- Onglet 3 : Modèles & Récurrences ----------------

    def _build_templates_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(10)

        tpl_hdr = Gtk.Label(label=f"<b>{GLib.markup_escape_text(_('1-click Templates'))}</b>", xalign=0)
        tpl_hdr.set_use_markup(True)
        box.pack_start(tpl_hdr, False, False, 0)

        self._tpl_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.pack_start(self._tpl_box, False, False, 0)

        # Ajout rapide de modèle
        tpl_add = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._new_tpl_name = Gtk.Entry()
        self._new_tpl_name.set_placeholder_text(_("New template…"))
        self._new_tpl_theme = Gtk.ComboBoxText()
        self._new_tpl_theme.append("", _("Theme…"))
        for th in self._get_themes():
            self._new_tpl_theme.append(th.name, th.name)
        self._new_tpl_theme.set_active(0)
        self._new_tpl_dur = Gtk.ComboBoxText()
        for b in _BUCKETS:
            self._new_tpl_dur.append(b, b)
        self._new_tpl_dur.set_active_id("30m")
        b_add_tpl = Gtk.Button(label=_("➕ Template"))
        b_add_tpl.connect("clicked", self._handle_add_template)
        tpl_add.pack_start(self._new_tpl_name, True, True, 0)
        tpl_add.pack_start(self._new_tpl_theme, False, False, 0)
        tpl_add.pack_start(self._new_tpl_dur, False, False, 0)
        tpl_add.pack_start(b_add_tpl, False, False, 0)
        box.pack_start(tpl_add, False, False, 0)

        rec_hdr = Gtk.Label(label=f"<b>{GLib.markup_escape_text(_('Singleton Recurrences'))}</b>", xalign=0)
        rec_hdr.set_use_markup(True)
        box.pack_start(rec_hdr, False, False, 4)

        self._rec_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.pack_start(self._rec_box, True, True, 0)

        # Ajout rapide de récurrence after_completion
        rec_add = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._new_rec_name = Gtk.Entry()
        self._new_rec_name.set_placeholder_text(_("New recurrence (after completion)…"))
        self._new_rec_days = Gtk.SpinButton.new_with_range(1, 90, 1)
        self._new_rec_days.set_value(7)
        self._new_rec_days.set_tooltip_text(_("Interval in days after completion"))
        b_add_rec = Gtk.Button(label=_("➕ Recurrence"))
        b_add_rec.connect("clicked", self._handle_add_recurrence)
        rec_add.pack_start(self._new_rec_name, True, True, 0)
        rec_add.pack_start(Gtk.Label(label=_("every")), False, False, 0)
        rec_add.pack_start(self._new_rec_days, False, False, 0)
        rec_add.pack_start(Gtk.Label(label=_("d")), False, False, 0)
        rec_add.pack_start(b_add_rec, False, False, 0)
        box.pack_start(rec_add, False, False, 0)

        return box

    def _handle_add_template(self, *_) -> None:
        name = self._new_tpl_name.get_text().strip()
        if not name:
            return
        self._reservoir.add_template(
            name=name,
            theme=self._new_tpl_theme.get_active_id() or None,
            estimated_bucket=self._new_tpl_dur.get_active_id() or "30m",
        )
        self._new_tpl_name.set_text("")
        self._on_changed()
        self.refresh()

    def _handle_add_recurrence(self, *_) -> None:
        name = self._new_rec_name.get_text().strip()
        if not name:
            return
        self._reservoir.add_recurrence(
            name=name,
            mode="after_completion",
            interval_days=int(self._new_rec_days.get_value()),
        )
        self._new_rec_name.set_text("")
        self._on_changed()
        self.refresh()

    def _render_templates(self) -> None:
        fp = (
            tuple((t.id, t.name, t.theme, t.estimated_bucket) for t in self._reservoir.state.templates),
            tuple((r.id, r.name, r.enabled, r.mode, r.interval_days, tuple(r.weekdays), r.next_spawn_date) for r in self._reservoir.state.recurrences),
        )
        if fp == self._tpl_fp:
            return
        self._tpl_fp = fp

        for ch in self._tpl_box.get_children():
            self._tpl_box.remove(ch)
        for tpl in self._reservoir.state.templates:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            lbl = Gtk.Label(
                label=f"{tpl.name} [{tpl.theme or '—'}] · {tpl.estimated_bucket}",
                xalign=0,
            )
            b_use = Gtk.Button(label=_("➕ Create task"))
            b_use.connect(
                "clicked",
                lambda *_, tid=tpl.id: (
                    self._reservoir.create_task_from_template(tid),
                    self._on_changed(),
                    self._set_feedback(_("Task created from template.")),
                    self.refresh(),
                ),
            )
            b_del = Gtk.Button(label="✕")
            b_del.connect(
                "clicked",
                lambda *_, tid=tpl.id: (self._reservoir.delete_template(tid), self._on_changed(), self.refresh()),
            )
            row.pack_start(lbl, True, True, 0)
            row.pack_start(b_use, False, False, 0)
            row.pack_start(b_del, False, False, 0)
            self._tpl_box.pack_start(row, False, False, 0)
        self._tpl_box.show_all()

        for ch in self._rec_box.get_children():
            self._rec_box.remove(ch)
        day_names = _day_names()
        for rec in self._reservoir.state.recurrences:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            if rec.mode == "after_completion":
                sched = _("{n} d after completion").format(n=rec.interval_days or 1)
            else:
                sched = ", ".join(day_names[d] for d in rec.weekdays) or _("weekly")
            nxt = f" · {_('next:')} {rec.next_spawn_date}" if rec.next_spawn_date else ""
            lbl = Gtk.Label(label=f"{rec.name} ({sched}){nxt}", xalign=0)
            sw = Gtk.Switch()
            sw.set_active(rec.enabled)
            sw.connect(
                "state-set",
                lambda _s, st, rid=rec.id: (self._reservoir.set_recurrence_enabled(rid, bool(st)), self._on_changed(), False)[-1],
            )
            b_del = Gtk.Button(label="✕")
            b_del.connect(
                "clicked",
                lambda *_, rid=rec.id: (self._reservoir.delete_recurrence(rid), self._on_changed(), self.refresh()),
            )
            row.pack_start(lbl, True, True, 0)
            row.pack_start(sw, False, False, 0)
            row.pack_start(b_del, False, False, 0)
            self._rec_box.pack_start(row, False, False, 0)
        self._rec_box.show_all()

    def refresh(self) -> None:
        feats = self._get_features()
        inbox_count = sum(1 for t in self._reservoir.state.tasks if t.status == "inbox")
        self._inbox_tab_lbl.set_text(
            _("📥 To triage ({n})").format(n=inbox_count) if inbox_count > 0 else _("📥 To triage")
        )
        self._inbox_page.set_visible(feats.notes_bridge or inbox_count > 0)
        self._tpl_page.set_visible(feats.templates_recurrences)

        conflicts = self._get_conflicts()
        if conflicts:
            msg = GLib.markup_escape_text(
                _("⚠ Nextcloud conflict detected: {files}").format(files=", ".join(conflicts))
            )
            self._conflict_lbl.set_markup(f'<span color="#c01c28">{msg}</span>')
            self._conflict_lbl.set_visible(True)
        else:
            self._conflict_lbl.set_visible(False)

        self._render_inbox()
        self._render_reservoir()
        self._render_templates()
        self._refresh_cal_hint()

    def _refresh_cal_hint(self) -> None:
        feats = self._get_features()
        if not feats.time_calibration or self._get_calibration_hint is None:
            self._res_cal_lbl.set_visible(False)
            return
        th = self._res_add_theme.get_active_id() or None
        bucket = self._res_add_dur.get_active_id() or "30m"
        mins = {"15m": 15, "30m": 30, "1h": 60, "2h+": 120}.get(bucket, 30)
        hint = self._get_calibration_hint(th, mins)
        if hint is None or bucket == "2h+":
            self._res_cal_lbl.set_visible(False)
            return
        self._res_cal_lbl.set_text(hint.format_neutral(th or _("General")))
        self._res_cal_lbl.set_visible(True)
