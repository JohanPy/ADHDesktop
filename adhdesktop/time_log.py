"""Passive append-only time log (time_log.jsonl) and neutral calibration — pure Python."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
import json
import logging
from pathlib import Path
from typing import Callable

from adhdesktop.config import TIME_LOG_PATH
from adhdesktop.i18n import _

logger = logging.getLogger(__name__)

MIN_RATIO = 0.5
MAX_RATIO = 3.0


@dataclass
class TimeLogEntry:
    logged_at: str
    date: str
    log_key: str
    title: str
    category: str
    profile: str
    estimated_minutes: float
    estimated_bucket: str | None
    actual_minutes: float
    snooze_count: int = 0
    completed: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "TimeLogEntry":
        return cls(
            logged_at=str(data.get("logged_at") or ""),
            date=str(data.get("date") or ""),
            log_key=str(data.get("log_key") or ""),
            title=str(data.get("title") or _("Task")),
            category=str(data.get("category") or _("General")),
            profile=str(data.get("profile") or "focus"),
            estimated_minutes=float(data.get("estimated_minutes", 0.0)),
            estimated_bucket=data.get("estimated_bucket") or None,
            actual_minutes=float(data.get("actual_minutes", 0.0)),
            snooze_count=int(data.get("snooze_count", 0)),
            completed=bool(data.get("completed", True)),
        )


@dataclass(frozen=True)
class CalibrationHint:
    sample_count: int
    median_ratio: float
    p25_ratio: float
    p75_ratio: float
    suggested_minutes: int
    low_minutes: int
    high_minutes: int

    def format_neutral(self, category: str) -> str:
        return _("Hint '{cat}' (n={n}): typically ~{sug}m ({lo}m–{hi}m)").format(
            cat=category,
            n=self.sample_count,
            sug=self.suggested_minutes,
            lo=self.low_minutes,
            hi=self.high_minutes,
        )


def _percentile(sorted_vals: list[float], p: float) -> float:
    """Standard linear interpolation on a non-empty sorted list."""
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * max(0.0, min(1.0, p))
    lo = int(pos)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac


def _round_5(minutes: float) -> int:
    return max(5, int(round(minutes / 5.0) * 5))


def _clamp_ratio(ratio: float) -> float:
    return max(MIN_RATIO, min(MAX_RATIO, ratio))


def normalize_category(category: str | None) -> str:
    cleaned = (category or "").strip()
    return cleaned if cleaned else ""


class TimeLogStore:
    """Append-only JSONL store and neutral per-category statistics."""

    def __init__(
        self,
        path: Path = TIME_LOG_PATH,
        wall_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.path = path
        self.wall_clock = wall_clock or (lambda: datetime.now().astimezone())

    def load_entries(self) -> list[TimeLogEntry]:
        if not self.path.exists():
            return []
        entries: list[TimeLogEntry] = []
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    raw = line.strip()
                    if not raw:
                        continue
                    try:
                        data = json.loads(raw)
                        if isinstance(data, dict) and data.get("log_key"):
                            entries.append(TimeLogEntry.from_dict(data))
                    except Exception:
                        continue
        except OSError as exc:
            logger.warning("Unable to read time_log.jsonl (%s): %s", self.path, exc)
        return entries

    def completed_count(self) -> int:
        return sum(1 for e in self.load_entries() if e.completed)

    def record_completion(
        self,
        log_key: str,
        title: str,
        category: str | None,
        profile: str,
        estimated_minutes: float,
        actual_minutes: float,
        estimated_bucket: str | None = None,
        snooze_count: int = 0,
        is_quick_timer: bool = False,
        is_routine: bool = False,
        now: datetime | None = None,
    ) -> bool:
        """Record a completed task with exclusions and strict log_key deduplication."""
        if is_routine:
            return False
        cat = normalize_category(category)
        if is_quick_timer and not cat:
            return False
        if not cat:
            cat = _("General")
        est = float(estimated_minutes)
        act = float(actual_minutes)
        if est < 5.0 or act < 5.0:
            return False
        key = (log_key or "").strip()
        if not key:
            return False

        existing = self.load_entries()
        if any(e.log_key == key for e in existing):
            return False

        ref = now or self.wall_clock()
        entry = TimeLogEntry(
            logged_at=ref.isoformat(),
            date=ref.strftime("%Y-%m-%d"),
            log_key=key,
            title=title.strip() or _("Task"),
            category=cat,
            profile=profile or "focus",
            estimated_minutes=round(est, 2),
            estimated_bucket=estimated_bucket or None,
            actual_minutes=round(act, 2),
            snooze_count=max(0, int(snooze_count)),
            completed=True,
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")
            fh.flush()
        return True

    def get_calibration(
        self,
        category: str | None,
        estimated_minutes: float,
        min_samples: int = 3,
        window_size: int = 20,
    ) -> CalibrationHint | None:
        """Compute median + P25–P75 ratio over recent comparable tasks (excluding 2h+)."""
        cat_norm = normalize_category(category).lower()
        est = float(estimated_minutes)
        if not cat_norm or est < 5.0:
            return None

        matching = [
            e
            for e in self.load_entries()
            if e.completed
            and e.estimated_bucket != "2h+"
            and e.estimated_minutes >= 5.0
            and e.actual_minutes >= 5.0
            and e.category.strip().lower() == cat_norm
        ]
        recent = matching[-max(1, int(window_size)) :]
        if len(recent) < max(1, int(min_samples)):
            return None

        ratios = sorted(_clamp_ratio(e.actual_minutes / e.estimated_minutes) for e in recent)
        p25 = _percentile(ratios, 0.25)
        med = _percentile(ratios, 0.50)
        p75 = _percentile(ratios, 0.75)

        return CalibrationHint(
            sample_count=len(recent),
            median_ratio=round(med, 2),
            p25_ratio=round(p25, 2),
            p75_ratio=round(p75, 2),
            suggested_minutes=_round_5(est * med),
            low_minutes=_round_5(est * p25),
            high_minutes=_round_5(est * p75),
        )

    def compute_stats(self, days: int = 30, now: datetime | None = None) -> list[dict]:
        """Factual summary by category over the last N days."""
        ref = now or self.wall_clock()
        cutoff = (ref.date() - timedelta(days=max(1, int(days)))).isoformat()
        grouped: dict[str, list[TimeLogEntry]] = {}
        for e in self.load_entries():
            if not e.completed:
                continue
            if e.date and e.date < cutoff:
                continue
            grouped.setdefault(e.category, []).append(e)

        rows: list[dict] = []
        for cat in sorted(grouped.keys()):
            items = grouped[cat]
            total_min = int(round(sum(e.actual_minutes for e in items)))
            ratios = sorted(
                _clamp_ratio(e.actual_minutes / e.estimated_minutes)
                for e in items
                if e.estimated_bucket != "2h+" and e.estimated_minutes >= 5.0
            )
            if ratios:
                med = round(_percentile(ratios, 0.50), 2)
                p25 = round(_percentile(ratios, 0.25), 2)
                p75 = round(_percentile(ratios, 0.75), 2)
            else:
                med = p25 = p75 = None
            rows.append(
                {
                    "category": cat,
                    "count": len(items),
                    "total_actual_minutes": total_min,
                    "median_ratio": med,
                    "p25_ratio": p25,
                    "p75_ratio": p75,
                }
            )
        return rows
