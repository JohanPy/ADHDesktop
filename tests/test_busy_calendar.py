"""Tests RFC 5545 du calendrier secondaire lecture seule et fusion d'intervalles."""

from datetime import datetime
from zoneinfo import ZoneInfo

from adhdesktop.calendar_sync import (
    expand_busy_ical_events,
    load_busy_cache,
    merge_intervals,
    merged_intervals_minutes,
    save_busy_cache,
)

ICS_BUSY_SAMPLE = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//Test//FR
BEGIN:VEVENT
UID:ok-meeting
DTSTART;TZID=Europe/Paris:20261228T140000
DTEND;TZID=Europe/Paris:20261228T150000
ATTENDEE;PARTSTAT=ACCEPTED:mailto:Moi@Univ.FR
ATTENDEE;PARTSTAT=DECLINED:mailto:Collegue@Univ.FR
SUMMARY:Réunion maintenue
END:VEVENT
BEGIN:VEVENT
UID:cancelled-evt
DTSTART;TZID=Europe/Paris:20261228T100000
DTEND;TZID=Europe/Paris:20261228T110000
STATUS:CANCELLED
SUMMARY:Cours annulé
END:VEVENT
BEGIN:VEVENT
UID:transparent-evt
DTSTART;TZID=Europe/Paris:20261228T110000
DTEND;TZID=Europe/Paris:20261228T120000
TRANSP:TRANSPARENT
SUMMARY:Note informative libre
END:VEVENT
BEGIN:VEVENT
UID:declined-me
DTSTART;TZID=Europe/Paris:20261228T160000
DTEND;TZID=Europe/Paris:20261228T170000
ATTENDEE;PARTSTAT=DECLINED:mailto:moi@univ.fr
SUMMARY:Invitation refusée par moi
END:VEVENT
BEGIN:VEVENT
UID:allday-conf
DTSTART;VALUE=DATE:20261228
DTEND;VALUE=DATE:20261229
SUMMARY:Colloque annuel
END:VEVENT
END:VCALENDAR
"""


def test_rfc5545_filtering_and_allday_separation():
    tz = ZoneInfo("Europe/Paris")
    ws = datetime(2026, 12, 28, 0, 0, tzinfo=tz)
    we = datetime(2026, 12, 29, 23, 59, tzinfo=tz)

    timed, all_day = expand_busy_ical_events(
        [ICS_BUSY_SAMPLE],
        ws,
        we,
        user_ident="MAILTO:moi@univ.fr",
        tz=tz,
    )
    # Seule la réunion où c'est le collègue qui a décliné est conservée
    assert [e.uid for e in timed] == ["ok-meeting"]
    assert all(not e.is_all_day for e in timed)

    # Journée entière séparée
    assert [e.uid for e in all_day] == ["allday-conf"]
    assert all_day[0].is_all_day is True


def test_username_fallback_for_declined_matching():
    tz = ZoneInfo("Europe/Paris")
    ws = datetime(2026, 12, 28, 0, 0, tzinfo=tz)
    we = datetime(2026, 12, 29, 23, 59, tzinfo=tz)

    timed, _ = expand_busy_ical_events(
        [ICS_BUSY_SAMPLE],
        ws,
        we,
        user_ident="moi",
        tz=tz,
    )
    assert [e.uid for e in timed] == ["ok-meeting"]


def test_merge_intervals_overlapping_and_clipping():
    tz = ZoneInfo("Europe/Paris")
    ws = datetime(2026, 12, 28, 12, 0, tzinfo=tz)
    we = datetime(2026, 12, 28, 18, 0, tzinfo=tz)
    intervals = [
        (datetime(2026, 12, 28, 11, 0, tzinfo=tz), datetime(2026, 12, 28, 13, 0, tzinfo=tz)),  # 60m clipped
        (datetime(2026, 12, 28, 12, 30, tzinfo=tz), datetime(2026, 12, 28, 13, 30, tzinfo=tz)),  # overlap
        (datetime(2026, 12, 28, 15, 0, tzinfo=tz), datetime(2026, 12, 28, 15, 30, tzinfo=tz)),  # 30m
        (datetime(2026, 12, 28, 15, 30, tzinfo=tz), datetime(2026, 12, 28, 16, 0, tzinfo=tz)),  # touching 30m
    ]
    merged = merge_intervals(intervals, ws, we)
    assert len(merged) == 2
    assert merged_intervals_minutes(intervals, ws, we) == 150  # 90 + 60


def test_busy_cache_roundtrip(tmp_path):
    tz = ZoneInfo("Europe/Paris")
    ws = datetime(2026, 12, 28, 0, 0, tzinfo=tz)
    we = datetime(2026, 12, 29, 23, 59, tzinfo=tz)
    timed, all_day = expand_busy_ical_events([ICS_BUSY_SAMPLE], ws, we, user_ident="moi@univ.fr", tz=tz)

    path = tmp_path / "busy_events.json"
    sync_dt = datetime(2026, 12, 28, 8, 0, tzinfo=tz)
    save_busy_cache(timed, all_day, sync_dt, path=path)

    l_timed, l_allday, l_sync = load_busy_cache(path)
    assert [e.uid for e in l_timed] == ["ok-meeting"]
    assert [e.uid for e in l_allday] == ["allday-conf"]
    assert l_allday[0].is_all_day is True
    assert l_sync == sync_dt
