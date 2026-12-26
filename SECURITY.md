# Security Policy

## Reporting a Vulnerability

If you discover a security issue in **ADHDesktop** (for example, related to credential storage, IPC socket permissions, CalDAV handling, or file writes), please **do not** open a public issue containing exploit details.

Instead, report it privately via **GitHub Security Advisories** ("Report a vulnerability" in the Security tab).

## Security Design Notes

- Local configuration containing optional Nextcloud app passwords is written atomically inside `~/.config/adhdesktop/` (mode `0700`) with file mode `0600`.
- The Unix IPC socket (`$XDG_RUNTIME_DIR/adhdesktop.sock`) is restricted to mode `0600`.
- Nextcloud authentication uses Login Flow v2 to issue revocable app passwords rather than storing your primary account password.
- No telemetry or analytics are sent anywhere.
