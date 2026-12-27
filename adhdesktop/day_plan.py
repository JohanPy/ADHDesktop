"""Moteur pur du copilote de journée TDAH (3 vitesses) — zéro import GTK/D-Bus."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, time, timedelta
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import time as _time
from typing import Callable, Protocol
import uuid

from adhdesktop.calendar_sync import (
    CalendarEvent,
    ensure_local_aware,
    merged_intervals_minutes,
)
from adhdesktop.config import Config, DAY_PLAN_CACHE_PATH
from adhdesktop.i18n import _

logger = logging.getLogger(__name__)

VALID_PROFILES = ("urgent", "focus", "reportable")
VALID_STATUSES = ("pending", "active", "paused", "overtime", "done", "deferred")
PROFILE_EMOJI = {
    "urgent": "🔴",
    "focus": "🟡",
    "reportable": "🟢",
}
PROFILE_LABELS = {
    "urgent": "Urgent (elastic cap)",
    "focus": "Focus (soft cap)",
    "reportable": "Deferrable (strict cap)",
}
OVERFLOW_PRIORITY = {
    "reportable": 0,  # marqué en premier
    "focus": 1,
    "urgent": 2,      # préservé en dernier
}
MAX_DT_SECONDS = 60.0
AFK_RETURN_THRESHOLD_SECONDS = 15.0
DAY_END_CUTOFF_HOUR = 16
FALLBACK_DAY_END_TIME = time(18, 30)
_STEP_PREFIX_RE = re.compile(r"^\s*(?:[-*]\s*\[([ xX])\]\s*|[-*]\s+|\d+[.)]\s+)")


@dataclass
class SubTask:
    id: str
    text: str
    done: bool = False

    def to_dict(self) -> dict:
        return {"id": self.id, "text": self.text, "done": self.done}

    @classmethod
    def from_any(cls, raw) -> "SubTask | None":
        if isinstance(raw, SubTask):
            return raw if raw.text.strip() else None
        if isinstance(raw, str):
            txt = raw.strip()
            return cls(id=uuid.uuid4().hex[:6], text=txt, done=False) if txt else None
        if isinstance(raw, dict):
            txt = str(raw.get("text") or raw.get("title") or "").strip()
            if not txt:
                return None
            return cls(
                id=str(raw.get("id") or uuid.uuid4().hex[:6]),
                text=txt,
                done=bool(raw.get("done", False)),
            )
        return None


def parse_subtasks_text(multiline: str) -> list[SubTask]:
    """Parse 1 ligne non vide = 1 étape (retire `- `, `* `, `1. `, `1) `, gère `- [x]`)."""
    result: list[SubTask] = []
    for line in (multiline or "").splitlines():
        raw = line.strip()
        if not raw:
            continue
        done = False
        m = _STEP_PREFIX_RE.match(raw)
        if m:
            if m.group(1) and m.group(1).lower() == "x":
                done = True
            raw = raw[m.end() :].strip()
        if raw:
            result.append(SubTask(id=uuid.uuid4().hex[:6], text=raw, done=done))
    return result


def format_subtasks_text(subtasks: list) -> str:
    lines: list[str] = []
    for item in subtasks or []:
        st = SubTask.from_any(item)
        if st is not None:
            lines.append(st.text)
    return "\n".join(lines)


def normalize_subtasks(subtasks: list | None) -> list[dict]:
    out: list[dict] = []
    for item in subtasks or []:
        st = SubTask.from_any(item)
        if st is not None:
            out.append(st.to_dict())
    return out


def get_current_subtask(task: "TaskItem | dict") -> tuple[int, int, dict] | None:
    """Retourne (index_1based, total, subtask_dict) de la première étape non cochée."""
    raw_list = task.subtasks if isinstance(task, TaskItem) else (task.get("subtasks") or [])
    normalized = normalize_subtasks(raw_list)
    if not normalized:
        return None
    total = len(normalized)
    for idx, st in enumerate(normalized, start=1):
        if not st["done"]:
            return idx, total, st
    return None


class DayPlanActionBackend(Protocol):
    """Interface d'effets de bord injectée dans DayPlanEngine (système, dry-run, tests)."""

    def notify(
        self,
        title: str,
        body: str,
        urgency: str = "normal",
        persistent: bool = False,
        actions: list[tuple[str, str]] | None = None,
    ) -> None: ...
    def switch_workspace(self, index: int) -> bool: ...
    def open_resource(self, uri_or_path: str, target_workspace: int | None = None) -> None: ...
    def append_parking_resume(self, task_title: str, note: str, now: datetime) -> None: ...
    def is_media_active(self) -> str | None: ...
    def get_workspace_count(self) -> int: ...
    def get_current_workspace(self) -> int | None: ...


@dataclass
class TaskItem:
    """Tâche du plan du jour (pré-provisionnée pour les Phases 2 et 3)."""

    id: str
    title: str
    profile: str = "focus"
    estimated_minutes: int = 30
    context_name: str | None = None
    resource_uri: str | None = None
    status: str = "pending"
    budget_remaining_seconds: float = 1800.0
    overtime_seconds: float = 0.0
    actual_seconds: float = 0.0
    snooze_count: int = 0
    reportable_grace_used: bool = False
    resume_note: str = ""
    is_quick_timer: bool = False

    # Suivi interne Phase 1
    t5_notified: bool = False
    t0_notified: bool = False
    last_overtime_reminder_sec: float = 0.0
    projected_overflow: bool = False
    session_actual_seconds: float = 0.0

    # Champs optionnels pré-provisionnés (Phases 2 & 3)
    source_task_id: str | None = None
    theme: str | None = None
    subtasks: list[dict] = field(default_factory=list)
    deferred_days: int = 0
    target_date: str | None = None
    due_date: str | None = None
    energy: str | None = None
    synced_actual_seconds: int = 0
    is_multisession: bool = False
    is_routine: bool = False
    ignition_active: bool = False
    ignition_remaining_seconds: float = 0.0
    ignition_awaiting_grace_seconds: float = 0.0
    ignition_t0_notified: bool = False

    def normalized(self) -> "TaskItem":
        prof = self.profile if self.profile in VALID_PROFILES else "focus"
        stat = self.status if self.status in VALID_STATUSES else "pending"
        est = max(1, int(self.estimated_minutes))
        return TaskItem(
            id=self.id or uuid.uuid4().hex[:8],
            title=self.title.strip() or _("Task"),
            profile=prof,
            estimated_minutes=est,
            context_name=self.context_name.strip() if self.context_name else None,
            resource_uri=self.resource_uri.strip() if self.resource_uri else None,
            status=stat,
            budget_remaining_seconds=max(0.0, float(self.budget_remaining_seconds)),
            overtime_seconds=max(0.0, float(self.overtime_seconds)),
            actual_seconds=max(0.0, float(self.actual_seconds)),
            snooze_count=max(0, int(self.snooze_count)),
            reportable_grace_used=bool(self.reportable_grace_used),
            resume_note=str(self.resume_note or ""),
            is_quick_timer=bool(self.is_quick_timer),
            t5_notified=bool(self.t5_notified),
            t0_notified=bool(self.t0_notified),
            last_overtime_reminder_sec=max(0.0, float(self.last_overtime_reminder_sec)),
            projected_overflow=bool(self.projected_overflow),
            session_actual_seconds=max(0.0, float(self.session_actual_seconds)),
            source_task_id=self.source_task_id,
            theme=self.theme,
            subtasks=normalize_subtasks(self.subtasks),
            deferred_days=max(0, int(self.deferred_days)),
            target_date=self.target_date,
            due_date=self.due_date,
            energy=self.energy,
            synced_actual_seconds=max(0, int(self.synced_actual_seconds)),
            is_multisession=bool(self.is_multisession),
            is_routine=bool(self.is_routine),
            ignition_active=bool(self.ignition_active),
            ignition_remaining_seconds=max(0.0, float(self.ignition_remaining_seconds)),
            ignition_awaiting_grace_seconds=max(0.0, float(self.ignition_awaiting_grace_seconds)),
            ignition_t0_notified=bool(self.ignition_t0_notified),
        )

    def remaining_planned_minutes(self) -> int:
        if self.status in ("done", "deferred"):
            return 0
        if self.status == "overtime":
            return 5
        return max(1, int((self.budget_remaining_seconds + 59.0) // 60.0))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "TaskItem":
        est = max(1, int(data.get("estimated_minutes", 30)))
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:8]),
            title=str(data.get("title") or _("Task")),
            profile=str(data.get("profile") or "focus"),
            estimated_minutes=est,
            context_name=data.get("context_name") or None,
            resource_uri=data.get("resource_uri") or None,
            status=str(data.get("status") or "pending"),
            budget_remaining_seconds=float(data.get("budget_remaining_seconds", est * 60.0)),
            overtime_seconds=float(data.get("overtime_seconds", 0.0)),
            actual_seconds=float(data.get("actual_seconds", 0.0)),
            snooze_count=int(data.get("snooze_count", 0)),
            reportable_grace_used=bool(data.get("reportable_grace_used", False)),
            resume_note=str(data.get("resume_note") or ""),
            is_quick_timer=bool(data.get("is_quick_timer", False)),
            t5_notified=bool(data.get("t5_notified", False)),
            t0_notified=bool(data.get("t0_notified", False)),
            last_overtime_reminder_sec=float(data.get("last_overtime_reminder_sec", 0.0)),
            projected_overflow=bool(data.get("projected_overflow", False)),
            session_actual_seconds=float(data.get("session_actual_seconds", 0.0)),
            source_task_id=data.get("source_task_id"),
            theme=data.get("theme"),
            subtasks=normalize_subtasks(data.get("subtasks")),
            deferred_days=int(data.get("deferred_days", 0)),
            target_date=data.get("target_date"),
            due_date=data.get("due_date"),
            energy=data.get("energy"),
            synced_actual_seconds=int(data.get("synced_actual_seconds", 0)),
            is_multisession=bool(data.get("is_multisession", False)),
            is_routine=bool(data.get("is_routine", False)),
            ignition_active=bool(data.get("ignition_active", False)),
            ignition_remaining_seconds=float(data.get("ignition_remaining_seconds", 0.0)),
            ignition_awaiting_grace_seconds=float(data.get("ignition_awaiting_grace_seconds", 0.0)),
            ignition_t0_notified=bool(data.get("ignition_t0_notified", False)),
        ).normalized()


@dataclass
class DayPlanState:
    """État persistant du plan du jour (~/.cache/coupure/day_plan.json)."""

    plan_date: str = ""
    tasks: list[TaskItem] = field(default_factory=list)
    carry_over: list[TaskItem] = field(default_factory=list)
    manual_busy_minutes: int = 0
    all_day_blocked: bool = False
    free_day: bool = False
    morning_prompt_shown: bool = False
    isolation_enabled: bool = True

    pause_reason: str | None = None
    paused_task_id: str | None = None

    buffer_active: bool = False
    buffer_remaining_seconds: float = 0.0
    buffer_next_task_id: str | None = None

    afk_pending_task_id: str | None = None
    afk_pending_seconds: float = 0.0
    afk_rollback_seconds: float = 0.0
    afk_paused_at: str | None = None
    afk_prompt_sent: bool = False
    interrupted_task_id: str | None = None
    evening_recap_notified: bool = False

    def to_dict(self) -> dict:
        return {
            "plan_date": self.plan_date,
            "tasks": [t.to_dict() for t in self.tasks],
            "carry_over": [t.to_dict() for t in self.carry_over],
            "manual_busy_minutes": self.manual_busy_minutes,
            "all_day_blocked": self.all_day_blocked,
            "free_day": self.free_day,
            "morning_prompt_shown": self.morning_prompt_shown,
            "isolation_enabled": self.isolation_enabled,
            "pause_reason": self.pause_reason,
            "paused_task_id": self.paused_task_id,
            "buffer_active": self.buffer_active,
            "buffer_remaining_seconds": self.buffer_remaining_seconds,
            "buffer_next_task_id": self.buffer_next_task_id,
            "afk_pending_task_id": self.afk_pending_task_id,
            "afk_pending_seconds": self.afk_pending_seconds,
            "afk_rollback_seconds": self.afk_rollback_seconds,
            "afk_paused_at": self.afk_paused_at,
            "afk_prompt_sent": self.afk_prompt_sent,
            "interrupted_task_id": self.interrupted_task_id,
            "evening_recap_notified": self.evening_recap_notified,
        }

    @classmethod
    def from_dict(cls, data: dict, default_isolation: bool = True) -> "DayPlanState":
        return cls(
            plan_date=str(data.get("plan_date") or ""),
            tasks=[TaskItem.from_dict(item) for item in data.get("tasks", [])],
            carry_over=[TaskItem.from_dict(item) for item in data.get("carry_over", [])],
            manual_busy_minutes=max(0, int(data.get("manual_busy_minutes", 0))),
            all_day_blocked=bool(data.get("all_day_blocked", False)),
            free_day=bool(data.get("free_day", False)),
            morning_prompt_shown=bool(data.get("morning_prompt_shown", False)),
            isolation_enabled=bool(data.get("isolation_enabled", default_isolation)),
            pause_reason=data.get("pause_reason") or None,
            paused_task_id=data.get("paused_task_id") or None,
            buffer_active=bool(data.get("buffer_active", False)),
            buffer_remaining_seconds=max(0.0, float(data.get("buffer_remaining_seconds", 0.0))),
            buffer_next_task_id=data.get("buffer_next_task_id") or None,
            afk_pending_task_id=data.get("afk_pending_task_id") or None,
            afk_pending_seconds=max(0.0, float(data.get("afk_pending_seconds", 0.0))),
            afk_rollback_seconds=max(0.0, float(data.get("afk_rollback_seconds", 0.0))),
            afk_paused_at=data.get("afk_paused_at") or None,
            afk_prompt_sent=bool(data.get("afk_prompt_sent", False)),
            interrupted_task_id=data.get("interrupted_task_id") or None,
            evening_recap_notified=bool(data.get("evening_recap_notified", False)),
        )


def save_day_plan(state: DayPlanState, path: Path = DAY_PLAN_CACHE_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".dayplan-", suffix=".json.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state.to_dict(), fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return path


def load_day_plan(
    path: Path = DAY_PLAN_CACHE_PATH,
    default_isolation: bool = True,
) -> DayPlanState:
    if not path.exists():
        return DayPlanState(isolation_enabled=default_isolation)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return DayPlanState.from_dict(data, default_isolation=default_isolation)
    except Exception as exc:
        logger.warning("day_plan.json illisible (%s) : %s", path, exc)
        return DayPlanState(isolation_enabled=default_isolation)


def find_end_of_day_cutoff(
    now: datetime,
    coupure_events: list[CalendarEvent],
) -> tuple[datetime, str]:
    """Retourne (borne_fin_de_journee, source) : première Coupure du jour >= 16h00, repli 18h30."""
    ref = ensure_local_aware(now)
    today = ref.date()
    cutoff_threshold = datetime.combine(today, time(DAY_END_CUTOFF_HOUR, 0), tzinfo=ref.tzinfo)

    candidates = [
        evt
        for evt in coupure_events
        if evt.start.date() == today and evt.start >= cutoff_threshold
    ]
    if candidates:
        candidates.sort(key=lambda e: (e.start, e.end))
        chosen = candidates[0]
        if ref < chosen.start:
            return chosen.start, _("Break '{summary}' at {time}").format(
                summary=chosen.summary, time=chosen.start.strftime("%H:%M")
            )
        return ref, _("After break '{summary}' ({time})").format(
            summary=chosen.summary, time=chosen.start.strftime("%H:%M")
        )

    fallback = datetime.combine(today, FALLBACK_DAY_END_TIME, tzinfo=ref.tzinfo)
    if ref < fallback:
        return fallback, _("Default fallback (18:30)")
    return ref, _("Day ended (after 18:30)")


def upcoming_coupure_warning(
    now: datetime,
    coupure_events: list[CalendarEvent],
    task_minutes: int,
) -> str | None:
    """Return an explicit warning if a break arrives in < 15 min or before the task ends."""
    ref = ensure_local_aware(now)
    future = [evt for evt in coupure_events if evt.start > ref]
    if not future:
        return None
    future.sort(key=lambda e: e.start)
    nxt = future[0]
    mins_until = int((nxt.start - ref).total_seconds() // 60)
    if mins_until < 15:
        return _("⚠ Break '{summary}' in {m} min ({time})!").format(
            summary=nxt.summary, m=max(1, mins_until), time=nxt.start.strftime("%H:%M")
        )
    if mins_until < max(1, int(task_minutes)):
        return _(
            "⚠ Break '{summary}' at {time} (in {m} min, before estimated {task} min end)."
        ).format(
            summary=nxt.summary,
            time=nxt.start.strftime("%H:%M"),
            m=mins_until,
            task=task_minutes,
        )
    return None


def select_neutral_workspace(current_ws: int | None, ws_count: int) -> int | None:
    """Dernier bureau disponible (ex. bureau 4), ou bureau 1 si l'utilisateur est déjà dessus."""
    if ws_count <= 1:
        return None
    last = ws_count - 1
    if current_ws == last:
        return 0
    return last


class DayPlanEngine:
    """Machine à états pure du plan du jour, des chronos de tâches et des transitions."""

    def __init__(
        self,
        config: Config,
        backend: DayPlanActionBackend,
        state: DayPlanState | None = None,
        state_path: Path | None = None,
        wall_clock: Callable[[], datetime] | None = None,
        monotonic_clock: Callable[[], float] | None = None,
        on_task_sync: Callable[..., int] | None = None,
        on_task_completed_log: Callable[[TaskItem], None] | None = None,
    ) -> None:
        self.config = config
        self.backend = backend
        self.state_path = state_path
        self.wall_clock = wall_clock or (lambda: datetime.now().astimezone())
        self.monotonic_clock = monotonic_clock or _time.monotonic
        self._on_task_sync = on_task_sync
        self._on_task_completed_log = on_task_completed_log
        if state is not None:
            self.state = state
        else:
            self.state = DayPlanState(
                plan_date=ensure_local_aware(self.wall_clock()).strftime("%Y-%m-%d"),
                isolation_enabled=config.day_plan.isolation_enabled_default,
            )
        self._last_mono: float | None = None
        self.coupure_events: list[CalendarEvent] = []
        self.busy_timed_events: list[CalendarEvent] = []
        self.busy_all_day_events: list[CalendarEvent] = []
        self.busy_last_sync: datetime | None = None
        self.busy_sync_error: str | None = None
        self._check_date_rollover(self._now())

    def _now(self) -> datetime:
        return ensure_local_aware(self.wall_clock())

    def _persist(self) -> None:
        if self.state_path is not None:
            save_day_plan(self.state, self.state_path)

    def update_config(self, config: Config) -> None:
        self.config = config

    def set_calendar_context(
        self,
        coupure_events: list[CalendarEvent] | None = None,
        busy_timed_events: list[CalendarEvent] | None = None,
        busy_all_day_events: list[CalendarEvent] | None = None,
        busy_last_sync: datetime | None = None,
        busy_sync_error: str | None = None,
        clear_busy_error: bool = False,
    ) -> None:
        if coupure_events is not None:
            self.coupure_events = list(coupure_events)
        if busy_timed_events is not None:
            self.busy_timed_events = list(busy_timed_events)
        if busy_all_day_events is not None:
            self.busy_all_day_events = list(busy_all_day_events)
        if busy_last_sync is not None:
            self.busy_last_sync = ensure_local_aware(busy_last_sync)
        if clear_busy_error:
            self.busy_sync_error = None
        elif busy_sync_error is not None:
            self.busy_sync_error = busy_sync_error

    def _context_workspace(self, context_name: str | None) -> int | None:
        if not context_name:
            return None
        target = context_name.strip().lower()
        for ctx in self.config.day_plan.contexts:
            if ctx.name.strip().lower() == target:
                return ctx.workspace_index
        return None

    def _get_task(self, task_id: str | None) -> TaskItem | None:
        if not task_id:
            return None
        return next((t for t in self.state.tasks if t.id == task_id), None)

    def get_active_task(self) -> TaskItem | None:
        for t in self.state.tasks:
            if t.status in ("active", "overtime"):
                return t
        return None

    def get_pending_tasks(self, limit: int | None = None) -> list[TaskItem]:
        pending = [t for t in self.state.tasks if t.status == "pending"]
        return pending[:limit] if limit is not None else pending

    def _sync_task_to_reservoir(
        self,
        task: TaskItem,
        outcome: str,
        resume_note: str = "",
        increment_deferred: bool = False,
    ) -> None:
        if self._on_task_sync is None or not task.source_task_id:
            return
        remaining_steps = [st["text"] for st in normalize_subtasks(task.subtasks) if not st["done"]]
        try:
            new_synced = self._on_task_sync(
                source_task_id=task.source_task_id,
                actual_seconds=task.actual_seconds,
                synced_actual_seconds=task.synced_actual_seconds,
                outcome=outcome,
                resume_note=resume_note or task.resume_note,
                increment_deferred=increment_deferred,
                remaining_subtasks=remaining_steps if outcome != "done" else [],
            )
            if isinstance(new_synced, (int, float)):
                task.synced_actual_seconds = max(task.synced_actual_seconds, int(new_synced))
        except Exception as exc:
            logger.warning("Erreur synchro tâche vers Réservoir : %s", exc)

    def _emit_completion_log(self, task: TaskItem) -> None:
        if self._on_task_completed_log is None:
            return
        try:
            self._on_task_completed_log(task)
        except Exception as exc:
            logger.warning("Erreur écriture time_log : %s", exc)

    def _check_date_rollover(self, now: datetime) -> bool:
        today = now.strftime("%Y-%m-%d")
        if not self.state.plan_date:
            self.state.plan_date = today
            return False
        if self.state.plan_date == today:
            return False

        logger.info("Changement de date (%s -> %s) : transfert en carry_over.", self.state.plan_date, today)
        existing_carry_ids = {t.id for t in self.state.carry_over}
        for task in self.state.tasks:
            if task.is_quick_timer:
                continue
            if task.status in ("pending", "active", "paused", "overtime", "deferred"):
                already_deferred = task.status == "deferred"
                if task.source_task_id:
                    self._sync_task_to_reservoir(
                        task,
                        outcome="rollover",
                        resume_note=task.resume_note,
                        increment_deferred=not already_deferred,
                    )
                if task.id in existing_carry_ids:
                    continue
                carried = TaskItem.from_dict(task.to_dict())
                carried.status = "pending"
                carried.deferred_days += 1
                carried.t5_notified = False
                carried.t0_notified = False
                carried.last_overtime_reminder_sec = 0.0
                carried.session_actual_seconds = 0.0
                carried.projected_overflow = False
                if carried.budget_remaining_seconds <= 0:
                    carried.budget_remaining_seconds = carried.estimated_minutes * 60.0
                self.state.carry_over.append(carried)

        self.state.plan_date = today
        self.state.tasks = []
        self.state.manual_busy_minutes = 0
        self.state.all_day_blocked = False
        self.state.free_day = False
        self.state.morning_prompt_shown = False
        self.state.pause_reason = None
        self.state.paused_task_id = None
        self.state.buffer_active = False
        self.state.buffer_remaining_seconds = 0.0
        self.state.buffer_next_task_id = None
        self.state.interrupted_task_id = None
        self.state.evening_recap_notified = False
        self._clear_afk_state()
        self._persist()
        return True

    def _clear_afk_state(self) -> None:
        self.state.afk_pending_task_id = None
        self.state.afk_pending_seconds = 0.0
        self.state.afk_rollback_seconds = 0.0
        self.state.afk_paused_at = None
        self.state.afk_prompt_sent = False

    def _can_do_isolation_actions(self, coupure_active: bool = False, film_active: bool = False) -> bool:
        if not self.state.isolation_enabled:
            return False
        if coupure_active or film_active:
            return False
        try:
            if self.backend.is_media_active():
                return False
        except Exception:
            pass
        return True

    def _switch_and_open_for_task(
        self,
        task: TaskItem,
        coupure_active: bool = False,
        film_active: bool = False,
    ) -> None:
        if not self._can_do_isolation_actions(coupure_active=coupure_active, film_active=film_active):
            return
        ws = self._context_workspace(task.context_name)
        switched_to: int | None = None
        if ws is not None:
            ws_count = self.backend.get_workspace_count()
            if 0 <= ws < ws_count:
                if self.backend.switch_workspace(ws):
                    switched_to = ws
        if task.resource_uri:
            self.backend.open_resource(task.resource_uri, target_workspace=switched_to)

    def _save_resume_note(self, task: TaskItem, note: str, now: datetime) -> None:
        cleaned = (note or "").strip()
        if not cleaned:
            return
        task.resume_note = cleaned
        try:
            self.backend.append_parking_resume(task.title, cleaned, now)
        except Exception as exc:
            logger.warning("Écriture note reprise échouée : %s", exc)

    # ---------------- Budget temps & Overflow ----------------

    def compute_budget(self, now: datetime | None = None) -> dict:
        ref = ensure_local_aware(now or self._now())
        day_end, day_end_source = find_end_of_day_cutoff(ref, self.coupure_events)
        gross_minutes = max(0, int(round((day_end - ref).total_seconds() / 60.0)))

        intervals: list[tuple[datetime, datetime]] = []
        for evt in self.coupure_events:
            intervals.append((evt.start, evt.end))
        for evt in self.busy_timed_events:
            intervals.append((evt.start, evt.end))
        merged_busy_minutes = merged_intervals_minutes(intervals, ref, day_end)

        today_all_day = [
            evt
            for evt in self.busy_all_day_events
            if evt.start.date() <= ref.date() < evt.end.date()
        ]

        if day_end <= ref or self.state.all_day_blocked:
            net_free_minutes = 0
        else:
            net_free_minutes = max(0, gross_minutes - merged_busy_minutes - self.state.manual_busy_minutes)

        buffer_ratio = self.config.day_plan.buffer_ratio
        recommended_minutes = int(round(net_free_minutes * (1.0 - buffer_ratio)))
        planned_minutes = sum(t.remaining_planned_minutes() for t in self.state.tasks)

        self.recompute_projected_overflow(net_free_minutes)

        return {
            "now": ref.isoformat(),
            "day_end": day_end.isoformat(),
            "day_end_source": day_end_source,
            "gross_minutes": gross_minutes,
            "merged_busy_minutes": merged_busy_minutes,
            "manual_busy_minutes": self.state.manual_busy_minutes,
            "all_day_blocked": self.state.all_day_blocked,
            "all_day_events": [e.to_dict() for e in today_all_day],
            "net_free_minutes": net_free_minutes,
            "buffer_ratio": buffer_ratio,
            "recommended_minutes": recommended_minutes,
            "planned_minutes": planned_minutes,
            "overloaded": planned_minutes > recommended_minutes,
            "overflow_minutes": max(0, planned_minutes - net_free_minutes),
        }

    def recompute_projected_overflow(self, net_free_minutes: int) -> None:
        """Marque projected_overflow sans supprimer : 🟢 reportable d'abord, puis 🟡 focus, préserve 🔴 urgent."""
        for task in self.state.tasks:
            task.projected_overflow = False

        remaining_candidates = [
            (idx, t) for idx, t in enumerate(self.state.tasks) if t.status not in ("done", "deferred")
        ]
        total = sum(t.remaining_planned_minutes() for _, t in remaining_candidates)
        if total <= net_free_minutes:
            return

        # Trier les candidats à sacrifier : reportable en premier, puis focus, puis urgent ;
        # à priorité égale, les tâches les plus tardives dans la file sont marquées d'abord.
        sacrifice_order = sorted(
            remaining_candidates,
            key=lambda pair: (OVERFLOW_PRIORITY.get(pair[1].profile, 1), -pair[0]),
        )
        excess = total - net_free_minutes
        for _, task in sacrifice_order:
            if excess <= 0:
                break
            task.projected_overflow = True
            excess -= task.remaining_planned_minutes()

    # ---------------- Opérations 3 vitesses ----------------

    def add_task(
        self,
        title: str,
        profile: str = "focus",
        estimated_minutes: int = 30,
        context_name: str | None = None,
        resource_uri: str | None = None,
        start_now: bool = False,
        is_quick_timer: bool = False,
        coupure_active: bool = False,
        film_active: bool = False,
        source_task_id: str | None = None,
        theme: str | None = None,
        subtasks: list[dict] | None = None,
        target_date: str | None = None,
        due_date: str | None = None,
        energy: str | None = None,
        is_multisession: bool = False,
        deferred_days: int = 0,
        is_routine: bool = False,
        ignition: bool = False,
    ) -> TaskItem:
        now = self._now()
        self._check_date_rollover(now)
        est = max(1, int(estimated_minutes))
        task = TaskItem(
            id=uuid.uuid4().hex[:8],
            title=title.strip() or _("Task"),
            profile=profile if profile in VALID_PROFILES else "focus",
            estimated_minutes=est,
            context_name=context_name.strip() if context_name else None,
            resource_uri=resource_uri.strip() if resource_uri else None,
            status="pending",
            budget_remaining_seconds=est * 60.0,
            is_quick_timer=is_quick_timer,
            source_task_id=source_task_id,
            theme=theme,
            subtasks=normalize_subtasks(subtasks),
            target_date=target_date,
            due_date=due_date,
            energy=energy,
            is_multisession=is_multisession,
            deferred_days=deferred_days,
            is_routine=is_routine,
        ).normalized()
        self.state.tasks.append(task)
        if start_now:
            self.start_task(
                task.id,
                coupure_active=coupure_active,
                film_active=film_active,
                ignition=ignition,
            )
        else:
            self.compute_budget(now)
            self._persist()
        return task

    def start_quick_timer(
        self,
        minutes: int = 25,
        profile: str = "focus",
        title: str | None = None,
        coupure_active: bool = False,
        film_active: bool = False,
        is_routine: bool = False,
        ignition: bool = False,
    ) -> tuple[bool, str, TaskItem]:
        mins = max(1, int(minutes))
        label = (title or "").strip() or _("Quick timer ({m} min)").format(m=mins)
        task = self.add_task(
            title=label,
            profile=profile,
            estimated_minutes=mins,
            start_now=True,
            is_quick_timer=True,
            coupure_active=coupure_active,
            film_active=film_active,
            is_routine=is_routine,
            ignition=ignition,
        )
        return True, _("⏱️ {title} started ({m} min, profile {profile}).").format(
            title=task.title, m=mins, profile=task.profile
        ), task

    def start_task(
        self,
        task_id: str,
        coupure_active: bool = False,
        film_active: bool = False,
        ignition: bool = False,
    ) -> tuple[bool, str]:
        now = self._now()
        self._check_date_rollover(now)
        target = self._get_task(task_id)
        if target is None:
            return False, _("Task not found.")

        # Annule un éventuel tampon en cours
        self.state.buffer_active = False
        self.state.buffer_remaining_seconds = 0.0
        self.state.buffer_next_task_id = None
        self._clear_afk_state()

        # Met en pause toute autre tâche active/overtime
        for t in self.state.tasks:
            if t.id != target.id and t.status in ("active", "overtime"):
                t.status = "paused"
                t.session_actual_seconds = 0.0
                t.ignition_active = False
                t.ignition_remaining_seconds = 0.0
                t.ignition_awaiting_grace_seconds = 0.0

        target.status = "overtime" if target.budget_remaining_seconds <= 0 else "active"
        target.session_actual_seconds = 0.0
        if ignition:
            ign_sec = max(60.0, self.config.day_plan.ignition_minutes * 60.0)
            target.ignition_active = True
            target.ignition_remaining_seconds = ign_sec
            target.ignition_awaiting_grace_seconds = 0.0
            target.ignition_t0_notified = False
        else:
            target.ignition_active = False
            target.ignition_remaining_seconds = 0.0
            target.ignition_awaiting_grace_seconds = 0.0
            target.ignition_t0_notified = False

        if self.state.interrupted_task_id == target.id:
            self.state.interrupted_task_id = None
        self.state.free_day = False
        self.state.pause_reason = None
        self.state.paused_task_id = None
        self._last_mono = self.monotonic_clock()

        self.compute_budget(now)
        self._persist()
        self._switch_and_open_for_task(target, coupure_active=coupure_active, film_active=film_active)
        if ignition:
            return True, _("🚀 Ignition {m} min: {title}").format(
                m=self.config.day_plan.ignition_minutes, title=target.title
            )
        return True, _("Task started: {title}").format(title=target.title)

    def confirm_ignition_continue(self, task_id: str | None = None) -> tuple[bool, str]:
        target = self._get_task(task_id) if task_id else self.get_active_task()
        if target is None:
            return False, _("No active task.")
        target.ignition_active = False
        target.ignition_remaining_seconds = 0.0
        target.ignition_awaiting_grace_seconds = 0.0
        self._persist()
        rem_min = max(1, int((target.budget_remaining_seconds + 59.0) // 60.0))
        return True, _("▶ Continuing '{title}' ({m} min left).").format(title=target.title, m=rem_min)

    # ---------------- Sous-tâches en mode tunnel ----------------

    def set_task_subtasks(self, task_id: str, multiline_or_list: str | list) -> list[dict]:
        target = self._get_task(task_id)
        if target is None:
            return []
        if isinstance(multiline_or_list, str):
            steps = [s.to_dict() for s in parse_subtasks_text(multiline_or_list)]
        else:
            steps = normalize_subtasks(multiline_or_list)
        target.subtasks = steps
        self._sync_task_to_reservoir(target, outcome="steps")
        self._persist()
        return steps

    def complete_current_step(self, task_id: str | None = None) -> tuple[bool, str, bool]:
        """Coche la première étape non faite. Retourne (ok, message, all_steps_done)."""
        target = self._get_task(task_id) if task_id else self.get_active_task()
        if target is None:
            return False, _("No active task."), False
        cur = get_current_subtask(target)
        if cur is None:
            return False, _("No remaining step to check."), False
        idx, total, step_dict = cur
        steps = normalize_subtasks(target.subtasks)
        for st in steps:
            if st["id"] == step_dict["id"]:
                st["done"] = True
                break
        target.subtasks = steps
        self._sync_task_to_reservoir(target, outcome="steps")
        self._persist()

        nxt = get_current_subtask(target)
        if nxt is None:
            self.backend.notify(
                _("All steps for '{title}' are done!").format(title=target.title),
                _("{total}/{total} steps completed — what would you like to do next?").format(total=total),
                urgency="normal",
                persistent=True,
                actions=[
                    ("task_done", _("✅ Complete task")),
                    ("step_continue", _("➕ Continue")),
                    ("open_sas", _("🔀 Open Sas")),
                ],
            )
            return True, _("✅ Step {idx}/{total} checked — all steps completed!").format(
                idx=idx, total=total
            ), True
        nxt_idx, nxt_total, nxt_st = nxt
        return True, _("✅ '{done}' done → next [{nidx}/{ntot}]: {nxt}").format(
            done=step_dict["text"], nidx=nxt_idx, ntot=nxt_total, nxt=nxt_st["text"]
        ), False

    # ---------------- Capture rapide & Imprévu urgent ----------------

    def preview_urgent_insertion(self, minutes: int, now: datetime | None = None) -> dict:
        """Simule sans modifier l'état l'impact d'un imprévu urgent sur le budget et projected_overflow."""
        ref = ensure_local_aware(now or self._now())
        budget = self.compute_budget(ref)
        urg_min = max(1, int(minutes))
        net_free = int(budget["net_free_minutes"])
        recommended = int(budget["recommended_minutes"])
        planned_after = int(budget["planned_minutes"]) + urg_min

        fits_in_buffer = planned_after <= net_free
        fits_in_recommended = planned_after <= recommended

        pushed_titles: list[str] = []
        if planned_after > net_free:
            candidates = [
                (idx, t)
                for idx, t in enumerate(self.state.tasks)
                if t.status not in ("done", "deferred")
            ]
            order = sorted(
                candidates,
                key=lambda pair: (OVERFLOW_PRIORITY.get(pair[1].profile, 1), -pair[0]),
            )
            excess = planned_after - net_free
            for _idx, t in order:
                if excess <= 0:
                    break
                pushed_titles.append(t.title)
                excess -= t.remaining_planned_minutes()

        if fits_in_recommended:
            summary = _("Fits within recommended budget (+{m} min).").format(m=urg_min)
        elif fits_in_buffer:
            summary = _("Fits within buffer margin.")
        elif pushed_titles:
            summary = _("Impact: {tasks} moves to tomorrow.").format(tasks=", ".join(pushed_titles[:2]))
        else:
            summary = _("Projected overflow of {m} min.").format(m=planned_after - net_free)

        return {
            "fits_in_recommended": fits_in_recommended,
            "fits_in_buffer": fits_in_buffer,
            "pushed_tasks": pushed_titles,
            "planned_after": planned_after,
            "net_free_minutes": net_free,
            "summary": summary,
        }

    def insert_urgent_task(
        self,
        title: str,
        minutes: int = 30,
        note_for_active: str = "",
        coupure_active: bool = False,
        film_active: bool = False,
    ) -> TaskItem:
        now = self._now()
        active = self.get_active_task()
        if active is not None:
            self._save_resume_note(active, note_for_active, now)
            active.status = "paused"
            active.ignition_active = False
            active.session_actual_seconds = 0.0
            self.state.interrupted_task_id = active.id
        task = self.add_task(
            title=title.strip() or _("Urgent interrupt"),
            profile="urgent",
            estimated_minutes=max(5, int(minutes)),
            start_now=True,
            coupure_active=coupure_active,
            film_active=film_active,
        )
        return task

    def add_carry_over_for_tomorrow(self, title: str) -> TaskItem:
        """Repli quand features.reservoir est OFF : ajoute directement dans carry_over."""
        task = TaskItem(
            id=uuid.uuid4().hex[:8],
            title=title.strip() or _("Task"),
            profile="focus",
            estimated_minutes=30,
            status="pending",
            budget_remaining_seconds=1800.0,
            target_date=(self._now().date() + timedelta(days=1)).isoformat(),
        ).normalized()
        self.state.carry_over.append(task)
        self._persist()
        return task

    def defer_all_remaining_to_tomorrow(self) -> tuple[int, str]:
        """Reporte en 1 clic toutes les tâches restantes non terminées vers demain (idempotent)."""
        now = self._now()
        existing_carry_ids = {t.id for t in self.state.carry_over}
        existing_carry_sources = {t.source_task_id for t in self.state.carry_over if t.source_task_id}
        count = 0
        for task in list(self.state.tasks):
            if task.is_quick_timer or task.is_routine:
                continue
            if task.status not in ("pending", "active", "paused", "overtime"):
                continue
            task.ignition_active = False
            task.status = "deferred"
            task.projected_overflow = False
            task.session_actual_seconds = 0.0
            self._sync_task_to_reservoir(task, outcome="defer", resume_note=task.resume_note, increment_deferred=True)
            if task.id not in existing_carry_ids and (not task.source_task_id or task.source_task_id not in existing_carry_sources):
                carried = TaskItem.from_dict(task.to_dict())
                carried.status = "pending"
                carried.deferred_days += 1
                carried.t5_notified = False
                carried.t0_notified = False
                carried.last_overtime_reminder_sec = 0.0
                carried.budget_remaining_seconds = max(60.0, carried.budget_remaining_seconds or carried.estimated_minutes * 60.0)
                self.state.carry_over.append(carried)
                existing_carry_ids.add(carried.id)
                if carried.source_task_id:
                    existing_carry_sources.add(carried.source_task_id)
            count += 1
        self.state.paused_task_id = None
        self.state.pause_reason = None
        self.compute_budget(now)
        self._persist()
        if count == 0:
            return 0, _("No remaining tasks to defer.")
        return count, _("📅 {n} task(s) deferred to tomorrow.").format(n=count)

    def pause_active_task(self, reason: str = "manual") -> TaskItem | None:
        active = self.get_active_task()
        if active is None:
            return None
        active.status = "paused"
        self.state.pause_reason = reason
        self.state.paused_task_id = active.id
        self._persist()
        return active

    def resume_paused_task(
        self,
        task_id: str | None = None,
        coupure_active: bool = False,
        film_active: bool = False,
    ) -> tuple[bool, str]:
        target = self._get_task(task_id or self.state.paused_task_id)
        if target is None:
            paused = [t for t in self.state.tasks if t.status == "paused"]
            target = paused[0] if paused else None
        if target is None:
            return False, _("No paused task to resume.")
        target.status = "overtime" if target.budget_remaining_seconds <= 0 else "active"
        target.session_actual_seconds = 0.0
        self.state.pause_reason = None
        self.state.paused_task_id = None
        self._clear_afk_state()
        self._last_mono = self.monotonic_clock()
        self._persist()
        self._switch_and_open_for_task(target, coupure_active=coupure_active, film_active=film_active)
        return True, _("Resumed: {title}").format(title=target.title)

    def complete_task(self, task_id: str | None = None, resume_note: str = "") -> tuple[bool, str]:
        now = self._now()
        target = self._get_task(task_id) if task_id else self.get_active_task()
        if target is None:
            return False, _("No active task to complete.")
        self._save_resume_note(target, resume_note, now)
        target.status = "done"
        target.projected_overflow = False
        target.session_actual_seconds = 0.0
        target.ignition_active = False
        self._sync_task_to_reservoir(target, outcome="done", resume_note=resume_note, increment_deferred=False)
        self._emit_completion_log(target)
        if self.state.paused_task_id == target.id:
            self.state.paused_task_id = None
            self.state.pause_reason = None
        if self.state.afk_pending_task_id == target.id:
            self._clear_afk_state()
        self.compute_budget(now)
        self._persist()
        return True, _("✅ Completed: {title}").format(title=target.title)

    def finish_multisession_block(self, task_id: str | None = None, resume_note: str = "") -> tuple[bool, str]:
        """Close today's block of a multi-session task without marking it done or bumping deferred_days."""
        now = self._now()
        target = self._get_task(task_id) if task_id else self.get_active_task()
        if target is None:
            return False, _("No active task.")
        self._save_resume_note(target, resume_note, now)
        target.status = "done"
        target.projected_overflow = False
        target.session_actual_seconds = 0.0
        self._sync_task_to_reservoir(target, outcome="block_done", resume_note=resume_note, increment_deferred=False)
        if self.state.paused_task_id == target.id:
            self.state.paused_task_id = None
            self.state.pause_reason = None
        if self.state.afk_pending_task_id == target.id:
            self._clear_afk_state()
        self.compute_budget(now)
        self._persist()
        return True, _("⏭️ Block finished (to continue): {title}").format(title=target.title)

    def park_task_later_today(self, task_id: str, resume_note: str = "") -> tuple[bool, str]:
        now = self._now()
        target = self._get_task(task_id)
        if target is None:
            return False, _("Task not found.")
        self._save_resume_note(target, resume_note, now)
        target.status = "pending"
        target.session_actual_seconds = 0.0
        self._sync_task_to_reservoir(target, outcome="later", resume_note=resume_note, increment_deferred=False)
        if self.state.paused_task_id == target.id:
            self.state.paused_task_id = None
            self.state.pause_reason = None
        self.state.tasks = [t for t in self.state.tasks if t.id != target.id] + [target]
        self.compute_budget(now)
        self._persist()
        return True, _("↩️ Parked for later today: {title}").format(title=target.title)

    def defer_task(self, task_id: str, resume_note: str = "") -> tuple[bool, str]:
        now = self._now()
        target = self._get_task(task_id)
        if target is None:
            return False, _("Task not found.")
        self._save_resume_note(target, resume_note, now)
        target.status = "deferred"
        target.projected_overflow = False
        target.session_actual_seconds = 0.0
        self._sync_task_to_reservoir(target, outcome="defer", resume_note=resume_note, increment_deferred=True)
        if self.state.paused_task_id == target.id:
            self.state.paused_task_id = None
            self.state.pause_reason = None
        self.compute_budget(now)
        self._persist()
        return True, _("📅 Deferred to tomorrow: {title}").format(title=target.title)

    def extend_active_task(self, minutes: int | None = None, task_id: str | None = None) -> tuple[bool, str]:
        target = self._get_task(task_id) if task_id else self.get_active_task()
        if target is None:
            target = self._get_task(self.state.paused_task_id)
        if target is None:
            return False, _("No active task to extend.")

        if target.profile == "reportable":
            if target.reportable_grace_used:
                return False, _("The one-time +5 min grace extension for this deferrable task has already been used.")
            add_min = 5
            target.reportable_grace_used = True
        elif target.profile == "focus":
            add_min = int(minutes) if minutes is not None else 10
        else:
            add_min = int(minutes) if minutes is not None else 15

        add_min = max(1, add_min)
        target.budget_remaining_seconds = add_min * 60.0
        target.overtime_seconds = 0.0
        target.t0_notified = False
        target.t5_notified = False
        target.last_overtime_reminder_sec = 0.0
        target.snooze_count += 1
        target.status = "active"
        self.state.free_day = False
        self.state.pause_reason = None
        self.state.paused_task_id = None
        self._last_mono = self.monotonic_clock()
        self.compute_budget(self._now())
        self._persist()

        suffix = ""
        if target.profile == "focus" and target.snooze_count >= 2:
            suffix = _(" (defer #{n})").format(n=target.snooze_count)
        elif target.profile == "reportable":
            suffix = _(" (one-time grace used)")
        return True, _("+{m} min on '{title}'{suffix}.").format(
            m=add_min, title=target.title, suffix=suffix
        )

    def reorder_task(self, task_id: str, delta: int) -> bool:
        idx = next((i for i, t in enumerate(self.state.tasks) if t.id == task_id), -1)
        if idx < 0:
            return False
        new_idx = max(0, min(len(self.state.tasks) - 1, idx + delta))
        if new_idx == idx:
            return False
        task = self.state.tasks.pop(idx)
        self.state.tasks.insert(new_idx, task)
        self.compute_budget(self._now())
        self._persist()
        return True

    def update_task_profile(self, task_id: str, profile: str) -> bool:
        target = self._get_task(task_id)
        if target is None or profile not in VALID_PROFILES:
            return False
        target.profile = profile
        self.compute_budget(self._now())
        self._persist()
        return True

    def delete_task(self, task_id: str) -> bool:
        before = len(self.state.tasks)
        self.state.tasks = [t for t in self.state.tasks if t.id != task_id]
        if len(self.state.tasks) == before:
            return False
        if self.state.paused_task_id == task_id:
            self.state.paused_task_id = None
            self.state.pause_reason = None
        if self.state.buffer_next_task_id == task_id:
            self.cancel_buffer()
        self.compute_budget(self._now())
        self._persist()
        return True

    def import_carry_over(self, task_id: str) -> bool:
        item = next((t for t in self.state.carry_over if t.id == task_id), None)
        if item is None:
            return False
        self.state.carry_over = [t for t in self.state.carry_over if t.id != task_id]
        item.status = "pending"
        item.t5_notified = False
        item.t0_notified = False
        item.last_overtime_reminder_sec = 0.0
        item.budget_remaining_seconds = max(60.0, item.budget_remaining_seconds or item.estimated_minutes * 60.0)
        self.state.tasks.append(item)
        self.compute_budget(self._now())
        self._persist()
        return True

    def dismiss_carry_over(self, task_id: str) -> bool:
        before = len(self.state.carry_over)
        self.state.carry_over = [t for t in self.state.carry_over if t.id != task_id]
        if len(self.state.carry_over) == before:
            return False
        self._persist()
        return True

    def set_free_day(self, enabled: bool) -> None:
        self.state.free_day = bool(enabled)
        if enabled:
            self.state.morning_prompt_shown = True
        self._persist()

    def set_isolation(self, enabled: bool) -> None:
        self.state.isolation_enabled = bool(enabled)
        self._persist()

    def set_manual_busy_minutes(self, minutes: int) -> None:
        self.state.manual_busy_minutes = max(0, int(minutes))
        self.compute_budget(self._now())
        self._persist()

    def set_all_day_blocked(self, blocked: bool) -> None:
        self.state.all_day_blocked = bool(blocked)
        self.compute_budget(self._now())
        self._persist()

    # ---------------- Tampon de transition ----------------

    def start_buffer(
        self,
        next_task_id: str,
        from_task_id: str | None = None,
        from_action: str | None = None,  # "done" | "later" | "defer"
        resume_note: str = "",
        coupure_active: bool = False,
        film_active: bool = False,
    ) -> tuple[bool, str]:
        next_task = self._get_task(next_task_id)
        if next_task is None:
            return False, _("Next task not found.")

        if from_task_id and from_action:
            if from_action == "done":
                self.complete_task(from_task_id, resume_note=resume_note)
            elif from_action == "block_done":
                self.finish_multisession_block(from_task_id, resume_note=resume_note)
            elif from_action == "defer":
                self.defer_task(from_task_id, resume_note=resume_note)
            elif from_action == "later":
                self.park_task_later_today(from_task_id, resume_note=resume_note)
        elif from_task_id:
            t_from = self._get_task(from_task_id)
            if t_from is not None:
                self._save_resume_note(t_from, resume_note, self._now())
                if t_from.status in ("active", "overtime"):
                    t_from.status = "paused"

        if self._can_do_isolation_actions(coupure_active=coupure_active, film_active=film_active):
            ws_count = self.backend.get_workspace_count()
            current_ws = self.backend.get_current_workspace()
            next_ws = self._context_workspace(next_task.context_name)
            target_ws: int | None
            if next_ws is not None and 0 <= next_ws < ws_count and next_ws != current_ws:
                target_ws = next_ws
            else:
                target_ws = select_neutral_workspace(current_ws, ws_count)
            if target_ws is not None:
                self.backend.switch_workspace(target_ws)

        buffer_sec = max(60.0, self.config.day_plan.buffer_minutes * 60.0)
        self.state.buffer_active = True
        self.state.buffer_remaining_seconds = buffer_sec
        self.state.buffer_next_task_id = next_task.id
        self._last_mono = self.monotonic_clock()
        self._persist()
        return True, _("☕ {m} min buffer — next: {title}").format(
            m=self.config.day_plan.buffer_minutes, title=next_task.title
        )

    def skip_buffer_and_start_now(
        self,
        coupure_active: bool = False,
        film_active: bool = False,
    ) -> tuple[bool, str]:
        if not self.state.buffer_active or not self.state.buffer_next_task_id:
            return False, _("No active buffer.")
        next_id = self.state.buffer_next_task_id
        self.state.buffer_active = False
        self.state.buffer_remaining_seconds = 0.0
        self.state.buffer_next_task_id = None
        return self.start_task(next_id, coupure_active=coupure_active, film_active=film_active)

    def cancel_buffer(self) -> None:
        self.state.buffer_active = False
        self.state.buffer_remaining_seconds = 0.0
        self.state.buffer_next_task_id = None
        self._persist()

    # ---------------- Veille / Arrêt / AFK ----------------

    def on_prepare_for_sleep(self) -> None:
        if self.get_active_task() is not None:
            self.pause_active_task(reason="sleep")
        self._last_mono = None

    def on_shutdown(self) -> None:
        if self.get_active_task() is not None:
            self.pause_active_task(reason="shutdown")
        self._last_mono = None

    def resolve_afk(
        self,
        choice: str,  # "ignore" | "credit" | "sas"
        coupure_active: bool = False,
        film_active: bool = False,
    ) -> tuple[bool, str]:
        task = self._get_task(self.state.afk_pending_task_id)
        away_sec = self.state.afk_pending_seconds
        self._clear_afk_state()
        if task is None:
            self._persist()
            return False, _("No pending AFK pause.")

        away_min = max(1, int(round(away_sec / 60.0)))
        if choice == "ignore":
            if not coupure_active and not film_active:
                self.resume_paused_task(task.id, coupure_active=coupure_active, film_active=film_active)
            else:
                self._persist()
            return True, _("Pause kept ({m} min ignored on '{title}').").format(m=away_min, title=task.title)

        if choice == "credit":
            task.actual_seconds += away_sec
            if task.budget_remaining_seconds >= away_sec:
                task.budget_remaining_seconds -= away_sec
                task.status = "active" if not (coupure_active or film_active) else "paused"
            else:
                surplus = away_sec - task.budget_remaining_seconds
                task.budget_remaining_seconds = 0.0
                task.overtime_seconds += surplus
                task.status = "overtime" if not (coupure_active or film_active) else "paused"
            if task.status in ("active", "overtime"):
                self.state.pause_reason = None
                self.state.paused_task_id = None
                self._last_mono = self.monotonic_clock()
            self.compute_budget(self._now())
            self._persist()
            return True, _("+{m} min off-screen credited to '{title}'.").format(m=away_min, title=task.title)

        # "sas": leave task paused for opening the Sas
        self._persist()
        return True, _("Opening Transition Sas for '{title}'.").format(title=task.title)

    # ---------------- Profile notifications ----------------

    def _overtime_actions_for(self, task: TaskItem) -> list[tuple[str, str]]:
        if task.profile == "urgent":
            return [
                ("open_sas", _("Open Sas")),
                ("task_extend_15", _("+15 min")),
                ("task_done", _("✅ Done")),
            ]
        if task.profile == "focus":
            return [
                ("open_sas", _("Open Sas")),
                ("task_extend_10", _("+10 min")),
                ("task_done", _("✅ Done")),
            ]
        actions: list[tuple[str, str]] = [("open_sas", _("Open Sas"))]
        if not task.reportable_grace_used:
            actions.append(("task_extend_5", _("+5 min (wrap up)")))
        actions.append(("task_done", _("✅ Done")))
        return actions

    def _notify_t0(self, task: TaskItem) -> None:
        emoji = PROFILE_EMOJI.get(task.profile, "🟡")
        if task.profile == "urgent":
            body = _("Elastic cap reached. No automatic reminders — timer keeps counting.")
            urgency = "normal"
        elif task.profile == "focus":
            extra = _(" (defer #{n})").format(n=task.snooze_count) if task.snooze_count >= 2 else ""
            body = _("Soft cap reached{extra}. Gentle reminder every 10 min.").format(extra=extra)
            urgency = "normal"
        else:
            body = _("Strict cap reached. One-time +5 min grace to wrap up or park cleanly.")
            urgency = "critical"
        self.backend.notify(
            _("{emoji} Time is up: {title}").format(emoji=emoji, title=task.title),
            body,
            urgency=urgency,
            persistent=True,
            actions=self._overtime_actions_for(task),
        )

    def _maybe_notify_overtime_repeat(self, task: TaskItem) -> None:
        if task.profile == "urgent":
            return
        interval = 600.0 if task.profile == "focus" else 300.0
        if task.overtime_seconds - task.last_overtime_reminder_sec < interval:
            return
        task.last_overtime_reminder_sec = task.overtime_seconds
        emoji = PROFILE_EMOJI.get(task.profile, "🟡")
        over_min = max(1, int(task.overtime_seconds // 60.0))
        if task.profile == "focus":
            extra = _(" · defer #{n}").format(n=task.snooze_count) if task.snooze_count >= 2 else ""
            title = _("{emoji} +{m} min on {title}{extra}").format(
                emoji=emoji, m=over_min, title=task.title, extra=extra
            )
            body = _("Want to park this task or extend by 10 min?")
            urgency = "normal"
        else:
            title = _("{emoji} +{m} min (deferrable): {title}").format(
                emoji=emoji, m=over_min, title=task.title
            )
            body = _("Protect the rest of your day: open the Sas to park or finish.")
            urgency = "critical"
        self.backend.notify(
            title,
            body,
            urgency=urgency,
            persistent=True,
            actions=self._overtime_actions_for(task),
        )

    def _maybe_send_morning_prompt(
        self,
        now: datetime,
        coupure_active: bool,
        film_active: bool,
        screensaver_active: bool,
        idle_seconds: float | None,
    ) -> None:
        if not self.config.day_plan.enabled or self.state.free_day or self.state.morning_prompt_shown:
            return
        if now.weekday() not in self.config.day_plan.workdays:
            return
        if self.state.tasks:
            return
        if coupure_active or film_active or screensaver_active:
            return
        if idle_seconds is not None and idle_seconds >= 60.0:
            return
        try:
            if self.backend.is_media_active():
                return
        except Exception:
            pass

        self.state.morning_prompt_shown = True
        self._persist()
        budget = self.compute_budget(now)
        rec = budget["recommended_minutes"]
        hours, mins = divmod(rec, 60)
        budget_txt = f"{hours}h{mins:02d}" if hours else f"{mins} min"
        self.backend.notify(
            _("📋 Day Plan"),
            _("Recommended plannable time before your break: {budget}.").format(budget=budget_txt),
            urgency="low",
            persistent=False,
            actions=[
                ("open_plan", _("📋 Open Day Plan")),
                ("free_day", _("🔋 Free day")),
            ],
        )

    # ---------------- Tick principal ----------------

    def tick(
        self,
        coupure_active: bool = False,
        film_active: bool = False,
        screensaver_active: bool = False,
        idle_seconds: float | None = None,
    ) -> dict:
        now = self._now()
        mono = self.monotonic_clock()
        self._check_date_rollover(now)

        if self._last_mono is None:
            dt = 0.0
        else:
            dt = max(0.0, min(mono - self._last_mono, MAX_DT_SECONDS))
        self._last_mono = mono

        changed = False

        # 1. Pause / Reprise automatique liée aux Coupures et ScreenSaver
        active = self.get_active_task()
        if (coupure_active or screensaver_active) and active is not None:
            reason = "coupure" if coupure_active else "screensaver"
            self.pause_active_task(reason=reason)
            active = None
            changed = True
        elif (
            not coupure_active
            and not screensaver_active
            and active is None
            and self.state.paused_task_id is not None
        ):
            if self.state.pause_reason == "coupure":
                # Règle Mode Film : ne JAMAIS reprendre automatiquement si Mode Film est actif.
                if not film_active:
                    self.resume_paused_task(
                        self.state.paused_task_id,
                        coupure_active=False,
                        film_active=False,
                    )
                    active = self.get_active_task()
                    changed = True
            elif self.state.pause_reason == "screensaver":
                self.resume_paused_task(
                    self.state.paused_task_id,
                    coupure_active=False,
                    film_active=film_active,
                )
                active = self.get_active_task()
                changed = True

        # 2. Gestion AFK (inhibée si média/visio, Coupure, Mode Film ou ScreenSaver)
        afk_minutes = self.config.day_plan.afk_pause_minutes
        media_active = False
        try:
            media_active = bool(self.backend.is_media_active())
        except Exception:
            media_active = False

        if (
            active is not None
            and afk_minutes > 0
            and idle_seconds is not None
            and not coupure_active
            and not film_active
            and not screensaver_active
            and not media_active
            and idle_seconds >= afk_minutes * 60.0
        ):
            rollback = min(float(idle_seconds), active.session_actual_seconds, active.actual_seconds)
            if rollback > 0.0:
                active.actual_seconds = max(0.0, active.actual_seconds - rollback)
                active.session_actual_seconds = max(0.0, active.session_actual_seconds - rollback)
                if active.overtime_seconds >= rollback:
                    active.overtime_seconds -= rollback
                else:
                    rest = rollback - active.overtime_seconds
                    active.overtime_seconds = 0.0
                    active.budget_remaining_seconds = min(
                        active.estimated_minutes * 60.0,
                        active.budget_remaining_seconds + rest,
                    )
                if active.budget_remaining_seconds > 0 and active.status == "overtime":
                    active.t0_notified = False
            active.status = "paused"
            self.state.pause_reason = "afk"
            self.state.paused_task_id = active.id
            self.state.afk_pending_task_id = active.id
            self.state.afk_rollback_seconds = rollback
            self.state.afk_pending_seconds = rollback
            self.state.afk_paused_at = now.isoformat()
            self.state.afk_prompt_sent = False
            active = None
            changed = True

        elif self.state.afk_pending_task_id is not None and idle_seconds is not None:
            if not self.state.afk_prompt_sent:
                if idle_seconds >= AFK_RETURN_THRESHOLD_SECONDS:
                    if self.state.afk_paused_at:
                        try:
                            paused_dt = ensure_local_aware(datetime.fromisoformat(self.state.afk_paused_at))
                            extra = max(0.0, (now - paused_dt).total_seconds())
                            self.state.afk_pending_seconds = self.state.afk_rollback_seconds + extra
                        except ValueError:
                            pass
                else:
                    # L'utilisateur vient de revenir : envoi de la notif neutre à 3 boutons
                    afk_task = self._get_task(self.state.afk_pending_task_id)
                    self.state.afk_prompt_sent = True
                    changed = True
                    if afk_task is not None and not coupure_active:
                        mins = max(1, int(round(self.state.afk_pending_seconds / 60.0)))
                        self.backend.notify(
                            _("Welcome back? ({m} min idle)").format(m=mins),
                            _("'{title}' was paused automatically.").format(title=afk_task.title),
                            urgency="normal",
                            persistent=True,
                            actions=[
                                ("afk_ignore", _("⏸ Keep paused (ignore {m}m)").format(m=mins)),
                                ("afk_credit", _("📝 Off-screen (+{m}m)").format(m=mins)),
                                ("afk_sas", _("🔀 Open Sas")),
                            ],
                        )

        # 3. Tampon de transition (3 min)
        if self.state.buffer_active and not (coupure_active or screensaver_active):
            self.state.buffer_remaining_seconds = max(0.0, self.state.buffer_remaining_seconds - dt)
            changed = True
            if self.state.buffer_remaining_seconds <= 0.0 and self.state.buffer_next_task_id:
                next_id = self.state.buffer_next_task_id
                next_task = self._get_task(next_id)
                self.state.buffer_active = False
                self.state.buffer_remaining_seconds = 0.0
                self.state.buffer_next_task_id = None
                if next_task is not None:
                    self.start_task(next_id, coupure_active=coupure_active, film_active=film_active)
                    self.backend.notify(
                        _("▶ Let's go: {title}").format(title=next_task.title),
                        _("{m} min block started after the buffer.").format(m=next_task.estimated_minutes),
                        urgency="normal",
                        persistent=False,
                    )

        # 4. Décompte actif de la tâche en cours
        active = self.get_active_task()
        if active is not None and dt > 0.0 and not self.state.free_day:
            active.actual_seconds += dt
            active.session_actual_seconds += dt
            if active.status == "active":
                active.budget_remaining_seconds = max(0.0, active.budget_remaining_seconds - dt)

                # Amorçage « Juste 5 min » (ne passe jamais en overtime à cause des 5 min)
                if active.ignition_active:
                    if not active.ignition_t0_notified:
                        active.ignition_remaining_seconds = max(0.0, active.ignition_remaining_seconds - dt)
                        if active.ignition_remaining_seconds <= 0.0:
                            active.ignition_t0_notified = True
                            active.ignition_awaiting_grace_seconds = float(
                                self.config.day_plan.ignition_auto_continue_seconds
                            )
                            changed = True
                            rem_min = max(1, int((active.budget_remaining_seconds + 59.0) // 60.0))
                            self.backend.notify(
                                _("🚀 {m} min spent on '{title}' — you're rolling!").format(
                                    m=self.config.day_plan.ignition_minutes, title=active.title
                                ),
                                _("With no action, the block continues silently ({rem} min left).").format(
                                    rem=rem_min
                                ),
                                urgency="low",
                                persistent=False,
                                actions=[
                                    ("ignition_continue", _("▶ Continue ({m}m)").format(m=rem_min)),
                                    ("open_sas", _("🔀 Open Sas")),
                                    ("task_done", _("✅ Done")),
                                ],
                            )
                    else:
                        active.ignition_awaiting_grace_seconds = max(0.0, active.ignition_awaiting_grace_seconds - dt)
                        if active.ignition_awaiting_grace_seconds <= 0.0:
                            active.ignition_active = False
                            changed = True

                t5_sec = self.config.day_plan.task_t5_minutes * 60.0
                if (
                    not active.ignition_active
                    and t5_sec > 0
                    and not active.t5_notified
                    and 0.0 < active.budget_remaining_seconds <= t5_sec
                ):
                    active.t5_notified = True
                    changed = True
                    rem_min = max(1, int((active.budget_remaining_seconds + 59.0) // 60.0))
                    self.backend.notify(
                        _("Block '{title}' ends in {m} min").format(title=active.title, m=rem_min),
                        _("Prepare your stopping point."),
                        urgency="low",
                        persistent=False,
                    )
                if active.budget_remaining_seconds <= 0.0 and not active.ignition_active:
                    active.status = "overtime"
                    changed = True
                    if not active.t0_notified:
                        active.t0_notified = True
                        active.last_overtime_reminder_sec = 0.0
                        self._notify_t0(active)
            elif active.status == "overtime":
                active.overtime_seconds += dt
                self._maybe_notify_overtime_repeat(active)

        # 4b. Notification discrète du micro-bilan du soir (T-8 à T-5 avant coupure >= 16h00)
        if (
            self.config.features.evening_recap
            and not self.state.evening_recap_notified
            and not coupure_active
            and not film_active
            and not self.state.free_day
            and not media_active
            and any(t.status == "done" or t.actual_seconds > 0 for t in self.state.tasks)
        ):
            cutoff_thresh = datetime.combine(now.date(), time(DAY_END_CUTOFF_HOUR, 0), tzinfo=now.tzinfo)
            eve_candidates = [
                e for e in self.coupure_events if e.start.date() == now.date() and e.start >= cutoff_thresh
            ]
            if eve_candidates:
                eve_candidates.sort(key=lambda e: e.start)
                sec_until = (eve_candidates[0].start - now).total_seconds()
                if 5 * 60 <= sec_until <= 8 * 60:
                    self.state.evening_recap_notified = True
                    changed = True
                    self.backend.notify(
                        _("🌅 Evening micro-recap (30 s)"),
                        _("Want to do a quick check-in before your break?"),
                        urgency="low",
                        persistent=False,
                        actions=[
                            ("open_recap", _("🌅 30s recap")),
                            ("defer_remaining", _("📅 Defer remaining")),
                        ],
                    )

        # 5. Notification matinale éventuelle (au plus 1 fois par jour ouvré)
        self._maybe_send_morning_prompt(
            now=now,
            coupure_active=coupure_active,
            film_active=film_active,
            screensaver_active=screensaver_active,
            idle_seconds=idle_seconds,
        )

        if changed:
            self._persist()

        return self.get_status(now)

    def get_status(self, now: datetime | None = None) -> dict:
        ref = ensure_local_aware(now or self._now())
        budget = self.compute_budget(ref)
        active = self.get_active_task()
        buffer_next = self._get_task(self.state.buffer_next_task_id) if self.state.buffer_active else None
        paused = self._get_task(self.state.paused_task_id) if self.state.paused_task_id else None
        next_pending = self.get_pending_tasks(limit=1)

        return {
            "enabled": self.config.day_plan.enabled,
            "plan_date": self.state.plan_date,
            "free_day": self.state.free_day,
            "isolation_enabled": self.state.isolation_enabled,
            "pause_reason": self.state.pause_reason,
            "active_task": active.to_dict() if active else None,
            "paused_task": paused.to_dict() if paused else None,
            "next_task": next_pending[0].to_dict() if next_pending else None,
            "tasks": [t.to_dict() for t in self.state.tasks],
            "carry_over": [t.to_dict() for t in self.state.carry_over],
            "buffer_active": self.state.buffer_active,
            "buffer_remaining_seconds": self.state.buffer_remaining_seconds,
            "buffer_next_task": buffer_next.to_dict() if buffer_next else None,
            "afk_pending_task_id": self.state.afk_pending_task_id,
            "afk_pending_seconds": self.state.afk_pending_seconds,
            "busy_last_sync": self.busy_last_sync.isoformat() if self.busy_last_sync else None,
            "busy_sync_error": self.busy_sync_error,
            "interrupted_task_id": self.state.interrupted_task_id,
            "budget": budget,
        }
