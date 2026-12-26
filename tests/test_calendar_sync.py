"""Tests unitaires d'expansion RRULE/EXDATE/timezone et du cache 48h."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from adhdesktop.calendar_sync import expand_ical_events, load_cache, save_cache

ICS_RECURRING = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//Test//FR
BEGIN:VEVENT
UID:soir-1
DTSTART;TZID=Europe/Paris:20261224T190000
DTEND;TZID=Europe/Paris:20261224T220000
RRULE:FREQ=DAILY;COUNT=4
EXDATE;TZID=Europe/Paris:20261225T190000
SUMMARY:Coupure soir
END:VEVENT
END:VCALENDAR
"""

ICS_ALLDAY = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//Test//FR
BEGIN:VEVENT
UID:we-1
DTSTART;VALUE=DATE:20261226
DTEND;VALUE=DATE:20261227
SUMMARY:Week-end off
END:VEVENT
END:VCALENDAR
"""


def test_expand_recurring_with_exdate_and_timezone():
    tz = ZoneInfo("Europe/Paris")
    ws = datetime(2026, 12, 24, 0, 0, tzinfo=tz)
    we = datetime(2026, 12, 28, 0, 0, tzinfo=tz)
    events = expand_ical_events([ICS_RECURRING], ws, we, tz=tz)

    # 24, (25 exclu par EXDATE), 26, 27
    assert [e.start.day for e in events] == [24, 26, 27]
    assert all(e.start.hour == 19 for e in events)
    assert len({e.key for e in events}) == 3


def test_expand_allday_event_and_cache_roundtrip(tmp_path):
    tz = ZoneInfo("Europe/Paris")
    ws = datetime(2026, 12, 25, 12, 0, tzinfo=tz)
    we = datetime(2026, 12, 27, 12, 0, tzinfo=tz)
    events = expand_ical_events([ICS_ALLDAY], ws, we, tz=tz)
    assert len(events) == 1
    assert events[0].end - events[0].start == timedelta(days=1)

    cache_path = tmp_path / "events.json"
    sync_time = datetime(2026, 12, 25, 12, 0, tzinfo=tz)
    save_cache(events, sync_time, cache_path)
    loaded, loaded_sync = load_cache(cache_path)
    assert len(loaded) == 1
    assert loaded[0].summary == "Week-end off"
    assert loaded_sync == sync_time
