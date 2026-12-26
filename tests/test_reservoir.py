"""Tests unitaires du Réservoir, Modèles, Récurrences singleton et synchro DayPlan."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from adhdesktop.actions import DryRunActions
from adhdesktop.config import Config
from adhdesktop.day_plan import DayPlanEngine
from adhdesktop.reservoir import ReservoirEngine, load_reservoir


def test_defaults_seeded_templates_and_persistence(tmp_path):
    path = tmp_path / "tasks.json"
    eng = ReservoirEngine(Config(), state_path=path)
    assert len(eng.state.templates) == 4
    assert len(eng.state.recurrences) == 3

    created = eng.create_task_from_template("tpl-deep-work", custom_title="Database Design")
    assert created is not None
    assert created.theme == "Projects"
    assert created.energy == "high"
    assert len(created.next_subtasks) == 3

    reloaded = load_reservoir(path)
    assert any(t.title == "Database Design" for t in reloaded.tasks)


def test_suggestions_filtering_priority_and_stalled_section():
    tz = ZoneInfo("Europe/Paris")
    now = datetime(2026, 12, 28, 9, 0, tzinfo=tz)  # Lundi
    eng = ReservoirEngine(Config(), wall_clock=lambda: now)

    t_dormant = eng.add_task("Dormante", theme="Cours", not_before="2027-01-10")
    t_wait_future = eng.add_task("Attente future", theme="EDT")
    eng.set_waiting(t_wait_future.id, "RH", followup_date="2027-01-05")
    t_wait_due = eng.add_task("Attente relance", theme="EDT")
    eng.set_waiting(t_wait_due.id, "Scolarité", followup_date="2026-12-28")
    t_due = eng.add_task("Échéance demain", theme="Cours", due_date="2026-12-29")
    t_target = eng.add_task("Cible proche", theme="Recherche", target_date="2026-12-30")
    t_dom = eng.add_task("Vacuum living room", theme="Home", energy="low")
    t_stalled = eng.add_task("Stalled task", theme="Admin")
    t_stalled.deferred_days = 3

    res = eng.get_suggestions(now=now)
    ids = [item["task"].id for item in res["suggestions"]]
    assert t_dormant.id not in ids
    assert t_wait_future.id not in ids
    assert t_stalled.id not in ids
    assert res["stalled_tasks"] == [t_stalled]

    # Ordre de priorité : échéance <= +2j > waiting dû > target <= +3j > autres
    assert ids[0] == t_due.id
    assert res["suggestions"][0]["recommended_profile"] == "urgent"
    assert ids[1] == t_wait_due.id
    assert "🔔 Follow-up" in res["suggestions"][1]["badges"]
    assert ids[2] == t_target.id

    # Filtre domestique
    dom = eng.get_suggestions(now=now, nature="domestic")
    assert [item["task"].id for item in dom["suggestions"]] == [t_dom.id]

    # Sortir la tâche bloquée par micro-étape remet deferred_days à 0
    eng.unstall_with_microstep(t_stalled.id, "Ouvrir le brouillon")
    assert t_stalled.deferred_days == 0
    assert t_stalled.next_subtasks[0] == "Ouvrir le brouillon"


def test_recurrences_singleton_after_completion_and_calendar_days():
    tz = ZoneInfo("Europe/Paris")
    now_ref = {"dt": datetime(2026, 12, 28, 9, 0, tzinfo=tz)}  # Lundi
    eng = ReservoirEngine(Config(), wall_clock=lambda: now_ref["dt"])

    # Premier spawn : Lessive, Courses, Tri mails hebdo (lundi)
    s1 = eng.spawn_due_recurrences(now_ref["dt"])
    assert len(s1) == 3

    # Deuxième appel le même jour ou 10 jours plus tard : ZERO doublon (singleton!)
    now_ref["dt"] = datetime(2027, 1, 7, 9, 0, tzinfo=tz)
    s2 = eng.spawn_due_recurrences(now_ref["dt"])
    assert s2 == []

    # Completing Laundry sets next_spawn_date = today + 4 days (no overdue pileup)
    laundry = next(t for t in eng.state.tasks if t.recurrence_id == "rec-laundry")
    eng.mark_done(laundry.id, now_ref["dt"])
    rule = next(r for r in eng.state.recurrences if r.id == "rec-laundry")
    assert rule.next_spawn_date == "2027-01-11"

    # Before 2027-01-11 -> not respawned; starting on 11 -> respawned
    now_ref["dt"] = datetime(2027, 1, 10, 9, 0, tzinfo=tz)
    assert eng.spawn_due_recurrences(now_ref["dt"]) == []
    now_ref["dt"] = datetime(2027, 1, 11, 9, 0, tzinfo=tz)
    s3 = eng.spawn_due_recurrences(now_ref["dt"])
    assert len(s3) == 1 and s3[0].recurrence_id == "rec-laundry"


def test_day_plan_reservoir_sync_delta_and_multisession_no_deferred_bump():
    tz = ZoneInfo("Europe/Paris")
    now_ref = {"dt": datetime(2026, 12, 28, 14, 0, tzinfo=tz)}
    mono_ref = {"t": 0.0}
    res = ReservoirEngine(Config(), wall_clock=lambda: now_ref["dt"])
    big = res.add_task("Écrire article", theme="Recherche", estimated_bucket="2h+")
    assert res.pick_block_minutes(big) == 45

    dp = DayPlanEngine(
        Config(),
        DryRunActions(),
        wall_clock=lambda: now_ref["dt"],
        monotonic_clock=lambda: mono_ref["t"],
        on_task_sync=lambda **kw: res.sync_from_day_plan(**kw, now=now_ref["dt"]),
    )
    t_day = dp.add_task(
        title=big.title,
        estimated_minutes=res.pick_block_minutes(big),
        source_task_id=big.id,
        is_multisession=True,
        start_now=True,
    )
    mono_ref["t"] += 30.0
    dp.tick()
    dp.finish_multisession_block(t_day.id, resume_note="Intro bouclée")
    assert big.status == "in_progress"
    assert big.deferred_days == 0  # bloc fini != report !
    assert big.total_actual_seconds == 30
    assert big.resume_note == "Intro bouclée"

    # Deuxième synchro sur la même tâche sans temps supplémentaire -> zéro double comptage
    res.sync_from_day_plan(big.id, t_day.actual_seconds, t_day.synced_actual_seconds, "later")
    assert big.total_actual_seconds == 30

    # Rollover minuit d'une tâche non finie -> incrémente deferred_days
    t_day2 = dp.add_task(title=big.title, estimated_minutes=45, source_task_id=big.id)
    assert t_day2.status == "pending"
    now_ref["dt"] = datetime(2026, 12, 29, 8, 30, tzinfo=tz)
    mono_ref["t"] += 10.0
    dp.tick()
    assert big.deferred_days == 1


def test_subtasks_bidirectional_sync_multisession():
    tz = ZoneInfo("Europe/Paris")
    now_ref = {"dt": datetime(2026, 12, 28, 14, 0, tzinfo=tz)}
    mono_ref = {"t": 0.0}
    res = ReservoirEngine(Config(), wall_clock=lambda: now_ref["dt"])
    task = res.add_task(
        "Projet article",
        theme="Recherche",
        estimated_bucket="2h+",
        next_subtasks=["Intro", "Méthode", "Résultats"],
    )
    dp = DayPlanEngine(
        Config(),
        DryRunActions(),
        wall_clock=lambda: now_ref["dt"],
        monotonic_clock=lambda: mono_ref["t"],
        on_task_sync=lambda **kw: res.sync_from_day_plan(**kw, now=now_ref["dt"]),
    )
    t_day = dp.add_task(
        title=task.title,
        estimated_minutes=45,
        source_task_id=task.id,
        subtasks=list(task.next_subtasks),
        is_multisession=True,
        start_now=True,
    )
    dp.complete_current_step(t_day.id)
    assert task.next_subtasks == ["Méthode", "Résultats"]

    dp.finish_multisession_block(t_day.id, resume_note="Intro finie")
    assert task.status == "in_progress"
    assert task.next_subtasks == ["Méthode", "Résultats"]
