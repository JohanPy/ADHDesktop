"""Simulateur rapide rejouant T-20 (rampe + média), T-5, T=0, anti-rechute, Snooze, Mode Film et coupure rapide."""

from __future__ import annotations

from datetime import datetime, timedelta
import os
from pathlib import Path
import tempfile
import time

from adhdesktop.actions import DryRunActions
from adhdesktop.calendar_sync import CalendarEvent
from adhdesktop.config import Config, FeaturesConfig, ReservoirConfig
from adhdesktop.day_plan import DayPlanEngine, parse_subtasks_text
from adhdesktop.discovery import DiscoveryEngine
from adhdesktop.notes_bridge import clear_inbox, export_overview, scan_inbox
from adhdesktop.reservoir import ReservoirEngine
from adhdesktop.scheduler import CoupureScheduler
from adhdesktop.time_log import TimeLogStore
from adhdesktop.tray import format_tray_label


def run_simulation(fast: bool = False, send_notifications: bool = False) -> bool:
    pause = 0.05 if fast else 0.8
    tz = datetime.now().astimezone().tzinfo
    base = datetime(2026, 12, 24, 18, 0, tzinfo=tz)

    evt_evening = CalendarEvent(
        uid="sim-soir",
        summary="Coupure du soir",
        start=base + timedelta(hours=1),  # 19:00
        end=base + timedelta(hours=3),    # 21:00
    )
    evt_night = CalendarEvent(
        uid="sim-nuit",
        summary="Coupure de nuit",
        start=base + timedelta(hours=4),  # 22:00
        end=base + timedelta(hours=12),   # 06:00
    )

    cfg = Config(warm_filter_enabled=True, warm_filter_ramp_minutes=5, media_detection_enabled=True)
    backend = DryRunActions(send_notifications=send_notifications, simulated_media="média en lecture (firefox)")
    sched = CoupureScheduler(cfg, backend)
    sched.set_events([evt_evening, evt_night], base)

    def step(label: str, offset_min: int, fn=None) -> dict:
        now = base + timedelta(minutes=offset_min)
        print(f"\n[{now.strftime('%H:%M')}] {label}")
        if fn:
            res = fn(now)
            if res is not None:
                print(f"  -> {res}")
        st = sched.tick(now)
        pct = int(round(st.get("warm_filter_intensity", 0.0) * 100))
        print(f"  Tray : {st['label'] or '(discret)'} | Warm={pct}% | {st['summary_line']}")
        if pause:
            time.sleep(pause)
        return st

    print("=== ADHDesktop break-scheduler simulation (no real lock) ===")
    step("1. État normal (T-60 min)", 0)
    st_pre = step("2. Pré-atterrissage (T-20 min, début rampe + détection média)", 40)
    step("3. Milieu de rampe filtre chaud (T-17 min)", 43)
    st_full = step("4. Fin de rampe filtre chaud (T-15 min)", 45)
    step("5. Atterrissage + parking (T-5 min)", 55)
    step("6. Coupure (T=0)", 60)
    step(
        "7. Déverrouillage pendant coupure -> anti-rechute +3 min",
        65,
        lambda n: f"anti-rechute programmée={sched.on_screen_unlocked(n)}",
    )
    step("8. Reverrouillage 3 min plus tard", 68)
    step("9. Snooze (+15 min) sur le créneau actif", 70, lambda n: sched.snooze(15, n)[1])
    step("10. Fin du Snooze -> reverrouillage", 85)
    step("11. Activation du Mode Film sur le créneau en cours", 90, lambda n: sched.activate_film_mode(n)[1])
    step("12. Déverrouillage en Mode Film (ne doit PAS reverrouiller)", 95, lambda n: f"anti-rechute={sched.on_screen_unlocked(n)}")
    st_next = step("13. Après fin du créneau (21:05) -> réarmement auto pour la nuit", 185)
    st_night = step("14. Coupure de nuit T-20 (21:40) -> bien réarmée !", 220)
    st_quick = step(
        "15. Coupure rapide locale (+10 min)",
        225,
        lambda n: sched.add_quick_cutoff(in_minutes=10, duration_minutes=20, now=n)[1],
    )

    ok = (
        0.0 < st_pre["warm_filter_intensity"] < st_full["warm_filter_intensity"] == 1.0
        and (not st_next["film_active"])
        and st_night["warm_filter_active"]
        and any(str(e["uid"]).startswith("local-") for e in st_quick["events"])
    )
    print("\n=== Résultat simulation :", "OK ✓" if ok else "ÉCHEC ✗", "===")
    return ok


def run_day_plan_simulation(fast: bool = False, send_notifications: bool = False) -> bool:
    """Rejoue un cycle complet V1.2 (budget, 3 profils, tampon, AFK, Coupure, rollover) sans effet système."""
    pause = 0.03 if fast else 0.6
    tz = datetime.now().astimezone().tzinfo
    now_ref = {"dt": datetime(2026, 12, 28, 14, 0, tzinfo=tz)}
    mono_ref = {"t": 0.0}

    def advance(seconds: float) -> None:
        step_sec = 30.0
        rem = seconds
        while rem > 0:
            d = min(step_sec, rem)
            mono_ref["t"] += d
            now_ref["dt"] += timedelta(seconds=d)
            engine.tick()
            rem -= d

    cfg = Config()
    backend = DryRunActions(send_notifications=send_notifications)
    engine = DayPlanEngine(
        config=cfg,
        backend=backend,
        wall_clock=lambda: now_ref["dt"],
        monotonic_clock=lambda: mono_ref["t"],
    )
    coupure_eve = CalendarEvent(
        "sim-soir",
        "Coupure soir",
        datetime(2026, 12, 28, 18, 0, tzinfo=tz),
        datetime(2026, 12, 28, 21, 0, tzinfo=tz),
    )
    busy_mtg = CalendarEvent(
        "sim-mtg",
        "Réunion labo",
        datetime(2026, 12, 28, 15, 0, tzinfo=tz),
        datetime(2026, 12, 28, 16, 0, tzinfo=tz),
    )
    busy_allday = CalendarEvent(
        "sim-colloque",
        "Colloque",
        datetime(2026, 12, 28, 0, 0, tzinfo=tz),
        datetime(2026, 12, 29, 0, 0, tzinfo=tz),
        is_all_day=True,
    )
    engine.set_calendar_context(
        coupure_events=[coupure_eve],
        busy_timed_events=[busy_mtg],
        busy_all_day_events=[busy_allday],
    )

    print("=== Simulation Phase 1 (V1.2) — Copilote de journée TDAH ===")
    st = engine.tick()
    print(f"\n[14:00] Budget initial : libre net={st['budget']['net_free_minutes']}m, conseillé={st['budget']['recommended_minutes']}m")
    if pause:
        time.sleep(pause)

    t1 = engine.add_task("Review project specs", profile="focus", estimated_minutes=20, context_name="Work", resource_uri="https://example.org/specs", start_now=True)
    t2 = engine.add_task("Write meeting notes", profile="reportable", estimated_minutes=15, context_name="Admin")
    engine.add_task("Urgent admin fix", profile="urgent", estimated_minutes=160, context_name="Admin")
    st_ov = engine.get_status()
    t2_after = next(t for t in st_ov["tasks"] if t["id"] == t2.id)
    print(f"  Projection overflow : {t2.title} -> {t2_after['projected_overflow']}")
    print(f"  Tray label : '{format_tray_label({'mode': 'countdown', 'label': '⏳ 4h00'}, st_ov)}'")

    print("\n[14:00 -> 14:20] Déroulement T-5 et T=0 sur profil focus :")
    advance(20 * 60)
    st_ot = engine.get_status()
    print(f"  État tâche 1 : {st_ot['active_task']['status']} (tray='{format_tray_label({'mode': 'idle', 'label': ''}, st_ot)}')")

    print("\n[14:20] Prolongation +10 min et relance sur focus :")
    engine.extend_active_task(10)
    engine.extend_active_task(10)
    print(f"  snooze_count={engine.get_active_task().snooze_count}")

    print("\n[14:21] Sas -> Tampon 3 min vers tâche 2 (reportable) :")
    engine.start_buffer(t2.id, from_task_id=t1.id, from_action="done", resume_note="Tout corrigé jusqu'au groupe B.")
    advance(3 * 60)
    print(f"  Tâche active après tampon : {engine.get_active_task().title}")

    print("\n[14:24 -> 14:40] Début tâche 2 -> sursis unique +5 min (reportable) :")
    advance(15 * 60)
    ok_grace, msg_grace = engine.extend_active_task(5)
    ok_grace2, _ = engine.extend_active_task(5)
    print(f"  Sursis 1: {ok_grace} ({msg_grace}) | Sursis 2 refusé: {not ok_grace2}")

    print("\n[14:45] Pause sur Coupure puis tentative de reprise sous Mode Film :")
    engine.tick(coupure_active=True, film_active=False)
    paused_ok = engine.get_active_task() is None and engine.state.pause_reason == "coupure"
    engine.tick(coupure_active=False, film_active=True)
    film_stays_paused = engine.get_active_task() is None

    print("\n[Lendemain 08:30] Rollover de date -> carry_over :")
    now_ref["dt"] = datetime(2026, 12, 29, 8, 30, tzinfo=tz)
    mono_ref["t"] += 10
    st_next = engine.tick()
    print(f"  carry_over={len(st_next['carry_over'])} tâche(s), tasks={len(st_next['tasks'])}")

    ok = (
        t2_after["projected_overflow"] is True
        and ok_grace
        and (not ok_grace2)
        and paused_ok
        and film_stays_paused
        and len(st_next["carry_over"]) >= 1
    )
    print("\n=== Résultat simulation V1.2 :", "OK ✓" if ok else "ÉCHEC ✗", "===")
    return ok


def run_phase2_simulation(fast: bool = False, send_notifications: bool = False) -> bool:
    """Rejoue le cycle complet Phase 2 (inbox, tri, suggestions, multi-session, récurrence, export, découverte)."""
    pause = 0.02 if fast else 0.4
    tz = datetime.now().astimezone().tzinfo
    now_ref = {"dt": datetime(2026, 12, 28, 9, 0, tzinfo=tz)}
    mono_ref = {"t": 0.0}

    with tempfile.TemporaryDirectory(prefix="coupure-sim-p2-") as tmp:
        notes_dir = os.path.join(tmp, "Notes", "Taches")
        os.makedirs(notes_dir, exist_ok=True)
        cfg = Config(
            features=FeaturesConfig(
                reservoir=True,
                notes_bridge=True,
                templates_recurrences=True,
                routines_bar=True,
                guided_discovery=True,
            ),
            reservoir=ReservoirConfig(notes_dir=notes_dir, inbox_min_age_seconds=60),
        )
        inbox_path = os.path.join(notes_dir, cfg.reservoir.inbox_filename)
        with open(inbox_path, "w", encoding="utf-8") as fh:
            fh.write("# Inbox\n- Corriger l'examen BDD #cours 2h+\n- Relancer service RH #edt 15m\n")
        old_mtime = time.time() - 120
        os.utime(inbox_path, (old_mtime, old_mtime))

        reservoir = ReservoirEngine(cfg, wall_clock=lambda: now_ref["dt"])
        dp = DayPlanEngine(
            cfg,
            DryRunActions(send_notifications=send_notifications),
            wall_clock=lambda: now_ref["dt"],
            monotonic_clock=lambda: mono_ref["t"],
            on_task_sync=lambda **kw: reservoir.sync_from_day_plan(**kw, now=now_ref["dt"]),
        )
        disc = DiscoveryEngine(wall_clock=lambda: now_ref["dt"])

        print("=== Simulation Phase 2 (V1.3) — Réservoir, Notes & Découverte ===")
        scan = scan_inbox(cfg, reservoir, now_ts=time.time())
        print(f"1. Import inbox-tasks.md: {scan['imported_count']} task(s) imported")

        inbox_tasks = [t for t in reservoir.state.tasks if t.status == "inbox"]
        exam = next(t for t in inbox_tasks if "examen" in t.title.lower())
        reservoir.promote_inbox_task(exam.id, first_subtask="Ouvrir le barème")
        print(f"2. Tri : '{exam.title}' -> thème={exam.theme}, bucket={exam.estimated_bucket}")

        sugg = reservoir.get_suggestions(now=now_ref["dt"])
        print(f"3. Suggestions : {len(sugg['suggestions'])} proposée(s)")
        block_min = reservoir.pick_block_minutes(exam)
        t_day = dp.add_task(
            title=exam.title,
            profile="focus",
            estimated_minutes=block_min,
            source_task_id=exam.id,
            is_multisession=True,
            start_now=True,
        )
        mono_ref["t"] += 45.0
        dp.tick()
        dp.finish_multisession_block(t_day.id, resume_note="Barème fini, reste exercice 2")
        exam_after = reservoir.get_task(exam.id)
        print(
            f"4. Multi-session bloc fini : status={exam_after.status}, "
            f"deferred_days={exam_after.deferred_days}, actual={exam_after.total_actual_seconds}s"
        )

        spawned = reservoir.spawn_due_recurrences(now_ref["dt"])
        laundry = next(t for t in reservoir.state.tasks if t.recurrence_id == "rec-laundry")
        reservoir.mark_done(laundry.id, now_ref["dt"])
        laundry_rule = next(r for r in reservoir.state.recurrences if r.id == "rec-laundry")
        print(f"5. Recurrences: {len(spawned)} created, next Laundry={laundry_rule.next_spawn_date}")

        wrote1, ov_path = export_overview(cfg, dp.get_status(), reservoir.state, now_ref["dt"])
        wrote2, _ = export_overview(cfg, dp.get_status(), reservoir.state, now_ref["dt"] + timedelta(minutes=5))
        print(f"6. Export tasks-overview.md: 1st={wrote1}, 2nd (idempotent)={wrote2}")

        ok_clear, clear_msg = clear_inbox(cfg, reservoir, now_ts=time.time())
        print(f"7. Clear inbox : ok={ok_clear} ({clear_msg})")

        # Découverte guidée (exemple : flags à False)
        disc_feats = FeaturesConfig()
        disc.complete_welcome(datetime(2026, 12, 26, 9, 0, tzinfo=tz))
        disc.record_active_day(datetime(2026, 12, 26, 9, 0, tzinfo=tz))
        disc.record_active_day(datetime(2026, 12, 27, 9, 0, tzinfo=tz))
        offer = disc.get_next_offer(disc_feats, now=now_ref["dt"])
        print(f"8. Découverte guidée : offre='{offer.feature_key if offer else None}'")

        if pause:
            time.sleep(pause)

        ok = (
            scan["imported_count"] == 2
            and exam_after.status == "in_progress"
            and exam_after.deferred_days == 0
            and exam_after.total_actual_seconds == 45
            and laundry_rule.next_spawn_date is not None
            and wrote1 is True
            and wrote2 is False
            and ok_clear is True
            and offer is not None
            and offer.feature_key == "ignition_5min"
            and ov_path is not None
        )
        print("\n=== Résultat simulation Phase 2 :", "OK ✓" if ok else "ÉCHEC ✗", "===")
        return ok


def run_phase3_simulation(fast: bool = False, send_notifications: bool = False) -> bool:
    """Rejoue un cycle complet Phase 3 (amorçage 5m, tunnel étapes, imprévu urgent, calibration, bilan)."""
    pause = 0.02 if fast else 0.4
    tz = datetime.now().astimezone().tzinfo
    now_ref = {"dt": datetime(2026, 12, 28, 16, 30, tzinfo=tz)}
    mono_ref = {"t": 0.0}

    def advance(seconds: float) -> None:
        rem = seconds
        while rem > 0:
            d = min(30.0, rem)
            mono_ref["t"] += d
            now_ref["dt"] += timedelta(seconds=d)
            dp.tick()
            rem -= d

    with tempfile.TemporaryDirectory(prefix="coupure-sim-p3-") as tmp:
        log_path = Path(tmp) / "time_log.jsonl"
        store = TimeLogStore(path=log_path, wall_clock=lambda: now_ref["dt"])
        cfg = Config(
            features=FeaturesConfig(
                reservoir=True,
                ignition_5min=True,
                subtasks_tunnel=True,
                quick_capture=True,
                evening_recap=True,
                time_calibration=True,
                guided_discovery=True,
            )
        )
        res = ReservoirEngine(cfg, wall_clock=lambda: now_ref["dt"])
        backend = DryRunActions(send_notifications=send_notifications)
        dp = DayPlanEngine(
            cfg,
            backend,
            wall_clock=lambda: now_ref["dt"],
            monotonic_clock=lambda: mono_ref["t"],
            on_task_sync=lambda **kw: res.sync_from_day_plan(**kw, now=now_ref["dt"]),
            on_task_completed_log=lambda t: store.record_completion(
                log_key=t.source_task_id or t.id,
                title=t.title,
                category=t.theme or t.context_name,
                profile=t.profile,
                estimated_minutes=t.estimated_minutes,
                actual_minutes=t.actual_seconds / 60.0,
                is_quick_timer=t.is_quick_timer,
                is_routine=t.is_routine,
                now=now_ref["dt"],
            ),
        )
        eve = CalendarEvent(
            "eve",
            "Coupure soir",
            datetime(2026, 12, 28, 17, 30, tzinfo=tz),
            datetime(2026, 12, 28, 21, 0, tzinfo=tz),
        )
        dp.set_calendar_context(coupure_events=[eve])

        print("=== Simulation Phase 3 (V1.4) — Tunnel, 5 min, Urgent, Calibration, Bilan ===")
        steps = [s.to_dict() for s in parse_subtasks_text("1. Lister notions\n2. Écrire plan\n3. Tester exo")]
        task_a = dp.add_task(
            "Préparer TD SQL",
            profile="focus",
            estimated_minutes=30,
            context_name="Work",
            subtasks=steps,
            start_now=True,
            ignition=True,
        )
        dp.add_task("Tri mails", profile="reportable", estimated_minutes=30)

        lbl_ign = format_tray_label({"mode": "idle", "label": ""}, dp.get_status(), features={"subtasks_tunnel": True})
        print(f"1. Amorçage 5 min démarré : tray='{lbl_ign}'")
        advance(5 * 60 + 60)  # 5m amorçage + 60s grâce -> bascule silencieuse
        ign_continued = (not task_a.ignition_active) and (task_a.status == "active")
        print(f"2. Bascule silencieuse après grâce : ok={ign_continued}, status={task_a.status}")

        dp.complete_current_step(task_a.id)
        dp.complete_current_step(task_a.id)
        _, msg_last, all_done = dp.complete_current_step(task_a.id)
        print(f"3. Sous-tâches cochées [1/3..3/3] : all_done={all_done} ({msg_last})")

        prev = dp.preview_urgent_insertion(30)
        print(f"4. Aperçu imprévu urgent (+30m) : {prev['summary']}")
        urg = dp.insert_urgent_task("Panne salle B12", minutes=15, note_for_active="Prêt à relire")
        interrupted_ok = dp.state.interrupted_task_id == task_a.id
        dp.complete_task(urg.id)
        dp.resume_paused_task(task_a.id)
        advance(10 * 60)
        dp.complete_task(task_a.id)

        # Add 2 more Work samples to trigger neutral calibration
        store.record_completion("c2", "Work block 2", "Work", "focus", 30, 40, now=now_ref["dt"])
        store.record_completion("c3", "Work block 3", "Work", "focus", 30, 50, now=now_ref["dt"])
        hint = store.get_calibration("Work", 30)
        print(f"5. Neutral calibration: {hint.format_neutral('Work') if hint else 'None'}")

        # Déclenchement notification bilan du soir à T-6 (17:24)
        now_ref["dt"] = datetime(2026, 12, 28, 17, 24, tzinfo=tz)
        mono_ref["t"] += 10
        dp.tick()
        deferred_n, defer_msg = dp.defer_all_remaining_to_tomorrow()
        print(f"6. Bilan du soir : notif={dp.state.evening_recap_notified}, report={deferred_n} ({defer_msg})")

        if pause:
            time.sleep(pause)

        ok = (
            ign_continued
            and all_done
            and interrupted_ok
            and hint is not None
            and dp.state.evening_recap_notified is True
            and deferred_n == 1
        )
        print("\n=== Résultat simulation Phase 3 :", "OK ✓" if ok else "ÉCHEC ✗", "===")
        return ok
