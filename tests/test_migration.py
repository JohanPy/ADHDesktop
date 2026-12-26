"""Tests for non-destructive legacy `coupure` -> `adhdesktop` migration."""

from __future__ import annotations

import os
import stat

from adhdesktop.config import migrate_legacy_paths


def test_migrate_legacy_paths_copies_without_deleting_or_overwriting(tmp_path):
    legacy_cfg = tmp_path / "legacy_cfg"
    legacy_data = tmp_path / "legacy_data"
    legacy_cache = tmp_path / "legacy_cache"
    new_cfg = tmp_path / "new_cfg"
    new_data = tmp_path / "new_data"
    new_cache = tmp_path / "new_cache"

    legacy_cfg.mkdir()
    legacy_data.mkdir()
    legacy_cache.mkdir()
    (legacy_cfg / "config.toml").write_text('[general]\nlanguage = "fr"\n', encoding="utf-8")
    os.chmod(legacy_cfg / "config.toml", 0o600)
    (legacy_data / "tasks.json").write_text('{"schema_version": 1, "tasks": []}', encoding="utf-8")
    (legacy_data / "time_log.jsonl").write_text("{}\n", encoding="utf-8")
    (legacy_cache / "events.json").write_text('{"events": []}', encoding="utf-8")

    # Pre-existing target file must NOT be overwritten
    new_data.mkdir()
    (new_data / "tasks.json").write_text('{"schema_version": 1, "tasks": [{"id": "keep"}]}', encoding="utf-8")

    migrated = migrate_legacy_paths(
        config_dir=new_cfg,
        data_dir=new_data,
        cache_dir=new_cache,
        legacy_config_dir=legacy_cfg,
        legacy_data_dir=legacy_data,
        legacy_cache_dir=legacy_cache,
    )
    assert migrated is True
    # Config migrated with strict 0600 / 0700 modes
    assert (new_cfg / "config.toml").read_text(encoding="utf-8") == '[general]\nlanguage = "fr"\n'
    assert stat.S_IMODE((new_cfg / "config.toml").stat().st_mode) == 0o600
    assert stat.S_IMODE(new_cfg.stat().st_mode) == 0o700
    # Legacy originals untouched
    assert (legacy_cfg / "config.toml").exists()
    # Existing target preserved
    assert '"keep"' in (new_data / "tasks.json").read_text(encoding="utf-8")
    # Missing files migrated
    assert (new_data / "time_log.jsonl").exists()
    assert (new_cache / "events.json").exists()

    # Second run is a clean no-op
    assert (
        migrate_legacy_paths(
            config_dir=new_cfg,
            data_dir=new_data,
            cache_dir=new_cache,
            legacy_config_dir=legacy_cfg,
            legacy_data_dir=legacy_data,
            legacy_cache_dir=legacy_cache,
        )
        is False
    )
