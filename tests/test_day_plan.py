"""Tests unitaires complets du moteur pur DayPlanEngine (Phase 1 / V1.2)."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from adhdesktop.actions import append_parking_idea, append_parking_resume, ensure_parking_entry
from adhdesktop.calendar_sync import CalendarEvent
from adhdesktop.config import Config
from adhdesktop.day_plan import (
    DayPlanEngine,
    find_end_of_day_cutoff,
    get_current_subtask,
    load_day_plan,
    normalize_subtasks,
    parse_subtasks_text,
    save_day_plan,
    select_neutral_workspace,
    upcoming_coupure_warning,
)
from adhdesktop.tray import MAX_TRAY_LABEL_LEN, format_tray_label


class FakeDayBackend:
    def __init__(self, ws_count: int = 4, current_ws: int = 0, media: str | None = None) -> None:
        self.notifications: list[tuple[str, str, str, bool, list[tuple[str, str]] | None]] = []
        self.switched: list[int] = []
        self.opened_resources: list[tuple[str, int | None]] = []
        self.resume_notes: list[tuple[str, str]] = []
        self.ws_count = ws_count
        self.current_ws = current_ws
        self.media = media

    def notify(
        self,
        title: str,
        body: str,
        urgency: str = "normal",
        persistent: bool = False,
        actions: list[tuple[str, str]] | None = None,
    ) -> None:
        self.notifications.append((title, body, urgency, persistent, actions))

    def switch_workspace(self, index: int) -> bool:
        self.current_ws = index
        self.switched.append(index)
        return True

    def open_resource(self, uri_or_path: str, target_workspace: int | None = None) -> None:
        self.opened_resources.append((uri_or_path, target_workspace))

    def append_parking_resume(self, task_title: str, note: str, now: datetime) -> None:
        self.resume_notes.append((task_title, note))

    def is_media_active(self) -> str | None:
        return self.media

    def get_workspace_count(self) -> int:
        return self.ws_count

    def get_current_workspace(self) -> int | None:
        return self.current_ws


def _make_engine(start_dt: datetime | None = None, media: str | None = None, ws_count: int = 4, current_ws: int = 0):
    tz = ZoneInfo("Europe/Paris")
    now_ref = {"dt": start_dt or datetime(2026, 12, 28, 14, 0, tzinfo=tz)}
    mono_ref = {"t": 0.0}
    backend = FakeDayBackend(ws_count=ws_count, current_ws=current_ws, media=media)
    cfg = Config()
    engine = DayPlanEngine(
        config=cfg,
        backend=backend,
        wall_clock=lambda: now_ref["dt"],
        monotonic_clock=lambda: mono_ref["t"],
    )
    return tz, now_ref, mono_ref, backend, engine


def _advance(engine: DayPlanEngine, now_ref: dict, mono_ref: dict, seconds: float, step: float = 30.0, **tick_kwargs):
    rem = seconds
    while rem > 0:
        d = min(step, rem)
        mono_ref["t"] += d
        now_ref["dt"] += timedelta(seconds=d)
        engine.tick(**tick_kwargs)
        rem -= d


def test_budget_from_now_with_merged_intervals_and_post_cutoff():
    tz, now_ref, _, _, engine = _make_engine(datetime(2026, 12, 28, 10, 0, tzinfo=ZoneInfo("Europe/Paris")))
    midday = CalendarEvent("c-mid", "Midi", datetime(2026, 12, 28, 12, 0, tzinfo=tz), datetime(2026, 12, 28, 13, 30, tzinfo=tz))
    evening = CalendarEvent("c-eve", "Soir", datetime(2026, 12, 28, 18, 0, tzinfo=tz), datetime(2026, 12, 28, 21, 0, tzinfo=tz))
    night = CalendarEvent("c-night", "Nuit", datetime(2026, 12, 28, 22, 0, tzinfo=tz), datetime(2026, 12, 29, 6, 0, tzinfo=tz))
    # Chevauche partiellement la pause de midi
    mtg = CalendarEvent("m1", "Réunion", datetime(2026, 12, 28, 12, 30, tzinfo=tz), datetime(2026, 12, 28, 14, 0, tzinfo=tz))
    allday = CalendarEvent("a1", "Colloque", datetime(2026, 12, 28, 0, 0, tzinfo=tz), datetime(2026, 12, 29, 0, 0, tzinfo=tz), is_all_day=True)

    engine.set_calendar_context(
        coupure_events=[midday, evening, night],
        busy_timed_events=[mtg],
        busy_all_day_events=[allday],
    )
    budget = engine.compute_budget()
    assert budget["gross_minutes"] == 480  # 10h -> 18h
    assert budget["merged_busy_minutes"] == 120  # 12h -> 14h fusionné
    assert budget["net_free_minutes"] == 360
    assert budget["recommended_minutes"] == 252  # 360 * 0.70
    assert len(budget["all_day_events"]) == 1

    # Après la borne du soir -> budget 0 mais tâche manuelle autorisée
    now_ref["dt"] = datetime(2026, 12, 28, 19, 30, tzinfo=tz)
    b_late = engine.compute_budget()
    assert b_late["net_free_minutes"] == 0
    ok, _, t = engine.start_quick_timer(15, title="Note du soir")
    assert ok and t.status == "active"

    # Vérification fallback 18h30 sans Coupure du jour >= 16h
    day_end, src = find_end_of_day_cutoff(datetime(2026, 12, 28, 14, 0, tzinfo=tz), [midday])
    assert day_end.hour == 18 and day_end.minute == 30
    assert "18:30" in src


def test_projected_overflow_priority_reportable_then_focus_preserves_urgent():
    tz, _, _, _, engine = _make_engine(datetime(2026, 12, 28, 17, 0, tzinfo=ZoneInfo("Europe/Paris")))
    eve = CalendarEvent("eve", "Soir", datetime(2026, 12, 28, 18, 0, tzinfo=tz), datetime(2026, 12, 28, 21, 0, tzinfo=tz))
    engine.set_calendar_context(coupure_events=[eve])  # 60 min net free

    t_urgent = engine.add_task("Urgent A", profile="urgent", estimated_minutes=30)
    t_focus = engine.add_task("Focus B", profile="focus", estimated_minutes=30)
    t_report = engine.add_task("Report C", profile="reportable", estimated_minutes=30)

    engine.compute_budget()
    assert t_report.projected_overflow is True
    assert t_focus.projected_overflow is False
    assert t_urgent.projected_overflow is False

    # Ajout d'une autre tâche urgente -> pousse Focus B en overflow avant Urgent A
    t_urgent2 = engine.add_task("Urgent D", profile="urgent", estimated_minutes=30)
    engine.compute_budget()
    assert t_report.projected_overflow is True
    assert t_focus.projected_overflow is True
    assert t_urgent.projected_overflow is False
    assert t_urgent2.projected_overflow is False


def test_three_stop_profiles_t5_t0_reminders_and_grace():
    _, now_ref, mono_ref, backend, engine = _make_engine()

    # 1. URGENT : aucune relance répétitive après T=0
    t_u = engine.add_task("Urgence", profile="urgent", estimated_minutes=10, start_now=True)
    engine.tick()
    _advance(engine, now_ref, mono_ref, 5 * 60)  # T-5
    assert any("ends in 5 min" in n[0] for n in backend.notifications)
    _advance(engine, now_ref, mono_ref, 5 * 60)  # T=0
    assert t_u.status == "overtime"
    count_after_t0 = len(backend.notifications)
    _advance(engine, now_ref, mono_ref, 25 * 60)
    assert len(backend.notifications) == count_after_t0

    # 2. FOCUS : relance toutes les 10 min + compteur report #2
    backend.notifications.clear()
    t_f = engine.add_task("Focus", profile="focus", estimated_minutes=10, start_now=True)
    _advance(engine, now_ref, mono_ref, 10 * 60)
    assert t_f.status == "overtime"
    c0 = len(backend.notifications)
    _advance(engine, now_ref, mono_ref, 10 * 60)
    assert len(backend.notifications) == c0 + 1
    engine.extend_active_task(10)
    engine.extend_active_task(10)
    assert t_f.snooze_count == 2
    _advance(engine, now_ref, mono_ref, 20 * 60)
    assert any("defer #2" in n[1] or "defer #2" in n[0] for n in backend.notifications)

    # 3. REPORTABLE : sursis unique +5 min puis bouton masqué + relance toutes les 5 min
    backend.notifications.clear()
    t_r = engine.add_task("Admin", profile="reportable", estimated_minutes=10, start_now=True)
    _advance(engine, now_ref, mono_ref, 10 * 60)
    assert t_r.status == "overtime"
    actions_first = backend.notifications[-1][4]
    assert actions_first is not None and any(a[0] == "task_extend_5" for a in actions_first)
    ok1, _ = engine.extend_active_task(5)
    ok2, _ = engine.extend_active_task(5)
    assert ok1 is True and ok2 is False
    _advance(engine, now_ref, mono_ref, 5 * 60)
    actions_after = backend.notifications[-1][4]
    assert actions_after is not None and not any(a[0] == "task_extend_5" for a in actions_after)
    c_rep = len(backend.notifications)
    _advance(engine, now_ref, mono_ref, 5 * 60)
    assert len(backend.notifications) == c_rep + 1


def test_sleep_dt_clamped_and_coupure_mode_film_no_autoresume():
    _, now_ref, mono_ref, _, engine = _make_engine()
    task = engine.add_task("Code", profile="focus", estimated_minutes=30, start_now=True)
    engine.tick()
    # Saut de 2 heures d'horloge monotone (mise en veille) -> borné à 60 s
    mono_ref["t"] += 7200.0
    now_ref["dt"] += timedelta(seconds=7200)
    engine.tick()
    assert task.actual_seconds == 60.0

    # PrepareForSleep met en pause
    engine.on_prepare_for_sleep()
    assert task.status == "paused"
    assert engine.state.pause_reason == "sleep"

    # Reprise manuelle puis pause par Coupure
    engine.resume_paused_task(task.id)
    assert task.status == "active"
    engine.tick(coupure_active=True, film_active=False)
    assert task.status == "paused"
    assert engine.state.pause_reason == "coupure"

    # Si Mode Film est actif, la tâche NE reprend JAMAIS automatiquement
    engine.tick(coupure_active=False, film_active=True)
    assert task.status == "paused"
    assert engine.get_active_task() is None

    # Sans Mode Film, la reprise auto est autorisée
    engine.tick(coupure_active=False, film_active=False)
    assert task.status == "active"


def test_afk_rollback_safe_and_hors_ecran_credit_spills_to_overtime():
    _, now_ref, mono_ref, backend, engine = _make_engine()
    task = engine.add_task("Lecture", profile="focus", estimated_minutes=10, start_now=True)
    engine.tick()

    # Média actif -> AFK inhibé
    backend.media = "média en lecture (firefox)"
    _advance(engine, now_ref, mono_ref, 5 * 60, idle_seconds=900.0)
    assert task.status == "active"

    # Fin média, 5 min travaillées -> idle 10 min : rollback borné à session_actual_seconds (pas < 0)
    backend.media = None
    engine.tick(idle_seconds=600.0)
    assert task.status == "paused"
    assert task.actual_seconds >= 0.0
    assert engine.state.afk_pending_task_id == task.id

    # L'utilisateur revient après 12 min totales (720 s) -> notification neutre 3 boutons
    engine.state.afk_pending_seconds = 720.0
    engine.tick(idle_seconds=2.0)
    assert backend.notifications[-1][4] is not None
    assert {a[0] for a in backend.notifications[-1][4]} == {"afk_ignore", "afk_credit", "afk_sas"}

    # Choix Hors-écran (+12m) sur un budget restant de 10m -> déborde proprement en overtime (2m)
    ok, _ = engine.resolve_afk("credit")
    assert ok
    assert task.budget_remaining_seconds == 0.0
    assert task.overtime_seconds == 120.0
    assert task.status == "overtime"


def test_neutral_workspace_and_buffer_auto_start():
    assert select_neutral_workspace(0, 4) == 3  # bureau 4
    assert select_neutral_workspace(3, 4) == 0  # déjà sur bureau 4 -> bureau 1
    assert select_neutral_workspace(0, 1) is None

    _, now_ref, mono_ref, backend, engine = _make_engine(current_ws=3)
    t_a = engine.add_task("A", profile="focus", estimated_minutes=20, context_name="Cours", start_now=True)
    t_b = engine.add_task("B", profile="focus", estimated_minutes=20)
    # Simule l'utilisateur actuellement sur le dernier bureau (bureau 4 / index 3)
    backend.current_ws = 3
    engine.start_buffer(t_b.id, from_task_id=t_a.id, from_action="done", resume_note="Fin partie 1")

    assert t_a.status == "done"
    assert backend.resume_notes == [("A", "Fin partie 1")]
    # t_b n'a pas de contexte et on était déjà sur le dernier bureau (3) -> bascule vers 0
    assert backend.switched[-1] == 0
    assert engine.state.buffer_active is True

    _advance(engine, now_ref, mono_ref, 3 * 60)
    assert engine.state.buffer_active is False
    assert engine.get_active_task().id == t_b.id


def test_date_rollover_carry_over_and_persistence(tmp_path):
    path = tmp_path / "day_plan.json"
    tz = ZoneInfo("Europe/Paris")
    now_ref = {"dt": datetime(2026, 12, 28, 16, 0, tzinfo=tz)}
    mono_ref = {"t": 0.0}
    backend = FakeDayBackend()
    engine = DayPlanEngine(
        Config(),
        backend,
        state_path=path,
        wall_clock=lambda: now_ref["dt"],
        monotonic_clock=lambda: mono_ref["t"],
    )
    engine.add_task("Rédiger rapport", profile="focus", estimated_minutes=45, start_now=True)
    engine.start_quick_timer(15, title="Quick timer ignoré")
    assert path.exists()

    # Lendemain -> tasks vidées, seule la tâche non-quick est en carry_over
    now_ref["dt"] = datetime(2026, 12, 29, 8, 30, tzinfo=tz)
    mono_ref["t"] += 10.0
    st = engine.tick()
    assert st["tasks"] == []
    assert [t["title"] for t in st["carry_over"]] == ["Rédiger rapport"]
    assert st["carry_over"][0]["deferred_days"] == 1

    loaded = load_day_plan(path)
    assert len(loaded.carry_over) == 1
    save_day_plan(loaded, path)


def test_free_day_silences_morning_prompt_and_tray_label_length():
    tz, _, _, backend, engine = _make_engine(datetime(2026, 12, 28, 9, 0, tzinfo=ZoneInfo("Europe/Paris")))
    engine.set_free_day(True)
    engine.tick(idle_seconds=5.0)
    assert backend.notifications == []

    # Label compact strictement <= 30 caractères
    c_status = {"mode": "countdown", "label": "⏳ 1h40"}
    dp_status = {
        "active_task": {
            "title": "Corriger intégralement les TP SQL avancés de la promo",
            "status": "active",
            "profile": "focus",
            "budget_remaining_seconds": 18 * 60,
            "overtime_seconds": 0,
            "snooze_count": 0,
        }
    }
    lbl = format_tray_label(c_status, dp_status)
    assert len(lbl) <= MAX_TRAY_LABEL_LEN

    # Priorité absolue à Coupure / Mode Film
    assert format_tray_label({"mode": "active", "label": "🌙 Coupure"}, dp_status) == "🌙 Coupure"
    assert format_tray_label({"mode": "film", "label": "🎬 Mode Film"}, dp_status) == "🎬 Mode Film"

    # Avertissement coupure proche dans le Sas
    eve = CalendarEvent("e", "Soir", datetime(2026, 12, 28, 9, 10, tzinfo=tz), datetime(2026, 12, 28, 10, 0, tzinfo=tz))
    warn = upcoming_coupure_warning(datetime(2026, 12, 28, 9, 0, tzinfo=tz), [eve], 30)
    assert warn is not None and "Soir" in warn


def test_parking_resume_and_prefill(tmp_path):
    parking = tmp_path / "parking-idees.md"
    now = datetime(2026, 12, 28, 14, 30, tzinfo=ZoneInfo("Europe/Paris"))
    append_parking_resume(str(parking), "Corriger TP", "Arrêté au groupe C, ex. 3.", now)
    append_parking_resume(str(parking), "Admin EDT", "Attendre réponse salle 104.", now)
    text = parking.read_text(encoding="utf-8")
    assert text.count("## 2026-12-28") == 1
    assert "### [14:30] Resume — Corriger TP" in text
    assert "### [14:30] Resume — Admin EDT" in text

    evt = CalendarEvent("e1", "Coupure soir", now, now + timedelta(hours=2))
    ensure_parking_entry(str(parking), evt, now, active_task_title="Corriger TP")
    text2 = parking.read_text(encoding="utf-8")
    assert "Active task: Corriger TP" in text2

    append_parking_idea(str(parking), "Tester nouvel exo SQL", now)
    assert "- [14:30] Tester nouvel exo SQL" in parking.read_text(encoding="utf-8")


def test_subtasks_tunnel_legacy_compat_and_tray_label():
    # Rétrocompatibilité list[str] et {"title": ...}
    legacy = normalize_subtasks(["Étape 1", {"title": "Étape 2"}, {"id": "x", "text": "Étape 3", "done": True}])
    assert [s["text"] for s in legacy] == ["Étape 1", "Étape 2", "Étape 3"]
    assert legacy[2]["done"] is True

    parsed = parse_subtasks_text("- [ ] Lister notions\n* Écrire plan\n3. Tester exo\n\n- [x] Déjà fait")
    assert [p.text for p in parsed] == ["Lister notions", "Écrire plan", "Tester exo", "Déjà fait"]
    assert parsed[3].done is True

    _, _, _, backend, engine = _make_engine()
    task = engine.add_task(
        "Préparer TD",
        estimated_minutes=30,
        subtasks=[p.to_dict() for p in parsed[:3]],
        start_now=True,
    )
    lbl = format_tray_label(
        {"mode": "idle", "label": ""},
        engine.get_status(),
        features={"subtasks_tunnel": True},
    )
    assert "1/3" in lbl and len(lbl) <= MAX_TRAY_LABEL_LEN

    ok1, _, done1 = engine.complete_current_step(task.id)
    assert ok1 and not done1
    assert get_current_subtask(task)[0] == 2
    engine.complete_current_step(task.id)
    ok3, _, done3 = engine.complete_current_step(task.id)
    assert ok3 and done3
    assert task.status == "active"  # ne ferme jamais silencieusement
    assert "All steps" in backend.notifications[-1][0]


def test_ignition_5min_preserves_estimate_and_auto_continues_silently():
    _, now_ref, mono_ref, backend, engine = _make_engine()
    task = engine.add_task("Dossier difficile", estimated_minutes=30, start_now=True, ignition=True)
    assert task.ignition_active is True
    assert task.estimated_minutes == 30

    lbl = format_tray_label({"mode": "idle", "label": ""}, engine.get_status())
    assert lbl.startswith("🚀") and len(lbl) <= MAX_TRAY_LABEL_LEN

    # À T=5 min -> notif calme, pas d'overtime
    _advance(engine, now_ref, mono_ref, 5 * 60)
    assert task.ignition_t0_notified is True
    assert task.status == "active"
    assert task.estimated_minutes == 30
    assert abs(task.budget_remaining_seconds - 25 * 60) < 1.0
    assert any("5 min spent" in n[0] for n in backend.notifications)

    # Après 60 s de grâce -> bascule silencieuse vers le budget normal
    _advance(engine, now_ref, mono_ref, 60)
    assert task.ignition_active is False
    assert task.status == "active"


def test_urgent_interrupt_preview_and_evening_recap():
    tz, now_ref, mono_ref, backend, engine = _make_engine(datetime(2026, 12, 28, 17, 0, tzinfo=ZoneInfo("Europe/Paris")))
    engine.config.features.evening_recap = True
    eve = CalendarEvent("eve", "Coupure soir", datetime(2026, 12, 28, 18, 0, tzinfo=tz), datetime(2026, 12, 28, 21, 0, tzinfo=tz))
    engine.set_calendar_context(coupure_events=[eve])

    t_a = engine.add_task("Focus A", profile="focus", estimated_minutes=40, start_now=True)
    engine.add_task("Report B", profile="reportable", estimated_minutes=30)

    prev = engine.preview_urgent_insertion(20)
    assert prev["fits_in_buffer"] is False
    assert "Report B" in prev["pushed_tasks"]

    urg = engine.insert_urgent_task("Panne", minutes=20, note_for_active="Milieu section 2")
    assert t_a.status == "paused"
    assert engine.state.interrupted_task_id == t_a.id
    assert urg.profile == "urgent" and urg.status == "active"
    assert backend.resume_notes == [("Focus A", "Milieu section 2")]

    # Notification bilan du soir à T-6 (17:54) uniquement >= 16h00
    now_ref["dt"] = datetime(2026, 12, 28, 17, 54, tzinfo=tz)
    mono_ref["t"] += 10
    engine.tick()
    assert engine.state.evening_recap_notified is True
    assert any("Evening micro-recap" in n[0] for n in backend.notifications)

    # Report 1-clic idempotent
    n1, _ = engine.defer_all_remaining_to_tomorrow()
    n2, _ = engine.defer_all_remaining_to_tomorrow()
    assert n1 == 3 and n2 == 0
    assert len(engine.state.carry_over) == 3


def test_defer_and_rollover_no_double_deferred_days():
    from adhdesktop.reservoir import ReservoirEngine

    tz = ZoneInfo("Europe/Paris")
    now_ref = {"dt": datetime(2026, 12, 28, 10, 0, tzinfo=tz)}
    mono_ref = {"t": 0.0}
    cfg = Config()
    reservoir = ReservoirEngine(cfg, wall_clock=lambda: now_ref["dt"])
    rt1 = reservoir.add_task("Task 1")
    rt2 = reservoir.add_task("Task 2")

    engine = DayPlanEngine(
        config=cfg,
        backend=FakeDayBackend(),
        wall_clock=lambda: now_ref["dt"],
        monotonic_clock=lambda: mono_ref["t"],
        on_task_sync=lambda **kw: reservoir.sync_from_day_plan(**kw, now=now_ref["dt"]),
    )
    t1 = engine.add_task("Task 1", source_task_id=rt1.id)
    engine.add_task("Task 2", source_task_id=rt2.id)

    engine.defer_task(t1.id)
    engine.defer_all_remaining_to_tomorrow()
    assert reservoir.get_task(rt1.id).deferred_days == 1
    assert reservoir.get_task(rt2.id).deferred_days == 1

    # Midnight rollover must NOT increment deferred_days a second time
    now_ref["dt"] = datetime(2026, 12, 29, 8, 30, tzinfo=tz)
    mono_ref["t"] += 10.0
    engine.tick()
    assert reservoir.get_task(rt1.id).deferred_days == 1
    assert reservoir.get_task(rt2.id).deferred_days == 1


def test_start_task_clears_free_day_and_timer_ticks():
    _, now_ref, mono_ref, _, engine = _make_engine()
    engine.set_free_day(True)
    task = engine.add_task("Quick focus", estimated_minutes=10, start_now=True)
    assert engine.state.free_day is False
    before = task.budget_remaining_seconds
    _advance(engine, now_ref, mono_ref, 60.0)
    assert task.budget_remaining_seconds < before
