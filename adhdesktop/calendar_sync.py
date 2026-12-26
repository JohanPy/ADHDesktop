"""Synchronisation CalDAV Nextcloud, expansion RRULE et cache local 48h."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
import json
import logging
import os
from pathlib import Path
import re
import tempfile

import caldav
from icalendar import Calendar as ICalendar
import recurring_ical_events

from adhdesktop.config import (
    BUSY_EVENTS_CACHE_PATH,
    Config,
    EVENTS_CACHE_PATH,
    server_url_from_caldav,
)
from adhdesktop.i18n import _

logger = logging.getLogger(__name__)


def local_tz() -> tzinfo:
    return datetime.now().astimezone().tzinfo


def ensure_local_aware(value: date | datetime, tz: tzinfo | None = None) -> datetime:
    """Convertit date ou datetime (naïf ou UTC) en datetime timezone-aware local."""
    target_tz = tz or local_tz()
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=target_tz)
        return value.astimezone(target_tz)
    return datetime.combine(value, time.min, tzinfo=target_tz)


@dataclass(frozen=True)
class CalendarEvent:
    uid: str
    summary: str
    start: datetime
    end: datetime
    is_all_day: bool = False

    @property
    def key(self) -> str:
        """Identifiant unique d'une occurrence (gère les événements récurrents)."""
        return f"{self.uid}::{self.start.isoformat()}"

    def to_dict(self) -> dict:
        return {
            "uid": self.uid,
            "summary": self.summary,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "is_all_day": self.is_all_day,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "CalendarEvent":
        tz = local_tz()
        return cls(
            uid=str(data["uid"]),
            summary=str(data.get("summary") or _("Break")),
            start=ensure_local_aware(datetime.fromisoformat(data["start"]), tz),
            end=ensure_local_aware(datetime.fromisoformat(data["end"]), tz),
            is_all_day=bool(data.get("is_all_day", False)),
        )


def _is_user_declined(comp, user_ident: str) -> bool:
    """Retourne True uniquement si l'utilisateur identifié a PARTSTAT=DECLINED."""
    ident = re.sub(r"^mailto:", "", (user_ident or "").strip(), flags=re.IGNORECASE).lower()
    if not ident:
        return False
    raw_attendees = comp.get("ATTENDEE")
    if raw_attendees is None:
        return False
    attendees = raw_attendees if isinstance(raw_attendees, list) else [raw_attendees]
    match_full_email = "@" in ident
    for att in attendees:
        addr = re.sub(r"^mailto:", "", str(att).strip(), flags=re.IGNORECASE).lower()
        if not addr:
            continue
        is_match = (addr == ident) if match_full_email else (addr == ident or addr.startswith(f"{ident}@"))
        if not is_match:
            continue
        params = getattr(att, "params", {}) or {}
        partstat = str(params.get("PARTSTAT", "")).strip().upper()
        if partstat == "DECLINED":
            return True
    return False


def _extract_event_from_component(
    comp,
    ws: datetime,
    we: datetime,
    target_tz: tzinfo,
    default_summary: str | None = None,
) -> CalendarEvent | None:
    uid = str(comp.get("UID", "no-uid"))
    fallback_summary = default_summary if default_summary is not None else _("Break")
    summary = str(comp.get("SUMMARY", fallback_summary)).strip() or fallback_summary

    dtstart_prop = comp.get("DTSTART")
    if dtstart_prop is None:
        return None
    raw_start = dtstart_prop.dt
    is_all_day = not isinstance(raw_start, datetime)
    start_dt = ensure_local_aware(raw_start, target_tz)

    dtend_prop = comp.get("DTEND")
    duration_prop = comp.get("DURATION")
    if dtend_prop is not None:
        end_dt = ensure_local_aware(dtend_prop.dt, target_tz)
    elif duration_prop is not None:
        end_dt = start_dt + duration_prop.dt
    elif is_all_day:
        end_dt = start_dt + timedelta(days=1)
    else:
        end_dt = start_dt + timedelta(hours=1)

    if end_dt <= start_dt:
        return None
    if end_dt <= ws or start_dt >= we:
        return None

    return CalendarEvent(uid=uid, summary=summary, start=start_dt, end=end_dt, is_all_day=is_all_day)


def expand_ical_events(
    ical_blobs: list[str | bytes],
    window_start: datetime,
    window_end: datetime,
    tz: tzinfo | None = None,
) -> list[CalendarEvent]:
    """Parse des blobs iCalendar et déplie les RRULE/RDATE/EXDATE dans la fenêtre."""
    target_tz = tz or local_tz()
    ws = ensure_local_aware(window_start, target_tz)
    we = ensure_local_aware(window_end, target_tz)

    seen: set[str] = set()
    events: list[CalendarEvent] = []

    for blob in ical_blobs:
        if not blob:
            continue
        try:
            cal = ICalendar.from_ical(blob)
            expanded = recurring_ical_events.of(cal).between(ws, we)
        except Exception as exc:
            logger.warning("Unable to parse an iCalendar event: %s", exc)
            continue

        for comp in expanded:
            evt = _extract_event_from_component(comp, ws, we, target_tz, default_summary=_("Break"))
            if evt is not None and evt.key not in seen:
                seen.add(evt.key)
                events.append(evt)

    events.sort(key=lambda e: (e.start, e.end, e.uid))
    return events


def expand_busy_ical_events(
    ical_blobs: list[str | bytes],
    window_start: datetime,
    window_end: datetime,
    user_ident: str = "",
    tz: tzinfo | None = None,
) -> tuple[list[CalendarEvent], list[CalendarEvent]]:
    """Déplie un calendrier secondaire lecture seule en filtrant CANCELLED/TRANSPARENT/DECLINED.

    Retourne (timed_events, all_day_events).
    """
    target_tz = tz or local_tz()
    ws = ensure_local_aware(window_start, target_tz)
    we = ensure_local_aware(window_end, target_tz)

    seen: set[str] = set()
    timed: list[CalendarEvent] = []
    all_day: list[CalendarEvent] = []

    for blob in ical_blobs:
        if not blob:
            continue
        try:
            cal = ICalendar.from_ical(blob)
            expanded = recurring_ical_events.of(cal).between(ws, we)
        except Exception as exc:
            logger.warning("Unable to parse a busy iCalendar event: %s", exc)
            continue

        for comp in expanded:
            status = str(comp.get("STATUS", "")).strip().upper()
            if status == "CANCELLED":
                continue
            transp = str(comp.get("TRANSP", "")).strip().upper()
            if transp == "TRANSPARENT":
                continue
            if _is_user_declined(comp, user_ident):
                continue
            evt = _extract_event_from_component(comp, ws, we, target_tz, default_summary=_("Busy"))
            if evt is None or evt.key in seen:
                continue
            seen.add(evt.key)
            if evt.is_all_day:
                all_day.append(evt)
            else:
                timed.append(evt)

    timed.sort(key=lambda e: (e.start, e.end, e.uid))
    all_day.sort(key=lambda e: (e.start, e.end, e.uid))
    return timed, all_day


def merge_intervals(
    intervals: list[tuple[datetime, datetime]],
    window_start: datetime,
    window_end: datetime,
) -> list[tuple[datetime, datetime]]:
    """Borne, trie et fusionne des intervalles horaires qui se chevauchent ou se touchent."""
    ws = ensure_local_aware(window_start)
    we = ensure_local_aware(window_end, ws.tzinfo)
    if we <= ws:
        return []
    clipped: list[tuple[datetime, datetime]] = []
    for start, end in intervals:
        s = max(ws, ensure_local_aware(start, ws.tzinfo))
        e = min(we, ensure_local_aware(end, ws.tzinfo))
        if e > s:
            clipped.append((s, e))
    if not clipped:
        return []
    clipped.sort(key=lambda pair: (pair[0], pair[1]))
    merged: list[tuple[datetime, datetime]] = [clipped[0]]
    for s, e in clipped[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def merged_intervals_minutes(
    intervals: list[tuple[datetime, datetime]],
    window_start: datetime,
    window_end: datetime,
) -> int:
    """Somme en minutes arrondies de l'union fusionnée d'intervalles dans [window_start, window_end]."""
    merged = merge_intervals(intervals, window_start, window_end)
    total_seconds = sum((e - s).total_seconds() for s, e in merged)
    return int(round(total_seconds / 60.0))


def _make_client(config: Config, timeout: int = 15, target_url: str | None = None) -> caldav.DAVClient:
    cal_url = target_url or config.caldav_url
    base_url = server_url_from_caldav(cal_url) or cal_url
    return caldav.DAVClient(
        url=base_url,
        username=config.username,
        password=config.app_password,
        timeout=timeout,
        require_tls=cal_url.startswith("https://"),
    )


def fetch_events(
    config: Config,
    now: datetime | None = None,
    lookback_hours: int = 12,
    horizon_hours: int = 48,
) -> list[CalendarEvent]:
    """Récupère les événements depuis Nextcloud CalDAV et déplie les récurrences."""
    if not config.is_configured:
        raise ValueError(_("Nextcloud is not configured yet (missing URL, username, or app password)."))

    ref = ensure_local_aware(now or datetime.now().astimezone())
    window_start = ref - timedelta(hours=lookback_hours)
    window_end = ref + timedelta(hours=horizon_hours)

    client = _make_client(config)
    calendar = caldav.Calendar(client=client, url=config.caldav_url)
    # server_expand=False : expansion RRULE locale pour fiabilité maximale (EXDATE, TZID).
    raw_items = calendar.search(
        start=window_start,
        end=window_end,
        event=True,
        server_expand=False,
    )
    blobs = [item.data for item in raw_items if getattr(item, "data", None)]
    return expand_ical_events(blobs, window_start, window_end)


def fetch_busy_events(
    config: Config,
    now: datetime | None = None,
    lookback_hours: int = 12,
    horizon_hours: int = 48,
) -> tuple[list[CalendarEvent], list[CalendarEvent]]:
    """Synchronise le calendrier secondaire en lecture seule (cours/réunions)."""
    busy_url = config.day_plan.busy_calendar_url.strip()
    if not busy_url:
        return [], []
    if not (config.username and config.app_password):
        raise ValueError(_("Missing Nextcloud credentials for secondary calendar."))

    ref = ensure_local_aware(now or datetime.now().astimezone())
    window_start = ref - timedelta(hours=lookback_hours)
    window_end = ref + timedelta(hours=horizon_hours)

    client = _make_client(config, target_url=busy_url)
    calendar = caldav.Calendar(client=client, url=busy_url)
    raw_items = calendar.search(
        start=window_start,
        end=window_end,
        event=True,
        server_expand=False,
    )
    blobs = [item.data for item in raw_items if getattr(item, "data", None)]
    user_ident = config.day_plan.busy_user_email.strip() or config.username.strip()
    return expand_busy_ical_events(blobs, window_start, window_end, user_ident=user_ident)


def test_connection(config: Config) -> str:
    """Vérifie l'accès au calendrier CalDAV et retourne un message lisible."""
    if not config.is_configured:
        raise ValueError(_("Enter the CalDAV URL, username, and connect to Nextcloud first."))
    client = _make_client(config, timeout=15)
    calendar = caldav.Calendar(client=client, url=config.caldav_url)
    name = calendar.get_display_name() or config.caldav_url
    events = fetch_events(config)
    return _("Connection OK — calendar '{name}' ({n} event(s) in the next 48 hours).").format(
        name=name, n=len(events)
    )


def list_calendars(
    server_url: str,
    username: str,
    app_password: str,
    timeout: int = 15,
) -> list[tuple[str, str]]:
    """Discover available Nextcloud calendars for an account."""
    base = server_url.strip().rstrip("/")
    if not base or not username.strip() or not app_password.strip():
        raise ValueError(_("Server URL, username, and app password are required."))
    dav_url = base if "/remote.php/dav" in base else f"{base}/remote.php/dav/"
    client = caldav.DAVClient(
        url=dav_url,
        username=username.strip(),
        password=app_password.strip(),
        timeout=timeout,
        require_tls=dav_url.startswith("https://"),
    )
    calendars = client.principal().calendars()
    result: list[tuple[str, str]] = []
    for cal in calendars:
        try:
            name = cal.get_display_name() or str(cal.url)
        except Exception:
            name = str(cal.url)
        result.append((str(name), str(cal.url)))
    result.sort(key=lambda item: item[0].lower())
    return result


def save_cache(
    events: list[CalendarEvent],
    last_sync: datetime,
    path: Path = EVENTS_CACHE_PATH,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "last_sync": ensure_local_aware(last_sync).isoformat(),
        "events": [evt.to_dict() for evt in events],
    }
    fd, tmp_name = tempfile.mkstemp(prefix=".events-", suffix=".json.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return path


def load_cache(path: Path = EVENTS_CACHE_PATH) -> tuple[list[CalendarEvent], datetime | None]:
    if not path.exists():
        return [], None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        raw_sync = payload.get("last_sync")
        last_sync = ensure_local_aware(datetime.fromisoformat(raw_sync)) if raw_sync else None
        events = [CalendarEvent.from_dict(item) for item in payload.get("events", [])]
        events.sort(key=lambda e: (e.start, e.end, e.uid))
        return events, last_sync
    except Exception as exc:
        logger.warning("Cache événements illisible (%s) : %s", path, exc)
        return [], None


def save_busy_cache(
    timed_events: list[CalendarEvent],
    all_day_events: list[CalendarEvent],
    last_sync: datetime,
    path: Path = BUSY_EVENTS_CACHE_PATH,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "last_sync": ensure_local_aware(last_sync).isoformat(),
        "timed_events": [evt.to_dict() for evt in timed_events],
        "all_day_events": [evt.to_dict() for evt in all_day_events],
    }
    fd, tmp_name = tempfile.mkstemp(prefix=".busy-", suffix=".json.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return path


def load_busy_cache(
    path: Path = BUSY_EVENTS_CACHE_PATH,
) -> tuple[list[CalendarEvent], list[CalendarEvent], datetime | None]:
    if not path.exists():
        return [], [], None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        raw_sync = payload.get("last_sync")
        last_sync = ensure_local_aware(datetime.fromisoformat(raw_sync)) if raw_sync else None
        timed = [CalendarEvent.from_dict(item) for item in payload.get("timed_events", [])]
        all_day = [CalendarEvent.from_dict(item) for item in payload.get("all_day_events", [])]
        timed.sort(key=lambda e: (e.start, e.end, e.uid))
        all_day.sort(key=lambda e: (e.start, e.end, e.uid))
        return timed, all_day, last_sync
    except Exception as exc:
        logger.warning("Cache busy_events illisible (%s) : %s", path, exc)
        return [], [], None
