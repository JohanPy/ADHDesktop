"""Progressive 'Guided Discovery' system (Welcome + 9 unified 2-day steps) — pure Python."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
import json
import logging
import os
from pathlib import Path
import tempfile
from typing import Callable

from adhdesktop.config import DISCOVERY_STATE_PATH, FeaturesConfig
from adhdesktop.i18n import _

logger = logging.getLogger(__name__)

CADENCE_DAYS = 2
MIN_DAYS_BETWEEN_PROMPTS = 2
DEFAULT_SNOOZE_DAYS = 2
LONG_SNOOZE_DAYS = 7

FEATURE_PACKS: dict[str, dict[str, bool]] = {
    "essential": {
        "ignition_5min": False,
        "subtasks_tunnel": False,
        "quick_capture": False,
        "reservoir": False,
        "notes_bridge": False,
        "templates_recurrences": False,
        "routines_bar": False,
        "evening_recap": False,
        "time_calibration": False,
        "guided_discovery": True,
    },
    "focus": {
        "ignition_5min": True,
        "subtasks_tunnel": True,
        "quick_capture": True,
        "reservoir": False,
        "notes_bridge": False,
        "templates_recurrences": False,
        "routines_bar": False,
        "evening_recap": False,
        "time_calibration": False,
        "guided_discovery": True,
    },
    "all": {
        "ignition_5min": True,
        "subtasks_tunnel": True,
        "quick_capture": True,
        "reservoir": True,
        "notes_bridge": True,
        "templates_recurrences": True,
        "routines_bar": True,
        "evening_recap": True,
        "time_calibration": True,
        "guided_discovery": True,
    },
}


@dataclass(frozen=True)
class DiscoveryStep:
    feature_key: str
    title_msg: str
    order: int
    min_active_days_before_offer: int
    requires: tuple[str, ...]
    short_pitch_msg: str
    why_adhd_msg: str
    how_it_works_msg: str
    try_today_tip_msg: str
    min_completed_logs_for_early_offer: int | None = None

    @property
    def title(self) -> str:
        return _(self.title_msg)

    @property
    def short_pitch(self) -> str:
        return _(self.short_pitch_msg)

    @property
    def why_adhd(self) -> str:
        return _(self.why_adhd_msg)

    @property
    def how_it_works(self) -> str:
        return _(self.how_it_works_msg)

    @property
    def try_today_tip(self) -> str:
        return _(self.try_today_tip_msg)


def _N(text: str) -> str:
    """No-op marker for static translatable messages extracted by gettext."""
    return text


DISCOVERY_STEPS: tuple[DiscoveryStep, ...] = (
    DiscoveryStep(
        feature_key="ignition_5min",
        title_msg=_N("🚀 'Just 5 min' Ignition"),
        order=1,
        min_active_days_before_offer=2,
        requires=(),
        short_pitch_msg=_N("Start a dreaded task with zero pressure: 5 min, then decide."),
        why_adhd_msg=_N(
            "The hardest part is rarely working for 45 minutes — it is getting through the first 2 minutes. "
            "Committing to a tiny block lowers avoidance."
        ),
        how_it_works_msg=_N(
            "• Click '🚀 Just 5 min' next to Start in Day Plan or Sas.\n"
            "• Your full task estimate stays untouched.\n"
            "• At T=0, a calm alert checks in — ignore it to keep flowing."
        ),
        try_today_tip_msg=_N("Start the task you resist most with '🚀 Just 5 min'."),
    ),
    DiscoveryStep(
        feature_key="subtasks_tunnel",
        title_msg=_N("🎯 Tunnel-mode subtasks"),
        order=2,
        min_active_days_before_offer=4,
        requires=(),
        short_pitch_msg=_N("See only the current step in the tray — hide the rest."),
        why_adhd_msg=_N(
            "An oversized task feels vague and blocks action. Showing only the current micro-step "
            "keeps you from scattering attention across everything else."
        ),
        how_it_works_msg=_N(
            "• Write 1 short step per line when adding a task.\n"
            "• The tray shows only step 1/N with a '✅ Step done' action.\n"
            "• Remaining steps sync back if you continue tomorrow."
        ),
        try_today_tip_msg=_N("Break your next task into 3 simple lines and check the first one from the tray."),
    ),
    DiscoveryStep(
        feature_key="quick_capture",
        title_msg=_N("⚡ Quick capture & Urgent interrupt"),
        order=3,
        min_active_days_before_offer=6,
        requires=(),
        short_pitch_msg=_N("One-line bar to park ideas, save for tomorrow, or handle urgencies."),
        why_adhd_msg=_N(
            "An idea or interruption during deep focus derails everything if you have to click through "
            "multiple windows to jot it down or reschedule your day."
        ),
        how_it_works_msg=_N(
            "• Bind `adhdesktop capture` to a global keyboard shortcut.\n"
            "• Send an idea to parking, defer to tomorrow, or start an urgent block.\n"
            "• Urgent interrupts preview which lower-priority task shifts."
        ),
        try_today_tip_msg=_N("Bind `adhdesktop capture` to a keyboard shortcut in Preferences → Planning & Contexts."),
    ),
    DiscoveryStep(
        feature_key="reservoir",
        title_msg=_N("🗂️ Task Backlog & Suggestions View"),
        order=4,
        min_active_days_before_offer=8,
        requires=(),
        short_pitch_msg=_N("Keep long lists out of sight; pick only 3–5 suggestions today."),
        why_adhd_msg=_N(
            "Seeing 40 tasks at once paralyzes decisions. Separating the backlog (external memory) "
            "from today's menu (3 to 5 tasks) cuts mental load."
        ),
        how_it_works_msg=_N(
            "• Store everything by theme (Work, Projects, Admin, Personal, Home).\n"
            "• Tag energy (🧠 fresh / ⚙️ autopilot) and optional dates.\n"
            "• Day Plan surfaces a calm filtered suggestion list."
        ),
        try_today_tip_msg=_N("Add 2 non-today tasks to the Backlog, then pull 1 in via '+ Today'."),
    ),
    DiscoveryStep(
        feature_key="notes_bridge",
        title_msg=_N("📥 Nextcloud Notes bridge (mobile / away)"),
        order=5,
        min_active_days_before_offer=10,
        requires=("reservoir",),
        short_pitch_msg=_N("Capture tasks from your phone into a plain Markdown inbox."),
        why_adhd_msg=_N(
            "An idea that pops up away from your computer gets lost if it waits until evening "
            "or requires a clunky mobile app."
        ),
        how_it_works_msg=_N(
            "• Add a plain line to `inbox-tasks.md` in Nextcloud Notes.\n"
            "• ADHDesktop imports it safely into 'To triage' with no conflicts.\n"
            "• A read-only `tasks-overview.md` stays synced for mobile viewing."
        ),
        try_today_tip_msg=_N("Write a test line in `Notes/Tasks/inbox-tasks.md` and click 'Sync'."),
    ),
    DiscoveryStep(
        feature_key="templates_recurrences",
        title_msg=_N("♻️ 1-click Templates & Singleton Recurrences"),
        order=6,
        min_active_days_before_offer=12,
        requires=("reservoir",),
        short_pitch_msg=_N("Prefilled routines and chores that never pile up overdue."),
        why_adhd_msg=_N(
            "Repeating chores pile up into guilt-inducing 'overdue' lists, and breaking down "
            "recurring work each time drains initiation energy."
        ),
        how_it_works_msg=_N(
            "• Templates prefill theme, duration, and 3 micro-steps in 1 click.\n"
            "• Recurrences create at most one active copy (zero duplicates).\n"
            "• Next interval counts from the day you actually finish it."
        ),
        try_today_tip_msg=_N("Create a task in 1 click from 'Deep Work Session' in the Templates tab."),
    ),
    DiscoveryStep(
        feature_key="routines_bar",
        title_msg=_N("🔁 1-click Routines Bar"),
        order=7,
        min_active_days_before_offer=14,
        requires=(),
        short_pitch_msg=_N("Launch Meal, Break, or Quick Tidy in one click."),
        why_adhd_msg=_N(
            "Eating, resting, or tidying often get skipped during hyperfocus when you have "
            "to type a title and pick a duration."
        ),
        how_it_works_msg=_N(
            "• A compact row appears in Day Plan and in the tray menu.\n"
            "• One click starts 🍽️ Meal (45m), ☕ Break (15m), or 🧹 Quick Tidy (20m).\n"
            "• Routines are excluded from focus calibration stats."
        ),
        try_today_tip_msg=_N("Click '☕ Break (15m)' after your next focus block."),
    ),
    DiscoveryStep(
        feature_key="evening_recap",
        title_msg=_N("🌅 Evening micro-recap (30 s)"),
        order=8,
        min_active_days_before_offer=16,
        requires=(),
        short_pitch_msg=_N("Close open loops in 30 s before your evening break."),
        why_adhd_msg=_N(
            "Stopping without parking unfinished items leaves open loops in your head "
            "that make it hard to unwind in the evening."
        ),
        how_it_works_msg=_N(
            "• Offered quietly before your end-of-day break (never forces a popup).\n"
            "• Factual summary with zero scores or guilt.\n"
            "• Defer remaining tasks to tomorrow in 1 click."
        ),
        try_today_tip_msg=_N("Open '🌅 Evening recap…' from the tray before your evening break."),
    ),
    DiscoveryStep(
        feature_key="time_calibration",
        title_msg=_N("📏 Neutral time calibration"),
        order=9,
        min_active_days_before_offer=18,
        requires=(),
        short_pitch_msg=_N("Gentle duration hints based on your own real times."),
        why_adhd_msg=_N(
            "Time blindness makes estimates tricky. Hints grounded in your own real durations "
            "replace guesswork without ever judging you."
        ),
        how_it_works_msg=_N(
            "• Completed tasks log passively into `time_log.jsonl`.\n"
            "• After 3 comparable tasks, a median range (P25–P75) appears.\n"
            "• Click 'Apply' to use it, or ignore it completely."
        ),
        try_today_tip_msg=_N("Run `adhdesktop stats` or watch the subtle hint under the duration when adding a task."),
        min_completed_logs_for_early_offer=3,
    ),
)


@dataclass
class DiscoveryState:
    active_days: list[str] = field(default_factory=list)
    dismissed_features: list[str] = field(default_factory=list)
    snoozed_until: dict[str, str] = field(default_factory=dict)
    deferred_today_by_feature: dict[str, str] = field(default_factory=dict)
    last_prompted_date: str | None = None
    welcome_completed: bool = False
    welcome_deferred_date: str | None = None
    simulated_day_offset: int = 0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "DiscoveryState":
        return cls(
            active_days=sorted({str(d) for d in data.get("active_days", []) if d}),
            dismissed_features=sorted({str(f) for f in data.get("dismissed_features", []) if f}),
            snoozed_until={str(k): str(v) for k, v in (data.get("snoozed_until") or {}).items() if v},
            deferred_today_by_feature={
                str(k): str(v) for k, v in (data.get("deferred_today_by_feature") or {}).items() if v
            },
            last_prompted_date=str(data["last_prompted_date"]) if data.get("last_prompted_date") else None,
            welcome_completed=bool(data.get("welcome_completed", False)),
            welcome_deferred_date=str(data["welcome_deferred_date"]) if data.get("welcome_deferred_date") else None,
            simulated_day_offset=max(0, int(data.get("simulated_day_offset", 0) or 0)),
        )


def save_discovery_state(state: DiscoveryState, path: Path = DISCOVERY_STATE_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".discovery-", suffix=".json.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state.to_dict(), fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return path


def load_discovery_state(path: Path = DISCOVERY_STATE_PATH) -> DiscoveryState:
    if not path.exists():
        return DiscoveryState()
    try:
        return DiscoveryState.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except Exception as exc:
        logger.warning("Unable to read discovery_state.json (%s): %s", path, exc)
        return DiscoveryState()


def serialize_progress_summary(summary: dict) -> dict:
    """Return a JSON-serializable copy of DiscoveryEngine.get_progress_summary()."""
    next_offer = summary.get("next_offer")
    clean = {k: v for k, v in summary.items() if k not in ("steps", "next_offer")}
    clean["next_offer"] = (
        next_offer.feature_key if hasattr(next_offer, "feature_key") else next_offer
    )
    return clean


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _is_step_eligible_by_usage(step: DiscoveryStep, active_count: int, completed_logs: int) -> bool:
    if step.min_completed_logs_for_early_offer is not None and completed_logs >= step.min_completed_logs_for_early_offer:
        return active_count >= 1
    return active_count >= step.min_active_days_before_offer


class DiscoveryEngine:
    """Orchestrates Day-1 welcome and 2-day progressive feature discovery without nagging."""

    def __init__(
        self,
        state: DiscoveryState | None = None,
        state_path: Path | None = None,
        steps: tuple[DiscoveryStep, ...] = DISCOVERY_STEPS,
        wall_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.state = state if state is not None else DiscoveryState()
        self.state_path = state_path
        self.steps = tuple(sorted(steps, key=lambda s: s.order))
        self.wall_clock = wall_clock or (lambda: datetime.now().astimezone())

    def _effective_now(self, now: datetime | None = None) -> datetime:
        base = now or self.wall_clock()
        if self.state.simulated_day_offset:
            return base + timedelta(days=self.state.simulated_day_offset)
        return base

    def _today(self, now: datetime | None = None) -> date:
        return self._effective_now(now).date()

    def _persist(self) -> None:
        if self.state_path is not None:
            save_discovery_state(self.state, self.state_path)

    def record_active_day(self, now: datetime | None = None) -> bool:
        today_str = self._today(now).isoformat()
        if today_str in self.state.active_days:
            return False
        self.state.active_days.append(today_str)
        self.state.active_days.sort()
        self._persist()
        return True

    def should_show_welcome(self, now: datetime | None = None, suppressed: bool = False) -> bool:
        """True on first run until user dismisses/completes the Day 1 welcome card."""
        if suppressed or self.state.welcome_completed:
            return False
        today_str = self._today(now).isoformat()
        return self.state.welcome_deferred_date != today_str

    def complete_welcome(self, now: datetime | None = None) -> None:
        self.state.welcome_completed = True
        self.state.welcome_deferred_date = None
        self.record_active_day(now)
        self._persist()

    def defer_welcome_today(self, now: datetime | None = None) -> None:
        self.state.welcome_deferred_date = self._today(now).isoformat()
        self._persist()

    def get_next_offer(
        self,
        features: FeaturesConfig,
        now: datetime | None = None,
        suppressed: bool = False,
        completed_logs: int = 0,
    ) -> DiscoveryStep | None:
        """Return at most one eligible step while respecting Day-1 welcome and 2-day cooldown."""
        if not features.guided_discovery or suppressed:
            return None
        if self.should_show_welcome(now=now, suppressed=suppressed):
            return None

        today = self._today(now)
        today_str = today.isoformat()

        last_dt = _parse_iso_date(self.state.last_prompted_date)
        if last_dt is not None and (today - last_dt).days < MIN_DAYS_BETWEEN_PROMPTS:
            return None

        active_count = len(self.state.active_days)
        for step in self.steps:
            if bool(getattr(features, step.feature_key, False)):
                continue
            if step.feature_key in self.state.dismissed_features:
                continue
            if self.state.deferred_today_by_feature.get(step.feature_key) == today_str:
                continue
            if any(not bool(getattr(features, req, False)) for req in step.requires):
                continue
            if not _is_step_eligible_by_usage(step, active_count, completed_logs):
                continue
            snooze_dt = _parse_iso_date(self.state.snoozed_until.get(step.feature_key))
            if snooze_dt is not None and snooze_dt > today:
                continue
            return step
        return None

    def defer_feature_today(self, feature_key: str, now: datetime | None = None) -> None:
        """Hide a suggestion for today only — no multi-day cooldown penalty."""
        today_str = self._today(now).isoformat()
        self.state.deferred_today_by_feature[feature_key] = today_str
        self._persist()

    def snooze_feature(
        self,
        feature_key: str,
        days: int = DEFAULT_SNOOZE_DAYS,
        now: datetime | None = None,
    ) -> None:
        today = self._today(now)
        self.state.snoozed_until[feature_key] = (today + timedelta(days=max(1, int(days)))).isoformat()
        self.state.deferred_today_by_feature.pop(feature_key, None)
        self.state.last_prompted_date = today.isoformat()
        self._persist()

    def dismiss_feature(self, feature_key: str, now: datetime | None = None) -> None:
        today = self._today(now)
        if feature_key not in self.state.dismissed_features:
            self.state.dismissed_features.append(feature_key)
            self.state.dismissed_features.sort()
        self.state.snoozed_until.pop(feature_key, None)
        self.state.deferred_today_by_feature.pop(feature_key, None)
        self.state.last_prompted_date = today.isoformat()
        self._persist()

    def mark_activated(self, feature_key: str, now: datetime | None = None) -> None:
        today = self._today(now)
        self.state.dismissed_features = [f for f in self.state.dismissed_features if f != feature_key]
        self.state.snoozed_until.pop(feature_key, None)
        self.state.deferred_today_by_feature.pop(feature_key, None)
        self.state.last_prompted_date = today.isoformat()
        self._persist()

    def mark_deactivated_undo(self, feature_key: str, now: datetime | None = None) -> None:
        """When user immediately undoes an activation, defer it for today without losing it."""
        today_str = self._today(now).isoformat()
        self.state.deferred_today_by_feature[feature_key] = today_str
        self._persist()

    def advance_simulated_days(
        self,
        days: int,
        record_active: bool = True,
        now: datetime | None = None,
    ) -> dict:
        """Shift the discovery clock forward for live delay testing."""
        delta = max(0, int(days))
        self.state.simulated_day_offset += delta
        if record_active:
            self.record_active_day(now)
        else:
            self._persist()
        return {
            "offset": self.state.simulated_day_offset,
            "effective_date": self._today(now).isoformat(),
            "active_days_count": len(self.state.active_days),
        }

    def reset_dismissed_and_snoozes(self) -> None:
        """Clear dismissed, snoozed, and deferred-today features so they can be rediscovered."""
        self.state.dismissed_features = []
        self.state.snoozed_until = {}
        self.state.deferred_today_by_feature = {}
        self.state.last_prompted_date = None
        self._persist()

    def reset_all(self) -> None:
        """Reset discovery state back to a brand-new Day 1."""
        self.state = DiscoveryState()
        self._persist()

    def get_progress_summary(
        self,
        features: FeaturesConfig,
        now: datetime | None = None,
        completed_logs: int = 0,
    ) -> dict:
        rows = self.list_steps_status(features, now=now, completed_logs=completed_logs)
        enabled_count = sum(1 for r in rows if r["enabled"])
        has_skipped = bool(
            self.state.dismissed_features
            or self.state.snoozed_until
            or self.state.deferred_today_by_feature
        )
        return {
            "enabled_count": enabled_count,
            "total_count": len(rows),
            "active_days_count": len(self.state.active_days),
            "completed_logs": int(completed_logs),
            "has_skipped": has_skipped,
            "welcome_completed": self.state.welcome_completed,
            "simulated_day_offset": self.state.simulated_day_offset,
            "effective_date": self._today(now).isoformat(),
            "next_offer": self.get_next_offer(features, now=now, completed_logs=completed_logs),
            "steps": rows,
        }

    def list_steps_status(
        self,
        features: FeaturesConfig,
        now: datetime | None = None,
        completed_logs: int = 0,
    ) -> list[dict]:
        today = self._today(now)
        today_str = today.isoformat()
        active_count = len(self.state.active_days)
        rows: list[dict] = []
        for step in self.steps:
            enabled = bool(getattr(features, step.feature_key, False))
            dismissed = step.feature_key in self.state.dismissed_features
            deferred_today = self.state.deferred_today_by_feature.get(step.feature_key) == today_str
            snooze_raw = self.state.snoozed_until.get(step.feature_key)
            snooze_dt = _parse_iso_date(snooze_raw)
            snoozed = snooze_dt is not None and snooze_dt > today
            req_ok = all(bool(getattr(features, req, False)) for req in step.requires)
            usage_ok = _is_step_eligible_by_usage(step, active_count, completed_logs)

            if enabled:
                status = "active"
            elif dismissed:
                status = "dismissed"
            elif snoozed:
                status = "snoozed"
            elif deferred_today:
                status = "deferred_today"
            elif req_ok and usage_ok:
                status = "ready"
            else:
                status = "locked"

            rows.append(
                {
                    "step": step,
                    "enabled": enabled,
                    "status": status,
                    "snoozed_until": snooze_raw if snoozed else None,
                    "days_remaining": 0 if usage_ok else max(0, step.min_active_days_before_offer - active_count),
                }
            )
        return rows
