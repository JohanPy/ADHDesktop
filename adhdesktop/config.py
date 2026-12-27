"""Atomic configuration loading, saving, and legacy migration (~/.config/adhdesktop/config.toml)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import tomllib
from urllib.parse import urlparse

from adhdesktop.i18n import SUPPORTED_LANGUAGES, _

logger = logging.getLogger(__name__)

APP_SLUG = "adhdesktop"
APP_ID = "org.adhdesktop.ADHDesktop"

_XDG_CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
_XDG_CACHE_HOME = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
_XDG_DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))

DEFAULT_CONFIG_DIR = _XDG_CONFIG_HOME / APP_SLUG
DEFAULT_CONFIG_PATH = DEFAULT_CONFIG_DIR / "config.toml"
DEFAULT_CACHE_DIR = _XDG_CACHE_HOME / APP_SLUG
EVENTS_CACHE_PATH = DEFAULT_CACHE_DIR / "events.json"
STATE_CACHE_PATH = DEFAULT_CACHE_DIR / "state.json"
BUSY_EVENTS_CACHE_PATH = DEFAULT_CACHE_DIR / "busy_events.json"
DAY_PLAN_CACHE_PATH = DEFAULT_CACHE_DIR / "day_plan.json"
DEFAULT_DATA_DIR = _XDG_DATA_HOME / APP_SLUG
TASKS_DATA_PATH = DEFAULT_DATA_DIR / "tasks.json"
DISCOVERY_STATE_PATH = DEFAULT_DATA_DIR / "discovery_state.json"
TIME_LOG_PATH = DEFAULT_DATA_DIR / "time_log.jsonl"
AUTOSTART_DIR = _XDG_CONFIG_HOME / "autostart"
AUTOSTART_PATH = AUTOSTART_DIR / f"{APP_ID}.desktop"

LEGACY_CONFIG_DIR = _XDG_CONFIG_HOME / "coupure"
LEGACY_DATA_DIR = _XDG_DATA_HOME / "coupure"
LEGACY_CACHE_DIR = _XDG_CACHE_HOME / "coupure"

DEFAULT_CALDAV_URL = ""
DEFAULT_USERNAME = ""
DEFAULT_PARKING_FILE = str(Path.home() / "Documents" / "ADHDesktop" / "idea-parking.md")
DEFAULT_EDITOR = ""  # Auto-detected per desktop environment when empty
DEFAULT_BROWSER_NEW_WINDOW_CMD = ["firefox", "--new-window"]


def default_notes_dir(parking_file: str = DEFAULT_PARKING_FILE) -> str:
    """Derive the Nextcloud Notes/Tasks folder from the idea parking file path."""
    expanded = Path(os.path.expanduser(parking_file.strip() or DEFAULT_PARKING_FILE))
    return str(expanded.parent / "Notes" / "Tasks")


def migrate_legacy_paths(
    config_dir: Path = DEFAULT_CONFIG_DIR,
    data_dir: Path = DEFAULT_DATA_DIR,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    legacy_config_dir: Path = LEGACY_CONFIG_DIR,
    legacy_data_dir: Path = LEGACY_DATA_DIR,
    legacy_cache_dir: Path = LEGACY_CACHE_DIR,
) -> bool:
    """Non-destructively copy legacy `coupure` config/data/cache files if the new ones do not exist."""
    migrated = False

    def _copy_if_missing(src: Path, dst: Path, mode: int | None = None, dir_mode: int | None = None) -> bool:
        if not src.exists() or dst.exists():
            return False
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dir_mode is not None:
            os.chmod(dst.parent, dir_mode)
        shutil.copy2(src, dst)
        if mode is not None:
            os.chmod(dst, mode)
        return True

    if _copy_if_missing(
        legacy_config_dir / "config.toml",
        config_dir / "config.toml",
        mode=0o600,
        dir_mode=0o700,
    ):
        logger.info("Migrated legacy config to %s", config_dir / "config.toml")
        migrated = True

    for filename in ("tasks.json", "discovery_state.json", "time_log.jsonl"):
        if _copy_if_missing(legacy_data_dir / filename, data_dir / filename):
            logger.info("Migrated legacy data file %s", filename)
            migrated = True

    for filename in ("events.json", "busy_events.json", "state.json", "day_plan.json"):
        if _copy_if_missing(legacy_cache_dir / filename, cache_dir / filename):
            logger.info("Migrated legacy cache file %s", filename)
            migrated = True

    return migrated


@dataclass
class ContextPreset:
    name: str
    workspace_index: int | None = None  # 0-based internally; None = do not switch workspace

    def normalized(self) -> "ContextPreset":
        ws = None if self.workspace_index is None else max(0, int(self.workspace_index))
        return ContextPreset(name=self.name.strip() or _("Context"), workspace_index=ws)


def default_contexts() -> list[ContextPreset]:
    return [
        ContextPreset(_("Work"), 0),
        ContextPreset(_("Deep Work"), 1),
        ContextPreset(_("Admin"), 2),
    ]


@dataclass
class DayPlanConfig:
    enabled: bool = True
    buffer_ratio: float = 0.30
    workdays: list[int] = field(default_factory=lambda: [0, 1, 2, 3, 4])
    busy_calendar_url: str = ""
    busy_user_email: str = ""
    task_t5_minutes: int = 5
    buffer_minutes: int = 3
    afk_pause_minutes: int = 10
    isolation_enabled_default: bool = True
    browser_new_window_cmd: list[str] = field(default_factory=lambda: list(DEFAULT_BROWSER_NEW_WINDOW_CMD))
    contexts: list[ContextPreset] = field(default_factory=default_contexts)
    ignition_minutes: int = 5
    ignition_auto_continue_seconds: int = 60
    calibration_min_samples: int = 3
    calibration_window_size: int = 20

    def normalized(self) -> "DayPlanConfig":
        ratio = max(0.0, min(0.8, float(self.buffer_ratio)))
        days = sorted({int(d) for d in self.workdays if 0 <= int(d) <= 6})
        cmd = [str(part).strip() for part in self.browser_new_window_cmd if str(part).strip()]
        if not cmd:
            cmd = list(DEFAULT_BROWSER_NEW_WINDOW_CMD)
        ctxs = [c.normalized() for c in self.contexts if c.name.strip()]
        return DayPlanConfig(
            enabled=bool(self.enabled),
            buffer_ratio=round(ratio, 4),
            workdays=days,
            busy_calendar_url=self.busy_calendar_url.strip(),
            busy_user_email=self.busy_user_email.strip(),
            task_t5_minutes=max(0, int(self.task_t5_minutes)),
            buffer_minutes=max(1, int(self.buffer_minutes)),
            afk_pause_minutes=max(0, int(self.afk_pause_minutes)),
            isolation_enabled_default=bool(self.isolation_enabled_default),
            browser_new_window_cmd=cmd,
            contexts=ctxs,
            ignition_minutes=max(1, int(self.ignition_minutes)),
            ignition_auto_continue_seconds=max(10, int(self.ignition_auto_continue_seconds)),
            calibration_min_samples=max(1, int(self.calibration_min_samples)),
            calibration_window_size=max(3, int(self.calibration_window_size)),
        )


@dataclass
class FeaturesConfig:
    reservoir: bool = False
    notes_bridge: bool = False
    templates_recurrences: bool = False
    routines_bar: bool = False
    ignition_5min: bool = False
    subtasks_tunnel: bool = False
    quick_capture: bool = False
    evening_recap: bool = False
    time_calibration: bool = False
    guided_discovery: bool = True

    def normalized(self) -> "FeaturesConfig":
        return FeaturesConfig(
            reservoir=bool(self.reservoir),
            notes_bridge=bool(self.notes_bridge),
            templates_recurrences=bool(self.templates_recurrences),
            routines_bar=bool(self.routines_bar),
            ignition_5min=bool(self.ignition_5min),
            subtasks_tunnel=bool(self.subtasks_tunnel),
            quick_capture=bool(self.quick_capture),
            evening_recap=bool(self.evening_recap),
            time_calibration=bool(self.time_calibration),
            guided_discovery=bool(self.guided_discovery),
        )


@dataclass
class ThemeConfig:
    name: str
    nature: str = "pro"  # "pro" | "domestic"
    context_name: str | None = None

    def normalized(self) -> "ThemeConfig":
        nat = self.nature if self.nature in ("pro", "domestic") else "pro"
        ctx = self.context_name.strip() if self.context_name else None
        return ThemeConfig(name=self.name.strip() or _("Theme"), nature=nat, context_name=ctx or None)


def default_themes() -> list[ThemeConfig]:
    return [
        ThemeConfig(_("Work"), "pro", _("Work")),
        ThemeConfig(_("Projects"), "pro", _("Deep Work")),
        ThemeConfig(_("Admin"), "pro", _("Admin")),
        ThemeConfig(_("Personal"), "pro", None),
        ThemeConfig(_("Home"), "domestic", None),
    ]


@dataclass
class RoutinePreset:
    name: str
    duration_minutes: int = 30
    profile: str = "reportable"
    theme: str | None = None

    def normalized(self) -> "RoutinePreset":
        prof = self.profile if self.profile in ("urgent", "focus", "reportable") else "reportable"
        th = self.theme.strip() if self.theme else None
        return RoutinePreset(
            name=self.name.strip() or _("Routine"),
            duration_minutes=max(5, int(self.duration_minutes)),
            profile=prof,
            theme=th or None,
        )


def default_routines() -> list[RoutinePreset]:
    return [
        RoutinePreset(_("🍽️ Meal"), 45, "reportable", None),
        RoutinePreset(_("☕ Break"), 15, "reportable", None),
        RoutinePreset(_("🧹 Quick Tidy"), 20, "reportable", _("Home")),
    ]


@dataclass
class ReservoirConfig:
    notes_dir: str = field(default_factory=default_notes_dir)
    inbox_filename: str = "inbox-tasks.md"
    overview_filename: str = "tasks-overview.md"
    inbox_min_age_seconds: int = 60
    default_multisession_block_minutes: int = 45
    themes: list[ThemeConfig] = field(default_factory=default_themes)
    routines: list[RoutinePreset] = field(default_factory=default_routines)

    def normalized(self) -> "ReservoirConfig":
        nd = os.path.expanduser(self.notes_dir.strip() or default_notes_dir())
        inbox = self.inbox_filename.strip() or "inbox-tasks.md"
        overview = self.overview_filename.strip() or "tasks-overview.md"
        themes = [t.normalized() for t in self.themes if t.name.strip()]
        routines = [r.normalized() for r in self.routines if r.name.strip()]
        return ReservoirConfig(
            notes_dir=nd,
            inbox_filename=inbox,
            overview_filename=overview,
            inbox_min_age_seconds=max(0, int(self.inbox_min_age_seconds)),
            default_multisession_block_minutes=max(10, int(self.default_multisession_block_minutes)),
            themes=themes,
            routines=routines,
        )


@dataclass
class Config:
    language: str = "auto"

    caldav_url: str = DEFAULT_CALDAV_URL
    username: str = DEFAULT_USERNAME
    app_password: str = ""
    parking_file: str = DEFAULT_PARKING_FILE
    editor: str = DEFAULT_EDITOR

    pre_landing_minutes: int = 20
    landing_minutes: int = 5
    relock_delay_minutes: int = 3
    sync_interval_minutes: int = 10
    countdown_horizon_hours: int = 4
    film_mode_window_minutes: int = 60

    warm_filter_enabled: bool = True
    warm_filter_gamma: str = "1.0:0.86:0.72"
    warm_filter_ramp_minutes: int = 5
    media_detection_enabled: bool = True

    day_plan: DayPlanConfig = field(default_factory=DayPlanConfig)
    features: FeaturesConfig = field(default_factory=FeaturesConfig)
    reservoir: ReservoirConfig = field(default_factory=ReservoirConfig)

    def normalized(self) -> "Config":
        """Return a copy with safe bounds applied."""
        lang = (self.language or "auto").strip().lower()
        if lang not in SUPPORTED_LANGUAGES:
            lang = "auto"
        pre = max(1, int(self.pre_landing_minutes))
        landing = max(0, min(int(self.landing_minutes), pre - 1 if pre > 1 else 0))
        parking = os.path.expanduser(self.parking_file.strip() or DEFAULT_PARKING_FILE)
        return Config(
            language=lang,
            caldav_url=self.caldav_url.strip(),
            username=self.username.strip(),
            app_password=self.app_password.strip(),
            parking_file=parking,
            editor=self.editor.strip(),
            pre_landing_minutes=pre,
            landing_minutes=landing,
            relock_delay_minutes=max(1, int(self.relock_delay_minutes)),
            sync_interval_minutes=max(1, int(self.sync_interval_minutes)),
            countdown_horizon_hours=max(1, int(self.countdown_horizon_hours)),
            film_mode_window_minutes=max(10, int(self.film_mode_window_minutes)),
            warm_filter_enabled=bool(self.warm_filter_enabled),
            warm_filter_gamma=self.warm_filter_gamma.strip() or "1.0:0.86:0.72",
            warm_filter_ramp_minutes=max(0, min(60, int(self.warm_filter_ramp_minutes))),
            media_detection_enabled=bool(self.media_detection_enabled),
            day_plan=self.day_plan.normalized(),
            features=self.features.normalized(),
            reservoir=self.reservoir.normalized(),
        )

    @property
    def is_configured(self) -> bool:
        return bool(self.caldav_url and self.username and self.app_password)

    def to_dict(self, include_secret: bool = False) -> dict:
        data = asdict(self)
        if not include_secret:
            data["has_password"] = bool(data.pop("app_password"))
        return data


def _toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _toml_str_array(values: list[str]) -> str:
    return "[" + ", ".join(f'"{_toml_escape(v)}"' for v in values) + "]"


def _toml_int_array(values: list[int]) -> str:
    return "[" + ", ".join(str(int(v)) for v in values) + "]"


def render_toml(config: Config) -> str:
    """Serialize Config to readable, commented TOML (zero external dependency)."""
    cfg = config.normalized()
    dp = cfg.day_plan
    lines = [
        "# Local ADHDesktop configuration (permissions 600, keep out of Git).",
        "# Edit directly or via the Preferences window from the tray icon.",
        "",
        "[general]",
        f'language = "{_toml_escape(cfg.language)}"',
        "",
        "[nextcloud]",
        f'caldav_url = "{_toml_escape(cfg.caldav_url)}"',
        f'username = "{_toml_escape(cfg.username)}"',
        f'app_password = "{_toml_escape(cfg.app_password)}"',
        "",
        "[parking]",
        f'parking_file = "{_toml_escape(cfg.parking_file)}"',
        f'editor = "{_toml_escape(cfg.editor)}"',
        "",
        "[timings]",
        f"pre_landing_minutes = {cfg.pre_landing_minutes}",
        f"landing_minutes = {cfg.landing_minutes}",
        f"relock_delay_minutes = {cfg.relock_delay_minutes}",
        f"sync_interval_minutes = {cfg.sync_interval_minutes}",
        f"countdown_horizon_hours = {cfg.countdown_horizon_hours}",
        f"film_mode_window_minutes = {cfg.film_mode_window_minutes}",
        "",
        "[visual]",
        f"warm_filter_enabled = {'true' if cfg.warm_filter_enabled else 'false'}",
        f'warm_filter_gamma = "{_toml_escape(cfg.warm_filter_gamma)}"',
        f"warm_filter_ramp_minutes = {cfg.warm_filter_ramp_minutes}",
        f"media_detection_enabled = {'true' if cfg.media_detection_enabled else 'false'}",
        "",
        "[day_plan]",
        f"enabled = {'true' if dp.enabled else 'false'}",
        f"buffer_ratio = {dp.buffer_ratio}",
        f"workdays = {_toml_int_array(dp.workdays)}",
        f'busy_calendar_url = "{_toml_escape(dp.busy_calendar_url)}"',
        f'busy_user_email = "{_toml_escape(dp.busy_user_email)}"',
        f"task_t5_minutes = {dp.task_t5_minutes}",
        f"buffer_minutes = {dp.buffer_minutes}",
        f"afk_pause_minutes = {dp.afk_pause_minutes}",
        f"isolation_enabled_default = {'true' if dp.isolation_enabled_default else 'false'}",
        f"browser_new_window_cmd = {_toml_str_array(dp.browser_new_window_cmd)}",
        f"ignition_minutes = {dp.ignition_minutes}",
        f"ignition_auto_continue_seconds = {dp.ignition_auto_continue_seconds}",
        f"calibration_min_samples = {dp.calibration_min_samples}",
        f"calibration_window_size = {dp.calibration_window_size}",
        "",
    ]
    for ctx in dp.contexts:
        lines.append("[[day_plan.contexts]]")
        lines.append(f'name = "{_toml_escape(ctx.name)}"')
        if ctx.workspace_index is not None:
            lines.append(f"workspace_index = {int(ctx.workspace_index)}")
        lines.append("")

    feat = cfg.features
    lines.extend(
        [
            "[features]",
            f"reservoir = {'true' if feat.reservoir else 'false'}",
            f"notes_bridge = {'true' if feat.notes_bridge else 'false'}",
            f"templates_recurrences = {'true' if feat.templates_recurrences else 'false'}",
            f"routines_bar = {'true' if feat.routines_bar else 'false'}",
            f"ignition_5min = {'true' if feat.ignition_5min else 'false'}",
            f"subtasks_tunnel = {'true' if feat.subtasks_tunnel else 'false'}",
            f"quick_capture = {'true' if feat.quick_capture else 'false'}",
            f"evening_recap = {'true' if feat.evening_recap else 'false'}",
            f"time_calibration = {'true' if feat.time_calibration else 'false'}",
            f"guided_discovery = {'true' if feat.guided_discovery else 'false'}",
            "",
        ]
    )

    res = cfg.reservoir
    lines.extend(
        [
            "[reservoir]",
            f'notes_dir = "{_toml_escape(res.notes_dir)}"',
            f'inbox_filename = "{_toml_escape(res.inbox_filename)}"',
            f'overview_filename = "{_toml_escape(res.overview_filename)}"',
            f"inbox_min_age_seconds = {res.inbox_min_age_seconds}",
            f"default_multisession_block_minutes = {res.default_multisession_block_minutes}",
            "",
        ]
    )
    for th in res.themes:
        lines.append("[[reservoir.themes]]")
        lines.append(f'name = "{_toml_escape(th.name)}"')
        lines.append(f'nature = "{_toml_escape(th.nature)}"')
        if th.context_name is not None:
            lines.append(f'context_name = "{_toml_escape(th.context_name)}"')
        lines.append("")
    for rt in res.routines:
        lines.append("[[reservoir.routines]]")
        lines.append(f'name = "{_toml_escape(rt.name)}"')
        lines.append(f"duration_minutes = {int(rt.duration_minutes)}")
        lines.append(f'profile = "{_toml_escape(rt.profile)}"')
        if rt.theme is not None:
            lines.append(f'theme = "{_toml_escape(rt.theme)}"')
        lines.append("")

    return "\n".join(lines)


def _flatten_toml(raw: dict) -> dict:
    """Accept TOML sections or flat keys."""
    flat: dict = {}
    for key, value in raw.items():
        if key in ("day_plan", "features", "reservoir"):
            continue
        if isinstance(value, dict):
            flat.update(value)
        else:
            flat[key] = value
    return flat


def _parse_day_plan_config(raw_dp: dict | None) -> DayPlanConfig:
    if not isinstance(raw_dp, dict):
        return DayPlanConfig()
    defaults = DayPlanConfig()
    kwargs: dict = {}
    for field_name in (
        "enabled",
        "buffer_ratio",
        "workdays",
        "busy_calendar_url",
        "busy_user_email",
        "task_t5_minutes",
        "buffer_minutes",
        "afk_pause_minutes",
        "isolation_enabled_default",
        "browser_new_window_cmd",
        "ignition_minutes",
        "ignition_auto_continue_seconds",
        "calibration_min_samples",
        "calibration_window_size",
    ):
        if field_name in raw_dp:
            kwargs[field_name] = raw_dp[field_name]
    if "contexts" in raw_dp and isinstance(raw_dp["contexts"], list):
        ctxs: list[ContextPreset] = []
        for item in raw_dp["contexts"]:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            ws_raw = item.get("workspace_index")
            ws_idx = None if ws_raw is None else int(ws_raw)
            ctxs.append(ContextPreset(name=str(item["name"]), workspace_index=ws_idx))
        kwargs["contexts"] = ctxs
    else:
        kwargs["contexts"] = defaults.contexts
    return DayPlanConfig(**kwargs).normalized()


def _parse_features_config(raw_feat: dict | None) -> FeaturesConfig:
    if not isinstance(raw_feat, dict):
        return FeaturesConfig()
    kwargs = {
        k: raw_feat[k]
        for k in (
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
        )
        if k in raw_feat
    }
    return FeaturesConfig(**kwargs).normalized()


def _parse_reservoir_config(raw_res: dict | None, parking_file: str) -> ReservoirConfig:
    if not isinstance(raw_res, dict):
        return ReservoirConfig(notes_dir=default_notes_dir(parking_file))
    kwargs: dict = {}
    for field_name in (
        "notes_dir",
        "inbox_filename",
        "overview_filename",
        "inbox_min_age_seconds",
        "default_multisession_block_minutes",
    ):
        if field_name in raw_res:
            kwargs[field_name] = raw_res[field_name]
    if "notes_dir" not in kwargs:
        kwargs["notes_dir"] = default_notes_dir(parking_file)

    if "themes" in raw_res and isinstance(raw_res["themes"], list):
        themes: list[ThemeConfig] = []
        for item in raw_res["themes"]:
            if isinstance(item, dict) and item.get("name"):
                themes.append(
                    ThemeConfig(
                        name=str(item["name"]),
                        nature=str(item.get("nature", "pro")),
                        context_name=item.get("context_name") or None,
                    )
                )
        kwargs["themes"] = themes

    if "routines" in raw_res and isinstance(raw_res["routines"], list):
        routines: list[RoutinePreset] = []
        for item in raw_res["routines"]:
            if isinstance(item, dict) and item.get("name"):
                routines.append(
                    RoutinePreset(
                        name=str(item["name"]),
                        duration_minutes=int(item.get("duration_minutes", 30)),
                        profile=str(item.get("profile", "reportable")),
                        theme=item.get("theme") or None,
                    )
                )
        kwargs["routines"] = routines

    return ReservoirConfig(**kwargs).normalized()


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> Config:
    if not path.exists():
        return Config()
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    raw_dp = raw.get("day_plan")
    raw_feat = raw.get("features")
    raw_res = raw.get("reservoir")
    flat = _flatten_toml(raw)
    base_keys = {k for k in asdict(Config()) if k not in ("day_plan", "features", "reservoir")}
    kwargs = {k: flat[k] for k in base_keys if k in flat}
    parking_file = str(kwargs.get("parking_file") or DEFAULT_PARKING_FILE)
    kwargs["day_plan"] = _parse_day_plan_config(raw_dp)
    kwargs["features"] = _parse_features_config(raw_feat)
    kwargs["reservoir"] = _parse_reservoir_config(raw_res, parking_file)
    return Config(**kwargs).normalized()


def save_config(config: Config, path: Path = DEFAULT_CONFIG_PATH) -> Path:
    """Atomic write with directory mode 0700 and file mode 0600."""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    content = render_toml(config)
    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".toml.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return path


def ensure_default_config(path: Path = DEFAULT_CONFIG_PATH) -> Path:
    if not path.exists():
        save_config(Config(), path)
    else:
        os.chmod(path, 0o600)
    return path


def _write_json_atomic(path: Path, payload: dict) -> None:
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".reset-", suffix=".json.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def reset_discovery_only(
    config_path: Path = DEFAULT_CONFIG_PATH,
    discovery_path: Path = DISCOVERY_STATE_PATH,
) -> Path:
    """Turn off progressive feature flags and reset discovery to Day 1 without losing tasks or settings."""
    cfg = load_config(config_path) if config_path.exists() else Config()
    cfg.features = FeaturesConfig(guided_discovery=True)
    save_config(cfg, config_path)
    _write_json_atomic(
        discovery_path,
        {
            "active_days": [],
            "dismissed_features": [],
            "snoozed_until": {},
            "deferred_today_by_feature": {},
            "last_prompted_date": None,
            "welcome_completed": False,
            "welcome_deferred_date": None,
            "simulated_day_offset": 0,
        },
    )
    return discovery_path


def reset_full_with_backup(
    config_dir: Path = DEFAULT_CONFIG_DIR,
    data_dir: Path = DEFAULT_DATA_DIR,
    cache_dir: Path = DEFAULT_CACHE_DIR,
) -> Path:
    """Back up existing config/data/cache files and reset ADHDesktop to a clean fresh install."""
    from datetime import datetime

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = data_dir / "backups" / f"reset-{stamp}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(backup_dir.parent, 0o700)
    os.chmod(backup_dir, 0o700)

    targets = [
        config_dir / "config.toml",
        data_dir / "tasks.json",
        data_dir / "discovery_state.json",
        data_dir / "time_log.jsonl",
        cache_dir / "day_plan.json",
        cache_dir / "events.json",
        cache_dir / "busy_events.json",
        cache_dir / "state.json",
    ]
    for path in targets:
        if path.exists():
            shutil.copy2(path, backup_dir / path.name)
            path.unlink()

    save_config(Config(), config_dir / "config.toml")
    return backup_dir


def server_url_from_caldav(caldav_url: str) -> str:
    """Extract the root Nextcloud URL from a CalDAV URL."""
    parsed = urlparse(caldav_url.strip())
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def _default_daemon_exec() -> str:
    venv_bin = Path(sys.prefix) / "bin" / "adhdesktop-daemon"
    if venv_bin.exists():
        return str(venv_bin)
    project_venv = Path(__file__).resolve().parent.parent / ".venv" / "bin" / "adhdesktop-daemon"
    if project_venv.exists():
        return str(project_venv)
    return "adhdesktop-daemon"


def is_autostart_enabled(path: Path = AUTOSTART_PATH) -> bool:
    return path.exists()


def set_autostart_enabled(
    enabled: bool,
    path: Path = AUTOSTART_PATH,
    exec_cmd: str | None = None,
) -> bool:
    if not enabled:
        if path.exists():
            path.unlink()
        return False

    cmd = exec_cmd or _default_daemon_exec()
    path.parent.mkdir(parents=True, exist_ok=True)
    desktop_entry = "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            "Name=ADHDesktop",
            "Comment=ADHD-friendly focus, breaks, and day-plan companion",
            f"Exec={cmd}",
            f"Icon={APP_ID}",
            "Terminal=false",
            "X-GNOME-Autostart-enabled=true",
            "X-KDE-autostart-after=panel",
            "X-GNOME-Autostart-Delay=5",
            "StartupNotify=false",
            "",
        ]
    )
    path.write_text(desktop_entry, encoding="utf-8")
    return True
