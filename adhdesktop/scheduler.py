"""Machine à états déterministe pour la séquence de coupure et les dérogations."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import json
import logging
import math
import os
from pathlib import Path
import tempfile
from typing import Protocol

from adhdesktop.calendar_sync import CalendarEvent, ensure_local_aware
from adhdesktop.config import Config, STATE_CACHE_PATH
from adhdesktop.i18n import _

logger = logging.getLogger(__name__)


class ActionBackend(Protocol):
    """Interface d'effets de bord (système réel, dry-run ou tests)."""

    def notify(
        self,
        title: str,
        body: str,
        urgency: str = "normal",
        persistent: bool = False,
        actions: list[tuple[str, str]] | None = None,
    ) -> None: ...
    def set_warm_filter(self, enabled: bool, intensity: float = 1.0) -> None: ...
    def is_media_active(self) -> str | None: ...
    def open_parking(self, event: CalendarEvent, now: datetime) -> None: ...
    def lock_session(self) -> None: ...


@dataclass
class SchedulerState:
    """État persistant (dérogations, coupures rapides locales et jalons déjà joués)."""

    film_event_key: str | None = None
    snoozed_event_key: str | None = None
    snooze_until: datetime | None = None
    relock_at: datetime | None = None
    relock_event_key: str | None = None
    pre_notified: set[str] = field(default_factory=set)
    landing_notified: set[str] = field(default_factory=set)
    lock_triggered: set[str] = field(default_factory=set)
    local_events: list[dict] = field(default_factory=list)
    warm_filter_active: bool = False
    warm_filter_intensity: float = 0.0

    def to_dict(self) -> dict:
        return {
            "film_event_key": self.film_event_key,
            "snoozed_event_key": self.snoozed_event_key,
            "snooze_until": self.snooze_until.isoformat() if self.snooze_until else None,
            "relock_at": self.relock_at.isoformat() if self.relock_at else None,
            "relock_event_key": self.relock_event_key,
            "pre_notified": sorted(self.pre_notified),
            "landing_notified": sorted(self.landing_notified),
            "lock_triggered": sorted(self.lock_triggered),
            "local_events": list(self.local_events),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "SchedulerState":
        snooze_raw = data.get("snooze_until")
        relock_raw = data.get("relock_at")
        return cls(
            film_event_key=data.get("film_event_key"),
            snoozed_event_key=data.get("snoozed_event_key"),
            snooze_until=ensure_local_aware(datetime.fromisoformat(snooze_raw)) if snooze_raw else None,
            relock_at=ensure_local_aware(datetime.fromisoformat(relock_raw)) if relock_raw else None,
            relock_event_key=data.get("relock_event_key"),
            pre_notified=set(data.get("pre_notified", [])),
            landing_notified=set(data.get("landing_notified", [])),
            lock_triggered=set(data.get("lock_triggered", [])),
            local_events=list(data.get("local_events", [])),
        )


def save_state(state: SchedulerState, path: Path = STATE_CACHE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".state-", suffix=".json.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state.to_dict(), fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def load_state(path: Path = STATE_CACHE_PATH) -> SchedulerState:
    if not path.exists():
        return SchedulerState()
    try:
        return SchedulerState.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except Exception as exc:
        logger.warning("État persistant illisible (%s) : %s", path, exc)
        return SchedulerState()


def format_duration(delta: timedelta) -> str:
    total_seconds = max(0, int(delta.total_seconds()))
    total_minutes = (total_seconds + 59) // 60  # arrondi supérieur lisible
    hours, minutes = divmod(total_minutes, 60)
    if hours > 0:
        return f"{hours}h{minutes:02d}"
    return f"{minutes}m"


def _minutes_until(ref: datetime, target: datetime) -> int:
    total_seconds = max(0, int((target - ref).total_seconds()))
    return max(1, (total_seconds + 59) // 60)


def _quantize_intensity(value: float) -> float:
    """Arrondit l'intensité par paliers de 25 % pour éviter les appels xrandr inutiles."""
    clamped = max(0.0, min(1.0, value))
    if clamped <= 0.0:
        return 0.0
    step = math.ceil(clamped * 4.0) / 4.0
    return min(1.0, step)


class CoupureScheduler:
    """Évalue les transitions temporelles à chaque tick sans dépendre d'une horloge globale."""

    def __init__(
        self,
        config: Config,
        backend: ActionBackend,
        state: SchedulerState | None = None,
        state_path: Path | None = None,
    ) -> None:
        self.config = config
        self.backend = backend
        self.state = state if state is not None else SchedulerState()
        self.state_path = state_path
        self.caldav_events: list[CalendarEvent] = []
        self.events: list[CalendarEvent] = []
        self.last_sync: datetime | None = None
        self.last_sync_error: str | None = None
        self._rebuild_events()

    def _persist(self) -> None:
        if self.state_path is not None:
            save_state(self.state, self.state_path)

    def _rebuild_events(self) -> None:
        merged: dict[str, CalendarEvent] = {}
        for evt in self.caldav_events:
            merged[evt.key] = evt
        for raw in self.state.local_events:
            try:
                evt = CalendarEvent.from_dict(raw)
                merged[evt.key] = evt
            except Exception as exc:
                logger.warning("Ignoring invalid local break: %s", exc)
        self.events = sorted(merged.values(), key=lambda e: (e.start, e.end, e.uid))

    def update_config(self, config: Config) -> None:
        self.config = config
        if not config.warm_filter_enabled and self.state.warm_filter_active:
            self.backend.set_warm_filter(False, 0.0)
            self.state.warm_filter_active = False
            self.state.warm_filter_intensity = 0.0

    def set_events(self, events: list[CalendarEvent], last_sync: datetime | None = None) -> None:
        self.caldav_events = sorted(events, key=lambda e: (e.start, e.end, e.uid))
        self.last_sync_error = None
        if last_sync is not None:
            self.last_sync = ensure_local_aware(last_sync)
        self._rebuild_events()

    def set_sync_error(self, error_msg: str | None) -> None:
        self.last_sync_error = error_msg

    def add_quick_cutoff(
        self,
        in_minutes: int = 20,
        duration_minutes: int = 30,
        summary: str | None = None,
        now: datetime | None = None,
    ) -> tuple[bool, str]:
        """Add a one-off local break (persisted in state.json)."""
        ref = ensure_local_aware(now or datetime.now().astimezone())
        delay = max(1, int(in_minutes))
        duration = max(5, int(duration_minutes))
        start_dt = ref + timedelta(minutes=delay)
        end_dt = start_dt + timedelta(minutes=duration)
        evt = CalendarEvent(
            uid=f"local-{int(ref.timestamp())}-{len(self.state.local_events)}",
            summary=summary if summary is not None else _("Quick break"),
            start=start_dt,
            end=end_dt,
        )
        self.state.local_events.append(evt.to_dict())
        self._rebuild_events()
        self._persist()
        self.tick(ref)
        return True, _(
            "Quick break scheduled at {start} (in {delay} min, until {end})."
        ).format(start=start_dt.strftime("%H:%M"), delay=delay, end=end_dt.strftime("%H:%M"))

    def effective_start(self, event: CalendarEvent) -> datetime:
        if self.state.snoozed_event_key == event.key and self.state.snooze_until is not None:
            return max(event.start, self.state.snooze_until)
        return event.start

    def _is_film_active_for(self, event: CalendarEvent) -> bool:
        return self.state.film_event_key == event.key

    def _cleanup_expired(self, now: datetime) -> bool:
        """Réarme automatiquement les dérogations et purge les coupures locales expirées."""
        changed = False

        if self.state.local_events:
            kept: list[dict] = []
            for raw in self.state.local_events:
                try:
                    evt = CalendarEvent.from_dict(raw)
                    if evt.end > now:
                        kept.append(raw)
                except Exception:
                    continue
            if len(kept) != len(self.state.local_events):
                self.state.local_events = kept
                self._rebuild_events()
                changed = True

        events_by_key = {e.key: e for e in self.events}

        if self.state.film_event_key is not None:
            evt = events_by_key.get(self.state.film_event_key)
            if evt is None or now >= evt.end:
                logger.info("Mode Film réarmé automatiquement (fin du créneau %s).", self.state.film_event_key)
                self.state.film_event_key = None
                changed = True

        if self.state.snoozed_event_key is not None:
            evt = events_by_key.get(self.state.snoozed_event_key)
            if evt is None or now >= evt.end:
                self.state.snoozed_event_key = None
                self.state.snooze_until = None
                changed = True

        if self.state.relock_event_key is not None:
            evt = events_by_key.get(self.state.relock_event_key)
            if evt is None or now >= evt.end or self._is_film_active_for(evt):
                self.state.relock_at = None
                self.state.relock_event_key = None
                changed = True

        valid_keys = set(events_by_key.keys())
        for bucket in (self.state.pre_notified, self.state.landing_notified, self.state.lock_triggered):
            stale = {k for k in bucket if k not in valid_keys}
            if stale:
                bucket -= stale
                changed = True

        return changed

    def _current_or_next_event(self, now: datetime) -> tuple[CalendarEvent | None, CalendarEvent | None]:
        """Retourne (événement en cours, prochain événement à venir)."""
        active: CalendarEvent | None = None
        upcoming: CalendarEvent | None = None
        for evt in self.events:
            if evt.end <= now:
                continue
            if evt.start <= now < evt.end:
                if active is None:
                    active = evt
            elif evt.start > now:
                if upcoming is None:
                    upcoming = evt
        return active, upcoming

    def _target_for_override(self, now: datetime, max_lookahead_minutes: int | None = None) -> CalendarEvent | None:
        active, upcoming = self._current_or_next_event(now)
        if active is not None:
            return active
        if upcoming is None:
            return None
        if max_lookahead_minutes is None:
            return upcoming
        if upcoming.start - now <= timedelta(minutes=max_lookahead_minutes):
            return upcoming
        return None

    def _compute_warm_intensity(self, ref: datetime, pre_at: datetime, landing_at: datetime) -> float:
        ramp_min = self.config.warm_filter_ramp_minutes
        if ramp_min <= 0 or ref >= landing_at:
            return 1.0
        elapsed = (ref - pre_at).total_seconds()
        ramp_sec = ramp_min * 60.0
        if elapsed >= ramp_sec:
            return 1.0
        return _quantize_intensity(max(0.25, elapsed / ramp_sec))

    def _media_hint(self) -> str:
        if not self.config.media_detection_enabled:
            return ""
        try:
            active = self.backend.is_media_active()
        except Exception:
            return ""
        if not active:
            return ""
        return _("\n🎬 {media} detected — click 'Film Mode' if you are watching something or in a call.").format(
            media=active
        )

    def tick(self, now: datetime | None = None) -> dict:
        """Exécute un cycle de vérification et retourne le statut courant."""
        ref = ensure_local_aware(now or datetime.now().astimezone())
        changed = self._cleanup_expired(ref)

        pre_delta = timedelta(minutes=self.config.pre_landing_minutes)
        landing_delta = timedelta(minutes=self.config.landing_minutes)
        target_intensity = 0.0

        for evt in self.events:
            if evt.end <= ref:
                continue
            if self._is_film_active_for(evt):
                continue

            eff_start = self.effective_start(evt)
            if eff_start >= evt.end:
                continue

            pre_at = eff_start - pre_delta
            landing_at = eff_start - landing_delta

            # Filtre chaud progressif entre T-20 et T-15, puis 100 % jusqu'à la fin du créneau.
            if pre_at <= ref < evt.end:
                evt_intensity = self._compute_warm_intensity(ref, pre_at, landing_at)
                target_intensity = max(target_intensity, evt_intensity)

            # Étape T-5 (atterrissage) — si on arrive déjà dans cette fenêtre, on supprime T-20
            # pour éviter une double notification simultanée et on affiche le vrai temps restant.
            if landing_at <= ref < eff_start and evt.key not in self.state.landing_notified:
                self.state.pre_notified.add(evt.key)
                self.state.landing_notified.add(evt.key)
                changed = True
                remaining_min = _minutes_until(ref, eff_start)
                body = _("Dump loose thoughts into your idea parking file before locking ({summary}).").format(
                    summary=evt.summary
                )
                body += self._media_hint()
                self.backend.notify(
                    _("Only {m} min left").format(m=remaining_min),
                    body,
                    urgency="critical",
                    persistent=True,
                    actions=[
                        ("open_parking", _("Open parking")),
                        ("snooze_15", _("+15 min")),
                        ("film", _("Film Mode")),
                    ],
                )
                self.backend.open_parking(evt, ref)

            # T-20 pre-landing step
            elif pre_at <= ref < landing_at and evt.key not in self.state.pre_notified:
                self.state.pre_notified.add(evt.key)
                changed = True
                remaining_min = _minutes_until(ref, eff_start)
                body = _("{summary} at {time} — start wrapping up what you are doing.").format(
                    summary=evt.summary, time=eff_start.strftime("%H:%M")
                )
                body += self._media_hint()
                self.backend.notify(
                    _("Break in {m} min").format(m=remaining_min),
                    body,
                    urgency="normal",
                    persistent=True,
                    actions=[
                        ("snooze_15", _("+15 min")),
                        ("film", _("Film Mode")),
                    ],
                )

            # T=0 lock step (once per effective occurrence)
            if eff_start <= ref < evt.end and evt.key not in self.state.lock_triggered:
                self.state.lock_triggered.add(evt.key)
                self.state.relock_at = None
                self.state.relock_event_key = None
                changed = True
                self.backend.notify(
                    _("🌙 Time for a break"),
                    _("{summary} — session locked. (Film Mode / Snooze available when you unlock.)").format(
                        summary=evt.summary
                    ),
                    urgency="normal",
                    persistent=False,
                )
                self.backend.lock_session()

        # Gentle anti-relapse relock after unlocking during a break
        if self.state.relock_at is not None and ref >= self.state.relock_at:
            target = next((e for e in self.events if e.key == self.state.relock_event_key), None)
            self.state.relock_at = None
            self.state.relock_event_key = None
            changed = True
            if (
                target is not None
                and not self._is_film_active_for(target)
                and self.effective_start(target) <= ref < target.end
            ):
                self.backend.notify(
                    _("Break window relock"),
                    _("{summary} is still active.").format(summary=target.summary),
                    urgency="normal",
                    persistent=False,
                )
                self.backend.lock_session()

        # Synchronisation filtre chaud (uniquement si l'intensité quantifiée change)
        desired_intensity = target_intensity if self.config.warm_filter_enabled else 0.0
        desired_active = desired_intensity > 0.0
        if (
            desired_active != self.state.warm_filter_active
            or abs(desired_intensity - self.state.warm_filter_intensity) >= 0.01
        ):
            self.backend.set_warm_filter(desired_active, desired_intensity)
            self.state.warm_filter_active = desired_active
            self.state.warm_filter_intensity = desired_intensity

        if changed:
            self._persist()

        return self.get_status(ref)

    def on_screen_unlocked(self, now: datetime | None = None) -> bool:
        """Déclenche le rappel anti-rechute douce si on déverrouille pendant un créneau."""
        ref = ensure_local_aware(now or datetime.now().astimezone())
        self._cleanup_expired(ref)

        for evt in self.events:
            if self._is_film_active_for(evt):
                continue
            eff_start = self.effective_start(evt)
            if eff_start <= ref < evt.end:
                delay = self.config.relock_delay_minutes
                self.state.relock_at = ref + timedelta(minutes=delay)
                self.state.relock_event_key = evt.key
                self._persist()
                self.backend.notify(
                    _("Break window active"),
                    _("{summary} until {end}. Relocking in {delay} min.").format(
                        summary=evt.summary, end=evt.end.strftime("%H:%M"), delay=delay
                    ),
                    urgency="critical",
                    persistent=True,
                    actions=[
                        ("snooze_15", _("+15 min")),
                        ("film", _("Film Mode")),
                    ],
                )
                return True
        return False

    def snooze(self, minutes: int = 15, now: datetime | None = None) -> tuple[bool, str]:
        """Repousse le créneau actif ou imminent de N minutes."""
        ref = ensure_local_aware(now or datetime.now().astimezone())
        self._cleanup_expired(ref)
        minutes = max(1, int(minutes))

        target = self._target_for_override(ref, max_lookahead_minutes=self.config.countdown_horizon_hours * 60)
        if target is None:
            return False, _("No active or upcoming break window to snooze.")

        if self._is_film_active_for(target):
            return False, _("'{summary}' is already in Film Mode.").format(summary=target.summary)

        base = max(ref, self.effective_start(target))
        new_start = base + timedelta(minutes=minutes)
        if new_start >= target.end:
            new_start = target.end

        self.state.snoozed_event_key = target.key
        self.state.snooze_until = new_start
        self.state.relock_at = None
        self.state.relock_event_key = None
        self.state.lock_triggered.discard(target.key)
        if new_start - ref > timedelta(minutes=self.config.pre_landing_minutes):
            self.state.pre_notified.discard(target.key)
        if new_start - ref > timedelta(minutes=self.config.landing_minutes):
            self.state.landing_notified.discard(target.key)
        self._persist()

        self.tick(ref)
        return True, _("Snoozed: '{summary}' moved to {time} (+{m} min).").format(
            summary=target.summary, time=new_start.strftime("%H:%M"), m=minutes
        )

    def activate_film_mode(self, now: datetime | None = None) -> tuple[bool, str]:
        """Skip ONLY the active or imminent break (< film_mode_window_minutes)."""
        ref = ensure_local_aware(now or datetime.now().astimezone())
        self._cleanup_expired(ref)

        window = self.config.film_mode_window_minutes
        target = self._target_for_override(ref, max_lookahead_minutes=window)
        if target is None:
            return False, _("No break active or within the next {w} minutes.").format(w=window)

        self.state.film_event_key = target.key
        self.state.relock_at = None
        self.state.relock_event_key = None
        if self.state.snoozed_event_key == target.key:
            self.state.snoozed_event_key = None
            self.state.snooze_until = None
        self._persist()

        self.tick(ref)
        return True, _(
            "Film Mode enabled for '{summary}' (until {end}). Re-arms automatically afterward."
        ).format(summary=target.summary, end=target.end.strftime("%H:%M"))

    def cancel_film_mode(self, now: datetime | None = None) -> tuple[bool, str]:
        ref = ensure_local_aware(now or datetime.now().astimezone())
        if self.state.film_event_key is None:
            return False, _("Film Mode is not active.")
        self.state.film_event_key = None
        self._persist()
        self.tick(ref)
        return True, _("Film Mode canceled — protection re-armed.")

    def get_status(self, now: datetime | None = None) -> dict:
        ref = ensure_local_aware(now or datetime.now().astimezone())
        active, upcoming = self._current_or_next_event(ref)
        horizon = timedelta(hours=self.config.countdown_horizon_hours)

        label = ""
        icon_name = "preferences-system-time"
        mode = "idle"
        summary_line = _("No break scheduled in the next 48h")
        next_event_info = None
        film_active = False
        snooze_active = False

        if active is not None:
            next_event_info = active.to_dict()
            eff_start = self.effective_start(active)
            if self._is_film_active_for(active):
                mode = "film"
                film_active = True
                label = _("🎬 Film Mode")
                icon_name = "video-display"
                summary_line = _("Film Mode: {summary} (re-arms at {end})").format(
                    summary=active.summary, end=active.end.strftime("%H:%M")
                )
            elif eff_start > ref:
                mode = "snoozed"
                snooze_active = True
                remaining = eff_start - ref
                label = f"⏸ +{format_duration(remaining)}"
                icon_name = "media-playback-pause"
                summary_line = _("Snoozed: {summary} at {time}").format(
                    summary=active.summary, time=eff_start.strftime("%H:%M")
                )
            else:
                mode = "active"
                label = _("🌙 Break")
                icon_name = "weather-clear-night"
                if self.state.relock_at is not None:
                    left = format_duration(self.state.relock_at - ref)
                    summary_line = _("Break active: {summary} (relock in {left})").format(
                        summary=active.summary, left=left
                    )
                else:
                    summary_line = _("Break active: {summary} until {end}").format(
                        summary=active.summary, end=active.end.strftime("%H:%M")
                    )
        elif upcoming is not None:
            next_event_info = upcoming.to_dict()
            eff_start = self.effective_start(upcoming)
            if self._is_film_active_for(upcoming):
                mode = "film"
                film_active = True
                label = _("🎬 Film Mode")
                icon_name = "video-display"
                summary_line = _("Film Mode: {summary} (skipped, re-arms after {end})").format(
                    summary=upcoming.summary, end=upcoming.end.strftime("%H:%M")
                )
            elif self.state.snoozed_event_key == upcoming.key and eff_start > ref:
                mode = "snoozed"
                snooze_active = True
                remaining = eff_start - ref
                label = f"⏸ +{format_duration(remaining)}"
                icon_name = "media-playback-pause"
                summary_line = _("Snoozed: {summary} at {time}").format(
                    summary=upcoming.summary, time=eff_start.strftime("%H:%M")
                )
            else:
                remaining = eff_start - ref
                if remaining <= horizon:
                    mode = "countdown"
                    label = f"⏳ {format_duration(remaining)}"
                    icon_name = "alarm-symbolic"
                else:
                    mode = "idle"
                    label = ""
                summary_line = _("Next break: {summary} on {date} (in {dur})").format(
                    summary=upcoming.summary,
                    date=eff_start.strftime("%a %Y-%m-%d %H:%M"),
                    dur=format_duration(remaining),
                )

        return {
            "mode": mode,
            "label": label,
            "icon_name": icon_name,
            "summary_line": summary_line,
            "film_active": film_active,
            "snooze_active": snooze_active,
            "warm_filter_active": self.state.warm_filter_active,
            "warm_filter_intensity": self.state.warm_filter_intensity,
            "relock_at": self.state.relock_at.isoformat() if self.state.relock_at else None,
            "next_event": next_event_info,
            "last_sync": self.last_sync.isoformat() if self.last_sync else None,
            "last_sync_error": self.last_sync_error,
            "events_count": len(self.events),
            "events": [e.to_dict() for e in self.events[:20]],
            "configured": self.config.is_configured,
        }
