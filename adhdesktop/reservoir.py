"""Moteur pur du Réservoir de tâches, Modèles 1-clic et Récurrences singleton (XDG Data)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
import json
import logging
import os
from pathlib import Path
import tempfile
from typing import Callable
import uuid

from adhdesktop.config import Config, TASKS_DATA_PATH, ThemeConfig
from adhdesktop.i18n import _

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
BUCKET_TO_MINUTES = {
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "2h+": 120,
}
VALID_RESERVOIR_STATUSES = ("inbox", "open", "in_progress", "waiting", "done", "archived")
ACTIVE_SINGLETON_STATUSES = ("inbox", "open", "in_progress", "waiting")
VALID_PROFILES = ("urgent", "focus", "reportable")
VALID_ENERGIES = ("high", "low")


@dataclass
class ReservoirTask:
    id: str
    title: str
    theme: str | None = None
    nature: str = "pro"  # "pro" | "domestic"
    status: str = "open"  # "inbox" | "open" | "in_progress" | "waiting" | "done" | "archived"
    target_date: str | None = None
    due_date: str | None = None
    not_before: str | None = None
    waiting_for: str = ""
    waiting_followup_date: str | None = None
    estimated_bucket: str | None = None  # "15m" | "30m" | "1h" | "2h+"
    estimated_minutes: int = 30
    energy: str | None = None  # "high" | "low" | None
    next_subtasks: list[str] = field(default_factory=list)
    default_profile: str | None = None  # "urgent" | "focus" | "reportable" | None
    context_name: str | None = None
    resource_uri: str | None = None
    total_actual_seconds: int = 0
    deferred_days: int = 0
    resume_note: str = ""
    recurrence_id: str | None = None
    created_at: str = ""
    completed_at: str | None = None

    def normalized(self) -> "ReservoirTask":
        nat = self.nature if self.nature in ("pro", "domestic") else "pro"
        stat = self.status if self.status in VALID_RESERVOIR_STATUSES else "open"
        bucket = self.estimated_bucket if self.estimated_bucket in BUCKET_TO_MINUTES else None
        est = max(1, int(self.estimated_minutes))
        if bucket and self.estimated_minutes <= 0:
            est = BUCKET_TO_MINUTES[bucket]
        energy = self.energy if self.energy in VALID_ENERGIES else None
        prof = self.default_profile if self.default_profile in VALID_PROFILES else None
        subtasks = [str(s).strip() for s in (self.next_subtasks or []) if str(s).strip()][:10]
        return ReservoirTask(
            id=self.id or uuid.uuid4().hex[:8],
            title=self.title.strip() or _("Task"),
            theme=self.theme.strip() if self.theme else None,
            nature=nat,
            status=stat,
            target_date=self.target_date or None,
            due_date=self.due_date or None,
            not_before=self.not_before or None,
            waiting_for=str(self.waiting_for or "").strip(),
            waiting_followup_date=self.waiting_followup_date or None,
            estimated_bucket=bucket,
            estimated_minutes=est,
            energy=energy,
            next_subtasks=subtasks,
            default_profile=prof,
            context_name=self.context_name.strip() if self.context_name else None,
            resource_uri=self.resource_uri.strip() if self.resource_uri else None,
            total_actual_seconds=max(0, int(self.total_actual_seconds)),
            deferred_days=max(0, int(self.deferred_days)),
            resume_note=str(self.resume_note or ""),
            recurrence_id=self.recurrence_id or None,
            created_at=self.created_at or datetime.now().astimezone().isoformat(),
            completed_at=self.completed_at or None,
        )

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ReservoirTask":
        bucket = data.get("estimated_bucket") or None
        default_est = BUCKET_TO_MINUTES.get(bucket, 30) if bucket else 30
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:8]),
            title=str(data.get("title") or _("Task")),
            theme=data.get("theme") or None,
            nature=str(data.get("nature") or "pro"),
            status=str(data.get("status") or "open"),
            target_date=data.get("target_date") or None,
            due_date=data.get("due_date") or None,
            not_before=data.get("not_before") or None,
            waiting_for=str(data.get("waiting_for") or ""),
            waiting_followup_date=data.get("waiting_followup_date") or None,
            estimated_bucket=bucket,
            estimated_minutes=int(data.get("estimated_minutes", default_est)),
            energy=data.get("energy") or None,
            next_subtasks=list(data.get("next_subtasks") or []),
            default_profile=data.get("default_profile") or None,
            context_name=data.get("context_name") or None,
            resource_uri=data.get("resource_uri") or None,
            total_actual_seconds=int(data.get("total_actual_seconds", 0)),
            deferred_days=int(data.get("deferred_days", 0)),
            resume_note=str(data.get("resume_note") or ""),
            recurrence_id=data.get("recurrence_id") or None,
            created_at=str(data.get("created_at") or ""),
            completed_at=data.get("completed_at") or None,
        ).normalized()


@dataclass
class TaskTemplate:
    id: str
    name: str
    theme: str | None = None
    default_profile: str = "focus"
    estimated_bucket: str = "30m"
    energy: str | None = None
    context_name: str | None = None
    resource_uri: str | None = None
    next_subtasks: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "TaskTemplate":
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:8]),
            name=str(data.get("name") or _("Template")),
            theme=data.get("theme") or None,
            default_profile=str(data.get("default_profile") or "focus"),
            estimated_bucket=str(data.get("estimated_bucket") or "30m"),
            energy=data.get("energy") or None,
            context_name=data.get("context_name") or None,
            resource_uri=data.get("resource_uri") or None,
            next_subtasks=[str(s) for s in (data.get("next_subtasks") or [])][:3],
        )


@dataclass
class RecurringRule:
    id: str
    name: str
    enabled: bool = True
    theme: str | None = None
    default_profile: str = "reportable"
    estimated_bucket: str = "30m"
    energy: str | None = "low"
    next_subtasks: list[str] = field(default_factory=list)
    mode: str = "after_completion"  # "after_completion" | "calendar_days"
    interval_days: int | None = 4
    weekdays: list[int] = field(default_factory=list)
    next_spawn_date: str | None = None
    last_spawned_date: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "RecurringRule":
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:8]),
            name=str(data.get("name") or _("Recurrence")),
            enabled=bool(data.get("enabled", True)),
            theme=data.get("theme") or None,
            default_profile=str(data.get("default_profile") or "reportable"),
            estimated_bucket=str(data.get("estimated_bucket") or "30m"),
            energy=data.get("energy") or None,
            next_subtasks=[str(s) for s in (data.get("next_subtasks") or [])][:3],
            mode=str(data.get("mode") or "after_completion"),
            interval_days=int(data["interval_days"]) if data.get("interval_days") is not None else None,
            weekdays=sorted({int(d) for d in (data.get("weekdays") or []) if 0 <= int(d) <= 6}),
            next_spawn_date=data.get("next_spawn_date") or None,
            last_spawned_date=data.get("last_spawned_date") or None,
        )


def default_templates() -> list[TaskTemplate]:
    return [
        TaskTemplate(
            id="tpl-deep-work",
            name=_("Deep Work Session"),
            theme=_("Projects"),
            default_profile="focus",
            estimated_bucket="1h",
            energy="high",
            context_name=_("Deep Work"),
            next_subtasks=[
                _("Define 1 clear outcome"),
                _("Work on the core block"),
                _("Write a short resume note"),
            ],
        ),
        TaskTemplate(
            id="tpl-admin-batch",
            name=_("Admin & Email Batch"),
            theme=_("Admin"),
            default_profile="urgent",
            estimated_bucket="30m",
            energy="low",
            context_name=_("Admin"),
            next_subtasks=[
                _("Handle urgent replies first"),
                _("Archive or defer non-urgent items"),
                _("List any pending follow-ups"),
            ],
        ),
        TaskTemplate(
            id="tpl-planning",
            name=_("Project Planning"),
            theme=_("Work"),
            default_profile="focus",
            estimated_bucket="30m",
            energy="high",
            context_name=_("Work"),
            next_subtasks=[
                _("Review current status"),
                _("Break next milestone into 3 steps"),
                _("Pick the first small action"),
            ],
        ),
        TaskTemplate(
            id="tpl-review",
            name=_("Quick Review"),
            theme=_("Personal"),
            default_profile="reportable",
            estimated_bucket="15m",
            energy="low",
            context_name=None,
            next_subtasks=[
                _("Scan open notes and inbox"),
                _("Pick one thing worth doing next"),
                _("Park or archive the rest"),
            ],
        ),
    ]


def default_recurrences() -> list[RecurringRule]:
    return [
        RecurringRule(
            id="rec-laundry",
            name=_("Laundry"),
            enabled=True,
            theme=_("Home"),
            default_profile="reportable",
            estimated_bucket="15m",
            energy="low",
            mode="after_completion",
            interval_days=4,
            next_subtasks=[_("Sort and start the washer")],
        ),
        RecurringRule(
            id="rec-groceries",
            name=_("Groceries"),
            enabled=True,
            theme=_("Home"),
            default_profile="reportable",
            estimated_bucket="1h",
            energy="low",
            mode="after_completion",
            interval_days=5,
            next_subtasks=[_("Check pantry and write list")],
        ),
        RecurringRule(
            id="rec-weekly-reset",
            name=_("Weekly Admin & Inbox Reset"),
            enabled=True,
            theme=_("Admin"),
            default_profile="focus",
            estimated_bucket="30m",
            energy="low",
            mode="calendar_days",
            interval_days=None,
            weekdays=[0],  # Monday
            next_subtasks=[_("Process urgent emails"), _("Triage the rest")],
        ),
    ]


@dataclass
class ReservoirState:
    schema_version: int = SCHEMA_VERSION
    tasks: list[ReservoirTask] = field(default_factory=list)
    templates: list[TaskTemplate] = field(default_factory=list)
    recurrences: list[RecurringRule] = field(default_factory=list)
    defaults_seeded: bool = False
    active_inbox_hashes: list[str] = field(default_factory=list)
    last_inbox_mtime: float | None = None

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "tasks": [t.to_dict() for t in self.tasks],
            "templates": [t.to_dict() for t in self.templates],
            "recurrences": [r.to_dict() for r in self.recurrences],
            "defaults_seeded": self.defaults_seeded,
            "active_inbox_hashes": list(self.active_inbox_hashes),
            "last_inbox_mtime": self.last_inbox_mtime,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ReservoirState":
        return cls(
            schema_version=int(data.get("schema_version", SCHEMA_VERSION)),
            tasks=[ReservoirTask.from_dict(item) for item in data.get("tasks", [])],
            templates=[TaskTemplate.from_dict(item) for item in data.get("templates", [])],
            recurrences=[RecurringRule.from_dict(item) for item in data.get("recurrences", [])],
            defaults_seeded=bool(data.get("defaults_seeded", False)),
            active_inbox_hashes=[str(h) for h in data.get("active_inbox_hashes", [])],
            last_inbox_mtime=float(data["last_inbox_mtime"]) if data.get("last_inbox_mtime") is not None else None,
        )


def save_reservoir(state: ReservoirState, path: Path = TASKS_DATA_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tasks-", suffix=".json.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state.to_dict(), fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return path


def load_reservoir(path: Path = TASKS_DATA_PATH) -> ReservoirState:
    if not path.exists():
        return ReservoirState()
    try:
        return ReservoirState.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except Exception as exc:
        logger.warning("tasks.json illisible (%s) : %s", path, exc)
        return ReservoirState()


def _parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _theme_lookup(themes: list[ThemeConfig], theme_name: str | None) -> ThemeConfig | None:
    if not theme_name:
        return None
    target = theme_name.strip().lower()
    for th in themes:
        if th.name.strip().lower() == target:
            return th
    return None


class ReservoirEngine:
    """Gestion pure du réservoir, modèles, récurrences singleton et Vue Suggestions."""

    def __init__(
        self,
        config: Config,
        state: ReservoirState | None = None,
        state_path: Path | None = None,
        wall_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config
        self.state = state if state is not None else ReservoirState()
        self.state_path = state_path
        self.wall_clock = wall_clock or (lambda: datetime.now().astimezone())
        if not self.state.defaults_seeded:
            if not self.state.templates:
                self.state.templates = default_templates()
            if not self.state.recurrences:
                self.state.recurrences = default_recurrences()
            self.state.defaults_seeded = True
            self._persist()

    def _now(self) -> datetime:
        return self.wall_clock()

    def _today(self, now: datetime | None = None) -> date:
        return (now or self._now()).date()

    def _persist(self) -> None:
        if self.state_path is not None:
            save_reservoir(self.state, self.state_path)

    def update_config(self, config: Config) -> None:
        self.config = config

    def _deduce_nature_and_context(
        self,
        theme: str | None,
        context_name: str | None = None,
        nature: str | None = None,
    ) -> tuple[str, str | None]:
        th_cfg = _theme_lookup(self.config.reservoir.themes, theme)
        resolved_nature = nature if nature in ("pro", "domestic") else (th_cfg.nature if th_cfg else "pro")
        resolved_ctx = context_name or (th_cfg.context_name if th_cfg else None)
        return resolved_nature, resolved_ctx

    def get_task(self, task_id: str | None) -> ReservoirTask | None:
        if not task_id:
            return None
        return next((t for t in self.state.tasks if t.id == task_id), None)

    def add_task(
        self,
        title: str,
        theme: str | None = None,
        nature: str | None = None,
        status: str = "open",
        target_date: str | None = None,
        due_date: str | None = None,
        not_before: str | None = None,
        estimated_bucket: str | None = None,
        estimated_minutes: int | None = None,
        energy: str | None = None,
        next_subtasks: list[str] | None = None,
        default_profile: str | None = None,
        context_name: str | None = None,
        resource_uri: str | None = None,
        recurrence_id: str | None = None,
    ) -> ReservoirTask:
        nat, ctx = self._deduce_nature_and_context(theme, context_name=context_name, nature=nature)
        bucket = estimated_bucket if estimated_bucket in BUCKET_TO_MINUTES else None
        est_min = estimated_minutes if estimated_minutes is not None else (BUCKET_TO_MINUTES[bucket] if bucket else 30)
        task = ReservoirTask(
            id=uuid.uuid4().hex[:8],
            title=title.strip() or _("Task"),
            theme=theme,
            nature=nat,
            status=status,
            target_date=target_date,
            due_date=due_date,
            not_before=not_before,
            estimated_bucket=bucket,
            estimated_minutes=est_min,
            energy=energy,
            next_subtasks=list(next_subtasks or []),
            default_profile=default_profile,
            context_name=ctx,
            resource_uri=resource_uri,
            recurrence_id=recurrence_id,
            created_at=self._now().isoformat(),
        ).normalized()
        self.state.tasks.append(task)
        self._persist()
        return task

    def add_for_tomorrow(
        self,
        title: str,
        theme: str | None = None,
        now: datetime | None = None,
    ) -> ReservoirTask:
        tomorrow = (self._today(now) + timedelta(days=1)).isoformat()
        return self.add_task(title=title, theme=theme, status="open", target_date=tomorrow)

    def promote_inbox_task(
        self,
        task_id: str,
        theme: str | None = None,
        estimated_bucket: str | None = None,
        default_profile: str | None = None,
        energy: str | None = None,
        target_date: str | None = None,
        due_date: str | None = None,
        not_before: str | None = None,
        first_subtask: str | None = None,
    ) -> ReservoirTask | None:
        task = self.get_task(task_id)
        if task is None:
            return None
        if theme is not None:
            task.theme = theme or None
        nat, ctx = self._deduce_nature_and_context(task.theme, context_name=task.context_name)
        task.nature = nat
        task.context_name = ctx
        if estimated_bucket in BUCKET_TO_MINUTES:
            task.estimated_bucket = estimated_bucket
            task.estimated_minutes = BUCKET_TO_MINUTES[estimated_bucket]
        if default_profile in VALID_PROFILES:
            task.default_profile = default_profile
        if energy in VALID_ENERGIES:
            task.energy = energy
        if target_date is not None:
            task.target_date = target_date or None
        if due_date is not None:
            task.due_date = due_date or None
        if not_before is not None:
            task.not_before = not_before or None
        if first_subtask and first_subtask.strip():
            task.next_subtasks = [first_subtask.strip(), *task.next_subtasks][:3]
        task.status = "open"
        self._persist()
        return task

    def delete_task(self, task_id: str) -> bool:
        before = len(self.state.tasks)
        self.state.tasks = [t for t in self.state.tasks if t.id != task_id]
        if len(self.state.tasks) == before:
            return False
        self._persist()
        return True

    def archive_task(self, task_id: str) -> bool:
        task = self.get_task(task_id)
        if task is None:
            return False
        task.status = "archived"
        self._persist()
        return True

    def set_waiting(
        self,
        task_id: str,
        waiting_for: str,
        followup_date: str | None = None,
    ) -> bool:
        task = self.get_task(task_id)
        if task is None:
            return False
        task.status = "waiting"
        task.waiting_for = waiting_for.strip()
        task.waiting_followup_date = followup_date or None
        self._persist()
        return True

    def mark_done(self, task_id: str, now: datetime | None = None) -> bool:
        task = self.get_task(task_id)
        if task is None:
            return False
        ref = now or self._now()
        task.status = "done"
        task.completed_at = ref.isoformat()
        task.deferred_days = 0
        self.on_task_completed(task, ref)
        self._persist()
        return True

    def unstall_with_microstep(self, task_id: str, microstep: str) -> bool:
        task = self.get_task(task_id)
        if task is None:
            return False
        step = microstep.strip()
        if step:
            task.next_subtasks = [step, *task.next_subtasks][:3]
        task.deferred_days = 0
        task.status = "open"
        self._persist()
        return True

    def park_stalled_task(self, task_id: str) -> bool:
        task = self.get_task(task_id)
        if task is None:
            return False
        task.target_date = None
        task.deferred_days = 0
        task.status = "open"
        self._persist()
        return True

    def pick_block_minutes(self, task: ReservoirTask) -> int:
        if task.estimated_bucket == "2h+":
            return self.config.reservoir.default_multisession_block_minutes
        return max(5, int(task.estimated_minutes))

    # ---------------- Modèles 1-clic ----------------

    def add_template(
        self,
        name: str,
        theme: str | None = None,
        default_profile: str = "focus",
        estimated_bucket: str = "30m",
        energy: str | None = None,
        next_subtasks: list[str] | None = None,
    ) -> TaskTemplate:
        _nature, ctx = self._deduce_nature_and_context(theme)
        tpl = TaskTemplate(
            id=uuid.uuid4().hex[:8],
            name=name.strip() or _("Template"),
            theme=theme,
            default_profile=default_profile if default_profile in VALID_PROFILES else "focus",
            estimated_bucket=estimated_bucket if estimated_bucket in BUCKET_TO_MINUTES else "30m",
            energy=energy if energy in VALID_ENERGIES else None,
            context_name=ctx,
            next_subtasks=[s.strip() for s in (next_subtasks or []) if s.strip()][:3],
        )
        self.state.templates.append(tpl)
        self._persist()
        return tpl

    def delete_template(self, template_id: str) -> bool:
        before = len(self.state.templates)
        self.state.templates = [t for t in self.state.templates if t.id != template_id]
        if len(self.state.templates) == before:
            return False
        self._persist()
        return True

    def create_task_from_template(
        self,
        template_id: str,
        custom_title: str | None = None,
    ) -> ReservoirTask | None:
        tpl = next((t for t in self.state.templates if t.id == template_id), None)
        if tpl is None:
            return None
        title = (custom_title or "").strip() or tpl.name
        return self.add_task(
            title=title,
            theme=tpl.theme,
            status="open",
            estimated_bucket=tpl.estimated_bucket,
            estimated_minutes=BUCKET_TO_MINUTES.get(tpl.estimated_bucket, 30),
            energy=tpl.energy,
            next_subtasks=list(tpl.next_subtasks),
            default_profile=tpl.default_profile,
            context_name=tpl.context_name,
            resource_uri=tpl.resource_uri,
        )

    # ---------------- Récurrences singleton ----------------

    def add_recurrence(
        self,
        name: str,
        mode: str = "after_completion",
        interval_days: int | None = 7,
        weekdays: list[int] | None = None,
        theme: str | None = None,
        default_profile: str = "reportable",
        estimated_bucket: str = "30m",
        energy: str | None = "low",
        next_subtasks: list[str] | None = None,
    ) -> RecurringRule:
        rule = RecurringRule(
            id=uuid.uuid4().hex[:8],
            name=name.strip() or _("Recurrence"),
            enabled=True,
            theme=theme,
            default_profile=default_profile if default_profile in VALID_PROFILES else "reportable",
            estimated_bucket=estimated_bucket if estimated_bucket in BUCKET_TO_MINUTES else "30m",
            energy=energy if energy in VALID_ENERGIES else None,
            next_subtasks=[s.strip() for s in (next_subtasks or []) if s.strip()][:3],
            mode=mode if mode in ("after_completion", "calendar_days") else "after_completion",
            interval_days=max(1, int(interval_days)) if interval_days is not None else 7,
            weekdays=sorted({int(d) for d in (weekdays or []) if 0 <= int(d) <= 6}),
        )
        self.state.recurrences.append(rule)
        self._persist()
        return rule

    def set_recurrence_enabled(self, rule_id: str, enabled: bool) -> bool:
        rule = next((r for r in self.state.recurrences if r.id == rule_id), None)
        if rule is None:
            return False
        rule.enabled = bool(enabled)
        self._persist()
        return True

    def delete_recurrence(self, rule_id: str) -> bool:
        before = len(self.state.recurrences)
        self.state.recurrences = [r for r in self.state.recurrences if r.id != rule_id]
        if len(self.state.recurrences) == before:
            return False
        self._persist()
        return True

    def _has_active_instance(self, rule_id: str) -> bool:
        return any(
            t.recurrence_id == rule_id and t.status in ACTIVE_SINGLETON_STATUSES
            for t in self.state.tasks
        )

    def spawn_due_recurrences(self, now: datetime | None = None) -> list[ReservoirTask]:
        """Crée les tâches récurrentes échues en respectant strictement la règle du singleton."""
        today = self._today(now)
        today_str = today.isoformat()
        spawned: list[ReservoirTask] = []
        changed = False

        for rule in self.state.recurrences:
            if not rule.enabled:
                continue
            # Règle absolue du singleton : aucune instance active existante
            if self._has_active_instance(rule.id):
                continue

            should_spawn = False
            if rule.mode == "after_completion":
                nxt = _parse_date(rule.next_spawn_date)
                if nxt is None or today >= nxt:
                    should_spawn = True
            else:  # calendar_days
                if today.weekday() in rule.weekdays and rule.last_spawned_date != today_str:
                    should_spawn = True

            if should_spawn:
                task = self.add_task(
                    title=rule.name,
                    theme=rule.theme,
                    status="open",
                    estimated_bucket=rule.estimated_bucket,
                    estimated_minutes=BUCKET_TO_MINUTES.get(rule.estimated_bucket, 30),
                    energy=rule.energy,
                    next_subtasks=list(rule.next_subtasks),
                    default_profile=rule.default_profile,
                    recurrence_id=rule.id,
                )
                rule.last_spawned_date = today_str
                if rule.mode == "after_completion":
                    rule.next_spawn_date = None
                spawned.append(task)
                changed = True

        if changed:
            self._persist()
        return spawned

    def on_task_completed(self, task: ReservoirTask, now: datetime | None = None) -> None:
        if not task.recurrence_id:
            return
        rule = next((r for r in self.state.recurrences if r.id == task.recurrence_id), None)
        if rule is None or rule.mode != "after_completion":
            return
        today = self._today(now)
        days = max(1, int(rule.interval_days or 1))
        rule.next_spawn_date = (today + timedelta(days=days)).isoformat()

    # ---------------- Vue Suggestions ----------------

    def get_suggestions(
        self,
        now: datetime | None = None,
        exclude_ids: set[str] | None = None,
        nature: str = "all",
        theme: str | None = None,
        energy: str | None = None,
        limit: int = 8,
    ) -> dict:
        today = self._today(now)
        excluded = set(exclude_ids or set())
        suggestions_scored: list[tuple[tuple, dict]] = []
        stalled: list[ReservoirTask] = []

        for task in self.state.tasks:
            if task.status in ("done", "archived", "inbox"):
                continue
            if task.id in excluded:
                continue
            nb = _parse_date(task.not_before)
            if nb is not None and nb > today:
                continue

            if nature in ("pro", "domestic") and task.nature != nature:
                continue
            if theme and (task.theme or "").lower() != theme.lower():
                continue
            if energy in VALID_ENERGIES and task.energy != energy:
                continue

            # Section calme : tâches reportées >= 2 fois (hors attente non échue)
            if task.status in ("open", "in_progress") and task.deferred_days >= 2:
                stalled.append(task)
                continue

            # Waiting : seulement si date de relance <= aujourd'hui
            if task.status == "waiting":
                fw = _parse_date(task.waiting_followup_date)
                if fw is None or fw > today:
                    continue

            due = _parse_date(task.due_date)
            tgt = _parse_date(task.target_date)
            badges: list[str] = []
            recommended_profile = task.default_profile or "focus"

            if due is not None and due <= today + timedelta(days=2):
                tier = 0
                badges.append(_("Due {date}").format(date=due.strftime("%Y-%m-%d")))
                recommended_profile = "urgent"
            elif task.status == "waiting":
                tier = 1
                badges.append(_("🔔 Follow-up"))
            elif task.status == "in_progress":
                tier = 2
                badges.append(_("In progress"))
            elif tgt is not None and tgt <= today + timedelta(days=3):
                tier = 3
                badges.append(_("Target {date}").format(date=tgt.strftime("%Y-%m-%d")))
            else:
                tier = 4

            suggestions_scored.append(
                (
                    (tier, task.created_at),
                    {
                        "task": task,
                        "tier": tier,
                        "badges": badges,
                        "recommended_profile": recommended_profile,
                        "block_minutes": self.pick_block_minutes(task),
                    },
                )
            )

        suggestions_scored.sort(key=lambda pair: pair[0])
        return {
            "suggestions": [entry for _key, entry in suggestions_scored[: max(1, int(limit))]],
            "stalled_tasks": stalled,
        }

    # ---------------- Synchro bidirectionnelle DayPlan -> Reservoir ----------------

    def sync_from_day_plan(
        self,
        source_task_id: str | None,
        actual_seconds: float,
        synced_actual_seconds: int,
        outcome: str,  # "done" | "block_done" | "later" | "defer" | "rollover" | "steps"
        resume_note: str = "",
        increment_deferred: bool = False,
        remaining_subtasks: list[str] | None = None,
        now: datetime | None = None,
    ) -> int:
        """Reverse uniquement le delta de temps réel (zéro double comptage) et met à jour le statut."""
        if not source_task_id:
            return int(actual_seconds)
        task = self.get_task(source_task_id)
        if task is None:
            return int(actual_seconds)

        cur_sec = max(0, int(actual_seconds))
        prev_sec = max(0, int(synced_actual_seconds))
        delta = max(0, cur_sec - prev_sec)
        task.total_actual_seconds += delta

        if resume_note and resume_note.strip():
            task.resume_note = resume_note.strip()

        if remaining_subtasks is not None:
            task.next_subtasks = [str(s).strip() for s in remaining_subtasks if str(s).strip()][:10]

        ref = now or self._now()
        if outcome == "done":
            task.status = "done"
            task.completed_at = ref.isoformat()
            task.deferred_days = 0
            self.on_task_completed(task, ref)
        elif outcome in ("block_done", "later", "defer", "rollover"):
            if task.status not in ("done", "archived"):
                task.status = "in_progress"
            if increment_deferred:
                task.deferred_days += 1

        self._persist()
        return cur_sec

    def get_summary(self) -> dict:
        counts = {"inbox": 0, "open": 0, "in_progress": 0, "waiting": 0, "done": 0, "archived": 0}
        for t in self.state.tasks:
            counts[t.status] = counts.get(t.status, 0) + 1
        return {
            "counts": counts,
            "templates_count": len(self.state.templates),
            "recurrences_count": len(self.state.recurrences),
            "last_inbox_mtime": self.state.last_inbox_mtime,
        }
