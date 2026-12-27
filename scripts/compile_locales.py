#!/usr/bin/env python3
"""Extract, compile, and validate gettext catalogs (.pot / .po -> .mo) for ADHDesktop."""

from __future__ import annotations

import argparse
import ast
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "adhdesktop"
LOCALE_DIR = SRC_DIR / "locale"
POT_PATH = LOCALE_DIR / "adhdesktop.pot"
LANGUAGES = ("en", "fr", "it", "es", "de")
PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


def _escape_po(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\t", "\\t")
        .replace("\n", "\\n")
    )


def _unescape_po(s: str) -> str:
    return (
        s.replace(r"\\", "\x00")
        .replace(r"\n", "\n")
        .replace(r"\t", "\t")
        .replace(r'\"', '"')
        .replace("\x00", "\\")
    )


def extract_msgids_from_source(src_dir: Path = SRC_DIR) -> list[str]:
    """Walk Python ASTs to extract all static string literals passed to _(), _N(), ngettext()."""
    found: set[str] = set()
    for py_path in sorted(src_dir.glob("*.py")):
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Name):
                continue
            name = node.func.id
            if name in ("_", "_N") and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str) and arg0.value:
                    found.add(arg0.value)
            elif name == "ngettext" and len(node.args) >= 2:
                for arg in (node.args[0], node.args[1]):
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value:
                        found.add(arg.value)
    return sorted(found)


def write_po_file(
    path: Path,
    entries: list[tuple[str, str]],
    lang: str | None = None,
    plural_forms: str = "nplurals=2; plural=(n != 1);",
) -> None:
    """Write a clean UTF-8 .pot (lang=None) or .po file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    header_lines = [
        "# ADHDesktop gettext catalog",
        "# Copyright (C) 2026 ADHDesktop Contributors",
        "# This file is distributed under the same license as the ADHDesktop package (GPL-3.0-or-later).",
        'msgid ""',
        'msgstr ""',
        '"Project-Id-Version: ADHDesktop 1.0.0\\n"',
        '"Report-Msgid-Bugs-To: https://github.com/JohanPy/ADHDesktop/issues\\n"',
        '"POT-Creation-Date: 2026-12-26 12:00+0000\\n"',
    ]
    if lang:
        header_lines.append(f'"Language: {lang}\\n"')
    header_lines.extend(
        [
            '"MIME-Version: 1.0\\n"',
            '"Content-Type: text/plain; charset=UTF-8\\n"',
            '"Content-Transfer-Encoding: 8bit\\n"',
            f'"Plural-Forms: {plural_forms}\\n"',
            "",
        ]
    )
    lines = header_lines
    for mid, mstr in entries:
        lines.append(f'msgid "{_escape_po(mid)}"')
        lines.append(f'msgstr "{_escape_po(mstr)}"')
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def parse_po_entries(path: Path) -> list[tuple[str, str]]:
    """Minimal PO parser returning (msgid, msgstr) pairs (excluding header)."""
    entries: list[tuple[str, str]] = []
    cur_msgid: list[str] = []
    cur_msgstr: list[str] = []
    state: str | None = None

    def _flush() -> None:
        nonlocal cur_msgid, cur_msgstr, state
        if state is not None:
            mid = _unescape_po("".join(cur_msgid))
            mstr = _unescape_po("".join(cur_msgstr))
            if mid != "":
                entries.append((mid, mstr))
        cur_msgid = []
        cur_msgstr = []
        state = None

    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            _flush()
            continue
        if line.startswith("#"):
            continue
        if line.startswith("msgid "):
            _flush()
            state = "msgid"
            cur_msgid.append(line[6:].strip()[1:-1])
        elif line.startswith("msgstr "):
            state = "msgstr"
            cur_msgstr.append(line[7:].strip()[1:-1])
        elif line.startswith('"') and line.endswith('"') and state is not None:
            val = line[1:-1]
            if state == "msgid":
                cur_msgid.append(val)
            else:
                cur_msgstr.append(val)
    _flush()
    return entries


def validate_po(lang: str, po_path: Path, expected_msgids: set[str] | None = None) -> list[str]:
    errors: list[str] = []
    if not po_path.exists():
        return [f"[{lang}] missing catalog: {po_path}"]
    entries = parse_po_entries(po_path)
    seen: set[str] = set()
    for mid, mstr in entries:
        seen.add(mid)
        if not mstr.strip():
            errors.append(f"[{lang}] empty msgstr for msgid: {mid!r}")
            continue
        ph_src = sorted(PLACEHOLDER_RE.findall(mid))
        ph_dst = sorted(PLACEHOLDER_RE.findall(mstr))
        if ph_src != ph_dst:
            errors.append(
                f"[{lang}] placeholder mismatch for {mid!r}: src={ph_src} dst={ph_dst}"
            )
    if expected_msgids is not None:
        missing = sorted(expected_msgids - seen)
        for mid in missing:
            errors.append(f"[{lang}] missing msgid: {mid!r}")
    return errors


def compile_po(po_path: Path, mo_path: Path) -> None:
    msgfmt = shutil.which("msgfmt")
    if not msgfmt:
        raise RuntimeError("msgfmt not found. Install gettext (e.g. sudo apt install gettext).")
    mo_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([msgfmt, "--check", "-o", str(mo_path), str(po_path)], check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract, compile, and validate ADHDesktop gettext catalogs")
    parser.add_argument("--extract", action="store_true", help="Regenerate adhdesktop.pot from Python ASTs")
    parser.add_argument("--check", action="store_true", help="Fail on missing/empty translations or placeholder mismatches")
    args = parser.parse_args(argv)

    if args.extract:
        msgids = extract_msgids_from_source(SRC_DIR)
        write_po_file(POT_PATH, [(m, "") for m in msgids], lang=None)
        print(f"Extracted {len(msgids)} msgids -> {POT_PATH.relative_to(ROOT)}")
        if not args.check:
            return 0

    all_errors: list[str] = []
    expected: set[str] | None = None
    if POT_PATH.exists():
        expected = {mid for mid, _ in parse_po_entries(POT_PATH)}
    if args.check:
        ast_msgids = set(extract_msgids_from_source(SRC_DIR))
        if expected is None:
            all_errors.append(f"[pot] missing template: {POT_PATH}")
        else:
            missing_in_pot = sorted(ast_msgids - expected)
            extra_in_pot = sorted(expected - ast_msgids)
            for mid in missing_in_pot:
                all_errors.append(f"[pot] msgid present in source but missing in .pot: {mid!r}")
            for mid in extra_in_pot:
                all_errors.append(f"[pot] obsolete msgid in .pot not present in source: {mid!r}")

    for lang in LANGUAGES:
        po_path = LOCALE_DIR / lang / "LC_MESSAGES" / "adhdesktop.po"
        mo_path = LOCALE_DIR / lang / "LC_MESSAGES" / "adhdesktop.mo"
        errs = validate_po(lang, po_path, expected_msgids=expected)
        all_errors.extend(errs)
        if not errs or not args.check:
            if po_path.exists():
                compile_po(po_path, mo_path)
                print(f"OK {lang}: {mo_path.relative_to(ROOT)} ({len(parse_po_entries(po_path))} entries)")

    if all_errors:
        for err in all_errors:
            print("ERROR:", err, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
