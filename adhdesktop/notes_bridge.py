"""Conflict-free Nextcloud Notes bridge (import inbox-tasks.md, read-only export tasks-overview.md)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import hashlib
import logging
import os
from pathlib import Path
import re
import tempfile
import time as _time
import unicodedata

from adhdesktop.config import Config, ThemeConfig
from adhdesktop.i18n import _
from adhdesktop.reservoir import BUCKET_TO_MINUTES, ReservoirEngine, ReservoirState

logger = logging.getLogger(__name__)

_DURATION_RE = re.compile(r"(?<!\w)(15m|30m|1h|2h\+)(?!\w)", flags=re.IGNORECASE)


def _render_inbox_header(config: Config) -> str:
    tags = " ".join(
        f"#{_strip_accents(t.name).replace(' ', '-')}"
        for t in config.reservoir.themes[:5]
        if t.name.strip()
    )
    hint = f"{tags}, 15m/30m/1h/2h+" if tags else "15m/30m/1h/2h+"
    comment = _("One idea per line (optional: {hint})").format(hint=hint)
    return f"# {_('Task Inbox')}\n\n<!-- {comment} -->\n\n"
_TAG_RE = re.compile(r"(?<!\S)#([A-Za-zÀ-ÖØ-öø-ÿ0-9_-]+)")
_CHECKED_RE = re.compile(r"^\s*[-*]\s*\[[xX]\]\s*")
_BULLET_RE = re.compile(r"^\s*(?:[-*]\s*\[\s\]\s*|[-*]\s+)")


def _strip_accents(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in norm if not unicodedata.combining(ch)).lower()


def _line_hash(raw_line: str) -> str:
    normalized = " ".join(raw_line.strip().split()).lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".notes-", suffix=".md.tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def ensure_notes_dir(config: Config) -> Path:
    notes_dir = Path(os.path.expanduser(config.reservoir.notes_dir))
    notes_dir.mkdir(parents=True, exist_ok=True)
    inbox_path = notes_dir / config.reservoir.inbox_filename
    if not inbox_path.exists():
        _atomic_write(inbox_path, _render_inbox_header(config))
    return notes_dir


def detect_conflicted_copies(notes_dir: Path) -> list[str]:
    """Detect any `*conflicted copy*` files created by Nextcloud sync."""
    if not notes_dir.exists():
        return []
    found: list[str] = []
    for entry in sorted(notes_dir.iterdir()):
        if "conflicted copy" in entry.name.lower():
            found.append(entry.name)
    return found


def parse_inbox_line(raw_line: str, themes: list[ThemeConfig]) -> dict | None:
    """Parse a raw inbox line (no mandatory syntax)."""
    stripped = raw_line.strip()
    if not stripped:
        return None
    if stripped.startswith("#") or stripped.startswith("<!--") or stripped.startswith("---"):
        return None
    if _CHECKED_RE.match(stripped):
        return None

    content = _BULLET_RE.sub("", stripped).strip()
    if not content:
        return None

    h = _line_hash(stripped)
    theme_map = {_strip_accents(t.name): t.name for t in themes}
    matched_theme: str | None = None
    matched_bucket: str | None = None

    def _replace_tag(match: re.Match) -> str:
        nonlocal matched_theme
        key = _strip_accents(match.group(1))
        if matched_theme is None and key in theme_map:
            matched_theme = theme_map[key]
            return ""
        return match.group(0)

    content = _TAG_RE.sub(_replace_tag, content)

    dur_m = _DURATION_RE.search(content)
    if dur_m:
        token = dur_m.group(1).lower()
        if token in BUCKET_TO_MINUTES:
            matched_bucket = token
            content = (content[: dur_m.start()] + content[dur_m.end() :]).strip()

    title = " ".join(content.split()).strip(" -—:")
    if not title:
        title = _BULLET_RE.sub("", stripped).strip()

    return {
        "hash": h,
        "title": title,
        "theme": matched_theme,
        "estimated_bucket": matched_bucket,
    }


def scan_inbox(
    config: Config,
    reservoir: ReservoirEngine,
    now_ts: float | None = None,
) -> dict:
    """Import new lines from inbox-tasks.md into status='inbox' (with mtime guard)."""
    if not config.features.notes_bridge:
        return {"imported_count": 0, "conflicted_copies": [], "skipped_too_fresh": False}

    notes_dir = Path(os.path.expanduser(config.reservoir.notes_dir))
    conflicts = detect_conflicted_copies(notes_dir)
    inbox_path = notes_dir / config.reservoir.inbox_filename
    if not inbox_path.exists():
        return {"imported_count": 0, "conflicted_copies": conflicts, "skipped_too_fresh": False}

    stat_res = inbox_path.stat()
    ref_ts = now_ts if now_ts is not None else _time.time()
    age = ref_ts - stat_res.st_mtime
    if age < config.reservoir.inbox_min_age_seconds:
        return {"imported_count": 0, "conflicted_copies": conflicts, "skipped_too_fresh": True}

    text = inbox_path.read_text(encoding="utf-8")
    parsed_items: list[dict] = []
    present_hashes: set[str] = set()
    for line in text.splitlines():
        item = parse_inbox_line(line, config.reservoir.themes)
        if item is not None:
            parsed_items.append(item)
            present_hashes.add(item["hash"])

    known_hashes = set(reservoir.state.active_inbox_hashes)
    imported = 0
    for item in parsed_items:
        h = item["hash"]
        if h in known_hashes:
            continue
        reservoir.add_task(
            title=item["title"],
            theme=item["theme"],
            status="inbox",
            estimated_bucket=item["estimated_bucket"],
            estimated_minutes=BUCKET_TO_MINUTES.get(item["estimated_bucket"], 30) if item["estimated_bucket"] else 30,
        )
        known_hashes.add(h)
        imported += 1

    reservoir.state.active_inbox_hashes = sorted(h for h in known_hashes if h in present_hashes)
    reservoir.state.last_inbox_mtime = stat_res.st_mtime
    reservoir._persist()
    return {"imported_count": imported, "conflicted_copies": conflicts, "skipped_too_fresh": False}


def append_inbox_line(config: Config, line: str) -> Path:
    """Append a line to inbox-tasks.md (useful from mobile/CLI scripts)."""
    notes_dir = ensure_notes_dir(config)
    inbox_path = notes_dir / config.reservoir.inbox_filename
    clean = line.strip()
    if not clean:
        return inbox_path
    existing = inbox_path.read_text(encoding="utf-8") if inbox_path.exists() else _render_inbox_header(config)
    sep = "" if existing.endswith("\n") else "\n"
    _atomic_write(inbox_path, existing + sep + f"- {clean}\n")
    return inbox_path


def add_inbox_item(
    config: Config,
    reservoir: ReservoirEngine,
    raw_text: str,
    write_note: bool = True,
):
    """Parse, optionally append to inbox-tasks.md, record hash, and add to reservoir inbox."""
    clean = " ".join((raw_text or "").strip().splitlines()).strip()
    parsed = parse_inbox_line(f"- {clean}", config.reservoir.themes)
    if parsed is None:
        parsed = {
            "hash": _line_hash(f"- {clean}"),
            "title": clean,
            "theme": None,
            "estimated_bucket": None,
        }
    if write_note and config.features.notes_bridge:
        append_inbox_line(config, clean)
        known = set(reservoir.state.active_inbox_hashes)
        known.add(parsed["hash"])
        reservoir.state.active_inbox_hashes = sorted(known)
    bucket = parsed["estimated_bucket"]
    return reservoir.add_task(
        title=parsed["title"],
        theme=parsed["theme"],
        status="inbox",
        estimated_bucket=bucket,
        estimated_minutes=BUCKET_TO_MINUTES.get(bucket, 30) if bucket else 30,
    )


def clear_inbox(
    config: Config,
    reservoir: ReservoirEngine,
    now_ts: float | None = None,
) -> tuple[bool, str]:
    """Clear inbox-tasks.md only if unmodified since the last scan."""
    notes_dir = Path(os.path.expanduser(config.reservoir.notes_dir))
    inbox_path = notes_dir / config.reservoir.inbox_filename
    if not inbox_path.exists():
        reservoir.state.active_inbox_hashes = []
        reservoir.state.last_inbox_mtime = None
        reservoir._persist()
        return True, _("{file} missing (already empty).").format(file=config.reservoir.inbox_filename)

    current_mtime = inbox_path.stat().st_mtime
    last_mtime = reservoir.state.last_inbox_mtime
    if last_mtime is None or abs(current_mtime - last_mtime) >= 0.01:
        scan_inbox(config, reservoir, now_ts=now_ts)
        return False, _(
            "{file} was modified since the last scan — clear canceled and rescan triggered to prevent data loss."
        ).format(file=config.reservoir.inbox_filename)

    _atomic_write(inbox_path, _render_inbox_header(config))
    reservoir.state.active_inbox_hashes = []
    reservoir.state.last_inbox_mtime = inbox_path.stat().st_mtime
    reservoir._persist()
    return True, _("{file} cleared cleanly.").format(file=config.reservoir.inbox_filename)


def _profile_emoji(profile: str | None) -> str:
    return {"urgent": "🔴", "focus": "🟡", "reportable": "🟢"}.get(profile or "focus", "🟡")


def _status_emoji(status: str) -> str:
    return {
        "active": "▶",
        "overtime": "⏰",
        "paused": "⏸",
        "done": "✅",
        "deferred": "📅",
    }.get(status, "·")


def render_overview_body(
    day_plan_status: dict,
    reservoir_state: ReservoirState,
    today: date,
) -> str:
    """Render deterministic body of tasks-overview.md (without timestamp header)."""
    lines: list[str] = [f"## {_('Today menu')}"]
    dp_tasks = day_plan_status.get("tasks", [])
    if not dp_tasks:
        lines.append(f"- _({_('no tasks planned')})_")
    else:
        for t in dp_tasks:
            st = _status_emoji(t.get("status", "pending"))
            pr = _profile_emoji(t.get("profile"))
            dur = f"{t.get('estimated_minutes', 30)}m"
            lines.append(f"- {st} {pr} {t.get('title', _('Task'))} ({dur})")

    lines.extend(["", f"## {_('Upcoming deadlines (7 days)')}"])
    limit_date = today + timedelta(days=7)
    upcoming: list[tuple[date, str]] = []
    for t in reservoir_state.tasks:
        if t.status in ("done", "archived", "inbox") or not t.due_date:
            continue
        try:
            due = date.fromisoformat(t.due_date[:10])
        except ValueError:
            continue
        if due <= limit_date:
            upcoming.append((due, f"- {due.strftime('%Y-%m-%d')} — {t.title}" + (f" ({t.theme})" if t.theme else "")))
    upcoming.sort(key=lambda pair: pair[0])
    lines.extend([line for _due, line in upcoming] or [f"- _({_('no upcoming deadlines')})_"])

    lines.extend(["", f"## {_('Waiting')}"])
    waiting = [t for t in reservoir_state.tasks if t.status == "waiting"]
    if not waiting:
        lines.append(f"- _({_('nothing waiting')})_")
    else:
        for t in waiting:
            who = f" — {t.waiting_for}" if t.waiting_for else ""
            fw = f" ({_('follow-up')} {t.waiting_followup_date})" if t.waiting_followup_date else ""
            lines.append(f"- ⏳ {t.title}{who}{fw}")

    lines.extend(["", f"## {_('Backlog by theme')}"])
    by_theme: dict[str, list] = {}
    for t in reservoir_state.tasks:
        if t.status in ("open", "in_progress"):
            key = t.theme or _("No theme")
            by_theme.setdefault(key, []).append(t)
    if not by_theme:
        lines.append(f"- _({_('backlog empty')})_")
    else:
        for th_name in sorted(by_theme.keys()):
            lines.append(f"### {th_name}")
            for t in by_theme[th_name]:
                dur = t.estimated_bucket or f"{t.estimated_minutes}m"
                en = " 🧠" if t.energy == "high" else (" ⚙️" if t.energy == "low" else "")
                step = f" — _{_('next:')} {t.next_subtasks[0]}_" if t.next_subtasks else ""
                lines.append(f"- {t.title} ({dur}{en}){step}")

    lines.extend(["", f"## {_('To triage (inbox)')}"])
    inbox = [t for t in reservoir_state.tasks if t.status == "inbox"]
    if not inbox:
        lines.append(f"- _({_('inbox empty')})_")
    else:
        for t in inbox:
            lines.append(f"- 📥 {t.title}")

    return "\n".join(lines).rstrip() + "\n"


def _extract_existing_body(content: str) -> str:
    parts = content.split("\n## ", 1)
    if len(parts) == 2:
        return "## " + parts[1].rstrip() + "\n"
    return content


def export_overview(
    config: Config,
    day_plan_status: dict,
    reservoir_state: ReservoirState,
    now: datetime | None = None,
) -> tuple[bool, Path | None]:
    """Export tasks-overview.md only when the meaningful body changed (zero sync spam)."""
    if not config.features.notes_bridge:
        return False, None
    ref = now or datetime.now().astimezone()
    notes_dir = Path(os.path.expanduser(config.reservoir.notes_dir))
    notes_dir.mkdir(parents=True, exist_ok=True)
    overview_path = notes_dir / config.reservoir.overview_filename

    new_body = render_overview_body(day_plan_status, reservoir_state, ref.date())
    if overview_path.exists():
        try:
            existing_body = _extract_existing_body(overview_path.read_text(encoding="utf-8"))
            if existing_body == new_body:
                return False, overview_path
        except OSError:
            pass

    title = f"# {_('Task Overview (read-only — ADHDesktop)')}"
    updated_line = f"_{_('Updated on')} {ref.strftime('%Y-%m-%d %H:%M')}_"
    full = f"{title}\n{updated_line}\n\n{new_body}"
    _atomic_write(overview_path, full)
    return True, overview_path
