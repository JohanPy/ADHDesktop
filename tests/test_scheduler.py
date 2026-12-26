"""Tests unitaires de la machine à états CoupureScheduler."""

from datetime import datetime, timedelta, timezone

from adhdesktop.calendar_sync import CalendarEvent
from adhdesktop.config import Config
from adhdesktop.scheduler import CoupureScheduler


class FakeBackend:
    def __init__(self, media: str | None = None) -> None:
        self.notifications: list[tuple[str, str, bool, list[tuple[str, str]] | None]] = []
        self.warm_states: list[tuple[bool, float]] = []
        self.parking_calls: list[str] = []
        self.locks: int = 0
        self.media = media

    def notify(
        self,
        title: str,
        body: str,
        urgency: str = "normal",
        persistent: bool = False,
        actions: list[tuple[str, str]] | None = None,
    ) -> None:
        self.notifications.append((title, body, persistent, actions))

    def set_warm_filter(self, enabled: bool, intensity: float = 1.0) -> None:
        self.warm_states.append((enabled, intensity))

    def is_media_active(self) -> str | None:
        return self.media

    def open_parking(self, event: CalendarEvent, now: datetime) -> None:
        self.parking_calls.append(event.key)

    def lock_session(self) -> None:
        self.locks += 1


def _make_setup(media: str | None = None, ramp_minutes: int = 5):
    tz = timezone(timedelta(hours=1))
    base = datetime(2026, 12, 24, 18, 0, tzinfo=tz)
    evt1 = CalendarEvent("e1", "Soir", base + timedelta(hours=1), base + timedelta(hours=3))
    evt2 = CalendarEvent("e2", "Nuit", base + timedelta(hours=4), base + timedelta(hours=12))
    backend = FakeBackend(media=media)
    cfg = Config(warm_filter_ramp_minutes=ramp_minutes)
    sched = CoupureScheduler(cfg, backend)
    sched.set_events([evt1, evt2], base)
    return base, evt1, evt2, backend, sched


def test_full_sequence_and_warm_filter_ramp():
    base, evt1, _, backend, sched = _make_setup(ramp_minutes=5)

    # T-60 : rien déclenché, compte à rebours affiché (< 4h)
    st = sched.tick(base)
    assert st["label"] == "⏳ 1h00"
    assert not st["warm_filter_active"]
    assert backend.locks == 0

    # T-20 : notif persistante avec boutons + début rampe filtre chaud (25 %)
    st = sched.tick(base + timedelta(minutes=40))
    assert st["warm_filter_active"]
    assert st["warm_filter_intensity"] == 0.25
    assert backend.warm_states == [(True, 0.25)]
    assert len(backend.notifications) == 1
    assert backend.notifications[0][2] is True
    assert backend.notifications[0][3] is not None
    assert {a[0] for a in backend.notifications[0][3]} == {"snooze_15", "film"}

    # T-17 : milieu rampe (75 %)
    st = sched.tick(base + timedelta(minutes=43))
    assert st["warm_filter_intensity"] == 0.75

    # T-15 : plein effet (100 %)
    st = sched.tick(base + timedelta(minutes=45))
    assert st["warm_filter_intensity"] == 1.0

    # T-5 : notif + ouverture parking une seule fois
    sched.tick(base + timedelta(minutes=55))
    sched.tick(base + timedelta(minutes=56))
    assert backend.parking_calls == [evt1.key]

    # T=0 : verrouillage unique
    sched.tick(base + timedelta(minutes=60))
    sched.tick(base + timedelta(minutes=61))
    assert backend.locks == 1


def test_imminent_event_sends_single_notification_with_exact_minutes():
    base, _, _, backend, sched = _make_setup()
    # Événement à 19:00, premier tick à 18:58 (T-2 min) -> une seule notif "Plus que 2 min"
    sched.tick(base + timedelta(minutes=58))
    assert len(backend.notifications) == 1
    title, _, _, actions = backend.notifications[0]
    assert title == "Only 2 min left"
    assert actions is not None
    assert {a[0] for a in actions} == {"open_parking", "snooze_15", "film"}


def test_media_detection_adds_film_hint():
    base, _, _, backend, sched = _make_setup(media="média en lecture (firefox)")
    sched.tick(base + timedelta(minutes=40))
    assert "firefox" in backend.notifications[0][1]
    assert "Film Mode" in backend.notifications[0][1]


def test_relock_on_unlock_during_event():
    base, _, _, backend, sched = _make_setup()
    sched.tick(base + timedelta(minutes=60))
    assert backend.locks == 1

    # Déverrouillage à 19:05 -> rappel avec actions + reverrouillage à 19:08
    assert sched.on_screen_unlocked(base + timedelta(minutes=65)) is True
    assert backend.notifications[-1][3] is not None
    sched.tick(base + timedelta(minutes=67))
    assert backend.locks == 1
    sched.tick(base + timedelta(minutes=68))
    assert backend.locks == 2


def test_snooze_delays_lock_and_clears_warm_filter():
    base, _, _, backend, sched = _make_setup()
    sched.tick(base + timedelta(minutes=45))
    assert sched.state.warm_filter_active

    ok, _ = sched.snooze(30, base + timedelta(minutes=45))
    assert ok
    # Repoussé de 19:00 à 19:30 -> on est à 45 min avant, donc warm filter coupé
    assert not sched.state.warm_filter_active
    assert sched.state.warm_filter_intensity == 0.0
    st = sched.get_status(base + timedelta(minutes=45))
    assert st["label"].startswith("⏸ +")

    # À 19:05, toujours pas verrouillé
    sched.tick(base + timedelta(minutes=65))
    assert backend.locks == 0

    # À 19:30, verrouillage déclenché
    sched.tick(base + timedelta(minutes=90))
    assert backend.locks == 1


def test_film_mode_only_ignores_one_event_and_rearms():
    base, evt1, _, backend, sched = _make_setup()

    # Trop tôt (> 60 min avant 19:00) -> refusé
    ok, _ = sched.activate_film_mode(base - timedelta(minutes=30))
    assert not ok

    # À 18:10 (50 min avant 19:00) -> accepté pour evt1
    ok, _ = sched.activate_film_mode(base + timedelta(minutes=10))
    assert ok
    assert sched.state.film_event_key == evt1.key
    st = sched.tick(base + timedelta(minutes=60))
    assert st["film_active"]
    assert st["label"] == "🎬 Film Mode"
    assert backend.locks == 0
    assert sched.on_screen_unlocked(base + timedelta(minutes=70)) is False

    # Après fin de evt1 (21:05) -> réarmement automatique pour evt2 (22:00)
    st = sched.tick(base + timedelta(minutes=185))
    assert not st["film_active"]
    assert sched.state.film_event_key is None

    # evt2 verrouille normalement à 22:00
    sched.tick(base + timedelta(minutes=240))
    assert backend.locks == 1


def test_quick_cutoff_survives_caldav_sync_and_sync_error_exposed():
    base, _, _, backend, sched = _make_setup()
    ok, msg = sched.add_quick_cutoff(in_minutes=15, duration_minutes=20, now=base)
    assert ok
    expected_hhmm = (base + timedelta(minutes=15)).astimezone().strftime("%H:%M")
    assert expected_hhmm in msg

    # Une synchro CalDAV ne doit pas écraser la coupure rapide locale
    sched.set_events([], base + timedelta(minutes=1))
    assert len(sched.events) == 1
    assert sched.events[0].uid.startswith("local-")

    # Erreur de synchro visible dans le statut
    sched.set_sync_error("Réseau indisponible")
    assert sched.get_status(base)["last_sync_error"] == "Réseau indisponible"
    # Effacée à la synchro suivante réussie
    sched.set_events([], base + timedelta(minutes=2))
    assert sched.get_status(base)["last_sync_error"] is None
