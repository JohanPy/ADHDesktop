"""Command-line interface `adhdesktop` (alias: `adhdesk`)."""

from __future__ import annotations

import argparse
import json
import sys

from adhdesktop.config import (
    DEFAULT_CACHE_DIR,
    DEFAULT_CONFIG_DIR,
    DEFAULT_CONFIG_PATH,
    DEFAULT_DATA_DIR,
    DISCOVERY_STATE_PATH,
    TIME_LOG_PATH,
    ensure_default_config,
    load_config,
    migrate_legacy_paths,
    reset_discovery_only,
    reset_full_with_backup,
    save_config,
    server_url_from_caldav,
)
from adhdesktop.i18n import _, set_language
from adhdesktop.ipc import send_command
from adhdesktop.nextcloud_auth import (
    LoginFlowError,
    open_in_browser,
    poll_login_flow,
    start_login_flow,
)
from adhdesktop.simulator import (
    run_day_plan_simulation,
    run_phase2_simulation,
    run_phase3_simulation,
    run_simulation,
)
from adhdesktop.time_log import TimeLogStore


def _cmd_status(args: argparse.Namespace) -> int:
    resp = send_command("status")
    if args.json:
        print(json.dumps(resp.get("status", resp), ensure_ascii=False, indent=2))
        return 0 if resp.get("ok") else 1
    st = resp["status"]
    print(st["summary_line"])
    if st.get("label"):
        print(_("Label: {label}").format(label=st["label"]))
    print(_("Warm filter: {state}").format(state=_("active") if st.get("warm_filter_active") else _("inactive")))
    if st.get("warm_filter_active"):
        pct = int(round(st.get("warm_filter_intensity", 1.0) * 100))
        print(_("Filter intensity: {pct}%").format(pct=pct))
    print(_("Cached events: {n}").format(n=st.get("events_count", 0)))
    if st.get("last_sync"):
        print(_("Last sync: {ts}").format(ts=st["last_sync"]))
    if st.get("last_sync_error"):
        print(_("⚠ Offline / sync error (48h cache active): {error}").format(error=st["last_sync_error"]))
    if not st.get("configured", True):
        print(_("Local mode — Nextcloud Calendar optional (`adhdesktop login` or Preferences)."))

    dp = st.get("day_plan")
    if isinstance(dp, dict):
        active = dp.get("active_task")
        budget = dp.get("budget", {})
        if active is not None:
            if active.get("status") == "overtime":
                over_m = max(1, int(active.get("overtime_seconds", 0) // 60))
                print(
                    _("Active task: {title} ({profile}, ⏰ +{m}m)").format(
                        title=active["title"], profile=active.get("profile"), m=over_m
                    )
                )
            else:
                rem_m = max(1, int((active.get("budget_remaining_seconds", 0) + 59) // 60))
                print(
                    _("Active task: {title} ({profile}, {m}m left)").format(
                        title=active["title"], profile=active.get("profile"), m=rem_m
                    )
                )
        elif dp.get("buffer_active"):
            rem_s = int(dp.get("buffer_remaining_seconds", 0))
            nxt = (dp.get("buffer_next_task") or {}).get("title", _("next"))
            print(_("Buffer active: {s}s before '{nxt}'").format(s=rem_s, nxt=nxt))
        free_tag = _(" [🔋 Free day]") if dp.get("free_day") else ""
        iso = _("ON") if dp.get("isolation_enabled", True) else _("OFF")
        print(
            _("Day Plan ({date}): {n} task(s), net free {free} min, isolation={iso}{tag}").format(
                date=dp.get("plan_date", ""),
                n=len(dp.get("tasks", [])),
                free=budget.get("net_free_minutes", 0),
                iso=iso,
                tag=free_tag,
            )
        )
        if dp.get("busy_sync_error"):
            print(_("⚠ Secondary calendar: {error}").format(error=dp["busy_sync_error"]))
    return 0


def _cmd_login(_: argparse.Namespace) -> int:
    ensure_default_config(DEFAULT_CONFIG_PATH)
    cfg = load_config(DEFAULT_CONFIG_PATH)
    server = server_url_from_caldav(cfg.caldav_url)
    if not server:
        print(
            _("No valid CalDAV URL configured in {path}. Set it in Preferences first.").format(
                path=DEFAULT_CONFIG_PATH
            ),
            file=sys.stderr,
        )
        return 1

    print(_("Opening Nextcloud browser login on {server}…").format(server=server))
    try:
        session = start_login_flow(server)
        opened = open_in_browser(session.login_url)
        if not opened:
            print(_("Open this URL manually: {url}").format(url=session.login_url))
        print(_("Waiting for approval in your browser (Ctrl+C to cancel)…"))
        creds = poll_login_flow(session)
    except LoginFlowError as exc:
        print(_("Error: {error}").format(error=exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n" + _("Canceled."))
        return 130

    cfg.username = creds.login_name
    cfg.app_password = creds.app_password
    save_config(cfg, DEFAULT_CONFIG_PATH)
    print(_("✓ Connected as {user}. Config saved (mode 600).").format(user=creds.login_name))

    try:
        send_command("reload_config")
        send_command("sync")
        print(_("✓ Daemon reloaded and sync triggered."))
    except ConnectionError:
        print(_("Note: daemon is not running yet."))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="adhdesktop",
        description=_("Control ADHDesktop (status, snooze, Film Mode, day plan, sync, simulation)"),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help=_("Show current status"))
    p_status.add_argument("--json", action="store_true", help=_("JSON output"))

    p_snooze = sub.add_parser("snooze", help=_("Snooze the active or upcoming break"))
    p_snooze.add_argument("minutes", nargs="?", type=int, default=15, help=_("Minutes (default: 15)"))

    p_film = sub.add_parser("film", help=_("Enable (or cancel) Film Mode for the current break"))
    p_film.add_argument("--cancel", action="store_true", help=_("Cancel Film Mode and re-arm"))

    p_quick = sub.add_parser("quick", help=_("Schedule a local quick break without editing Nextcloud"))
    p_quick.add_argument("minutes", nargs="?", type=int, default=20, help=_("Minutes from now (default: 20)"))
    p_quick.add_argument("--duration", type=int, default=30, help=_("Break duration in minutes (default: 30)"))

    sub.add_parser("plan", help=_("Open the Day Plan window"))
    sub.add_parser("sas", help=_("Open the Transition Sas"))

    p_qtask = sub.add_parser("quick-task", help=_("Start a quick task timer"))
    p_qtask.add_argument("minutes", nargs="?", type=int, default=25, help=_("Duration in minutes (default: 25)"))
    p_qtask.add_argument("--profile", choices=["urgent", "focus", "reportable"], default="focus")
    p_qtask.add_argument("--title", default=None, help=_("Optional task title"))
    p_qtask.add_argument("--ignition", action="store_true", help=_("Start with 'Just 5 min' ignition"))

    p_tadd = sub.add_parser("task-add", help=_("Add a task to the Day Plan"))
    p_tadd.add_argument("title", help=_("Task title"))
    p_tadd.add_argument("--profile", choices=["urgent", "focus", "reportable"], default="focus")
    p_tadd.add_argument("--minutes", type=int, default=30)
    p_tadd.add_argument("--context", default=None)
    p_tadd.add_argument("--resource", default=None)
    p_tadd.add_argument("--start", action="store_true", help=_("Start immediately"))
    p_tadd.add_argument("--ignition", action="store_true", help=_("Start with 'Just 5 min' ignition"))

    sub.add_parser("step-done", help=_("Check the current step of the active task"))
    sub.add_parser("task-done", help=_("Complete the active task"))
    sub.add_parser("capture", help=_("Open the 1-line quick capture bar"))
    sub.add_parser("urgent", help=_("Open quick capture in Urgent Interrupt mode"))
    sub.add_parser("recap", help=_("Open the evening micro-recap (30 s)"))
    p_stats = sub.add_parser("stats", help=_("Neutral summary of actual time per category"))
    p_stats.add_argument("--days", type=int, default=30)
    p_stats.add_argument("--json", action="store_true")

    p_iso = sub.add_parser("isolation", help=_("Show or toggle virtual workspace isolation"))
    p_iso.add_argument("mode", nargs="?", choices=["on", "off"], default=None)

    sub.add_parser("reservoir", help=_("Open the Backlog & Inbox window"))
    p_iadd = sub.add_parser("inbox-add", help=_("Append a line to the 'To triage' inbox"))
    p_iadd.add_argument("text", help=_("Idea/task text"))
    sub.add_parser("inbox-sync", help=_("Scan inbox-tasks.md now"))
    sub.add_parser("inbox-clear", help=_("Clear inbox-tasks.md (with mtime guard)"))
    p_rt = sub.add_parser("routine", help=_("Start a bounded routine (e.g. meal, break, tidy)"))
    p_rt.add_argument("name", help=_("Routine name or substring"))
    sub.add_parser("features", help=_("Show progressive feature flags"))
    p_feat = sub.add_parser("feature", help=_("Enable or disable a progressive feature"))
    p_feat.add_argument("action", choices=["enable", "disable"])
    p_feat.add_argument(
        "name",
        choices=[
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
        ],
    )
    sub.add_parser("export-overview", help=_("Regenerate tasks-overview.md now"))
    sub.add_parser("reset-discovery", help=_("Turn off progressive options and restart Day 1 onboarding"))
    p_reset = sub.add_parser("reset", help=_("Reset onboarding (or full fresh install with --full)"))
    p_reset.add_argument("--full", action="store_true", help=_("Back up and reset config, data, and cache to a fresh install"))
    p_reset.add_argument("--yes", "-y", action="store_true", help=_("Skip interactive confirmation"))
    p_dsim = sub.add_parser("discovery-sim", help=_("Test progressive discovery delays live"))
    p_dsim.add_argument("action", choices=["status", "+1d", "+2d", "+7d", "advance", "seed-logs", "bar", "reset"])
    p_dsim.add_argument("value", nargs="?", default=None, help=_("Days for 'advance', or 'on'/'off' for 'bar'"))

    sub.add_parser("sync", help=_("Trigger CalDAV sync now"))
    sub.add_parser("open-parking", help=_("Open your idea parking file"))
    sub.add_parser("prefs", help=_("Open Preferences & Dashboard"))
    sub.add_parser("login", help=_("Connect Nextcloud via browser (Login Flow v2)"))

    p_sim = sub.add_parser("simulate", help=_("Run deterministic simulation without locking your session"))
    p_sim.add_argument("--fast", action="store_true", help=_("Fast run (~1 s)"))
    p_sim.add_argument("--notify", action="store_true", help=_("Send [TEST] notifications"))
    p_sim.add_argument("--day-plan", action="store_true", help=_("Simulate Day Plan copilot"))
    p_sim.add_argument("--phase2", action="store_true", help=_("Simulate Backlog, Notes & Discovery"))
    p_sim.add_argument("--phase3", action="store_true", help=_("Simulate Tunnel, 5m, Urgent, Calibration & Recap"))

    return parser


def main(argv: list[str] | None = None) -> int:
    migrate_legacy_paths()
    if DEFAULT_CONFIG_PATH.exists():
        try:
            set_language(load_config(DEFAULT_CONFIG_PATH).language)
        except Exception:
            pass

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "simulate":
        if args.phase3:
            return 0 if run_phase3_simulation(fast=args.fast, send_notifications=args.notify) else 1
        if args.phase2:
            return 0 if run_phase2_simulation(fast=args.fast, send_notifications=args.notify) else 1
        if args.day_plan:
            return 0 if run_day_plan_simulation(fast=args.fast, send_notifications=args.notify) else 1
        return 0 if run_simulation(fast=args.fast, send_notifications=args.notify) else 1
    if args.command == "stats":
        try:
            resp = send_command("stats", {"days": args.days})
            rows = resp.get("stats", [])
        except ConnectionError:
            rows = TimeLogStore(TIME_LOG_PATH).compute_stats(days=args.days)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        if not rows:
            print(_("No completed tasks recorded in the last {days} days.").format(days=args.days))
            return 0
        print(_("Neutral time summary (last {days} days):").format(days=args.days))
        for r in rows:
            if r["median_ratio"] is not None:
                rng = _("median factor ×{med} (P25–P75: ×{p25}–×{p75})").format(
                    med=r["median_ratio"], p25=r["p25_ratio"], p75=r["p75_ratio"]
                )
            else:
                rng = _("not enough short estimates")
            print(f"  {r['category']:<16} {r['count']:>2} {_('task(s)')} · {r['total_actual_minutes']:>4} min · {rng}")
        return 0
    if args.command == "login":
        return _cmd_login(args)
    if args.command == "reset-discovery" or (args.command == "reset" and not args.full):
        try:
            resp = send_command("reset_discovery")
            print(resp.get("message", _("Discovery reset to Day 1.")))
            return 0 if resp.get("ok") else 1
        except ConnectionError:
            reset_discovery_only(DEFAULT_CONFIG_PATH, DISCOVERY_STATE_PATH)
            print(_("Discovery reset to Day 1 (daemon stopped — start it to see the Day 1 welcome)."))
            return 0
    if args.command == "reset" and args.full:
        if not args.yes:
            reply = input(
                _("Back up and reset ALL ADHDesktop config, tasks, logs, and cache to a fresh install? [y/N] ")
            ).strip().lower()
            if reply not in ("y", "yes", "o", "oui"):
                print(_("Canceled."))
                return 0
        try:
            resp = send_command("reset_full")
            print(resp.get("message", _("Full reset complete.")))
            return 0 if resp.get("ok") else 1
        except ConnectionError:
            backup_dir = reset_full_with_backup(DEFAULT_CONFIG_DIR, DEFAULT_DATA_DIR, DEFAULT_CACHE_DIR)
            print(_("Full reset complete. Previous files backed up to: {path}").format(path=backup_dir))
            return 0
    if args.command == "discovery-sim":
        payload: dict = {"action": args.action}
        if args.action in ("+1d", "+2d", "+7d"):
            payload = {"action": "advance", "days": int(args.action[1:-1])}
        elif args.action == "advance":
            try:
                days = int(args.value or 2)
            except ValueError:
                print(
                    _("Invalid number of days: {val}").format(val=args.value),
                    file=sys.stderr,
                )
                return 2
            payload = {"action": "advance", "days": days}
        elif args.action == "seed-logs":
            payload = {"action": "seed_logs"}
        elif args.action == "bar":
            payload = {"action": "bar", "enabled": (args.value or "on").lower() in ("on", "1", "true", "yes")}
        try:
            resp = send_command("discovery_sim", payload)
        except ConnectionError as exc:
            print(_("Error: {error}").format(error=exc), file=sys.stderr)
            return 1
        if args.action == "status" and resp.get("ok"):
            s = resp.get("summary", {})
            print(
                _("Active day #{d} · effective date {dt} (offset +{off}d) · {on}/{tot} enabled · {logs}/3 logs · next: {nxt}").format(
                    d=s.get("active_days_count", 0),
                    dt=s.get("effective_date", ""),
                    off=s.get("simulated_day_offset", 0),
                    on=s.get("enabled_count", 0),
                    tot=s.get("total_count", 9),
                    logs=s.get("completed_logs", 0),
                    nxt=resp.get("next_offer") or _("none"),
                )
            )
            return 0
        if resp.get("message"):
            print(resp["message"])
        return 0 if resp.get("ok") else 1

    try:
        if args.command == "status":
            return _cmd_status(args)
        if args.command == "snooze":
            resp = send_command("snooze", {"minutes": args.minutes})
        elif args.command == "film":
            resp = send_command("film", {"cancel": bool(args.cancel)})
        elif args.command == "quick":
            resp = send_command("quick_cutoff", {"in_minutes": args.minutes, "duration_minutes": args.duration})
        elif args.command == "plan":
            resp = send_command("open_plan")
        elif args.command == "sas":
            resp = send_command("open_sas")
        elif args.command == "quick-task":
            resp = send_command(
                "quick_task",
                {
                    "minutes": args.minutes,
                    "profile": args.profile,
                    "title": args.title,
                    "ignition": bool(args.ignition),
                },
            )
        elif args.command == "task-add":
            resp = send_command(
                "task_add",
                {
                    "title": args.title,
                    "profile": args.profile,
                    "minutes": args.minutes,
                    "context": args.context,
                    "resource": args.resource,
                    "start": bool(args.start),
                    "ignition": bool(args.ignition),
                },
            )
        elif args.command == "step-done":
            resp = send_command("step_done")
        elif args.command == "task-done":
            resp = send_command("task_done")
        elif args.command == "capture":
            resp = send_command("open_capture", {"urgent": False})
        elif args.command == "urgent":
            resp = send_command("open_capture", {"urgent": True})
        elif args.command == "recap":
            resp = send_command("open_recap")
        elif args.command == "isolation":
            resp = send_command("isolation", {"mode": args.mode})
        elif args.command == "reservoir":
            resp = send_command("open_reservoir")
        elif args.command == "inbox-add":
            resp = send_command("inbox_add", {"text": args.text})
        elif args.command == "inbox-sync":
            resp = send_command("inbox_sync")
        elif args.command == "inbox-clear":
            resp = send_command("inbox_clear")
        elif args.command == "routine":
            resp = send_command("start_routine", {"name": args.name})
        elif args.command == "features":
            resp = send_command("features")
            if resp.get("ok"):
                for k, v in resp.get("features", {}).items():
                    print(f"  {k}: {'ON' if v else 'OFF'}")
                return 0
        elif args.command == "feature":
            resp = send_command(
                "set_feature",
                {"key": args.name, "enabled": args.action == "enable"},
            )
        elif args.command == "export-overview":
            resp = send_command("export_overview")
        elif args.command == "sync":
            resp = send_command("sync")
        elif args.command == "open-parking":
            resp = send_command("open_parking")
        elif args.command == "prefs":
            resp = send_command("open_prefs", {"tab": 0})
        else:
            parser.error(_("Unknown command: {cmd}").format(cmd=args.command))
            return 2
    except ConnectionError as exc:
        print(_("Error: {error}").format(error=exc), file=sys.stderr)
        return 1

    if resp.get("message"):
        print(resp["message"])
    return 0 if resp.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
