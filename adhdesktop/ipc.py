"""Local Unix-socket IPC (JSON-lines) between the `adhdesktop` CLI and daemon."""

from __future__ import annotations

import fcntl
import json
import logging
import os
from pathlib import Path
import socket
import threading
from typing import Callable

from adhdesktop.i18n import _

logger = logging.getLogger(__name__)


def default_socket_path() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "adhdesktop.sock"
    return Path.home() / ".cache" / "adhdesktop" / "adhdesktop.sock"


def default_lock_path() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "adhdesktop.lock"
    return Path.home() / ".cache" / "adhdesktop" / "adhdesktop.lock"


def acquire_instance_lock(lock_path: Path | None = None):
    """Acquire a non-blocking flock lock to prevent two simultaneous daemon instances."""
    path = lock_path or default_lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    fh.seek(0)
    fh.truncate()
    fh.write(f"{os.getpid()}\n")
    fh.flush()
    return fh


class IPCServer:
    """Minimal Unix socket server dispatching each JSON request to a handler."""

    def __init__(
        self,
        handler: Callable[[dict], dict],
        socket_path: Path | None = None,
    ) -> None:
        self.handler = handler
        self.socket_path = socket_path or default_socket_path()
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            self.socket_path.unlink()

        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(self.socket_path))
        os.chmod(self.socket_path, 0o600)
        sock.listen(5)
        sock.settimeout(0.5)
        self._sock = sock

        self._stop.clear()
        self._thread = threading.Thread(target=self._serve_loop, daemon=True, name="adhdesktop-ipc")
        self._thread.start()
        logger.info("IPC server ready on %s", self.socket_path)

    def _serve_loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2.0)
                try:
                    data = b""
                    while not data.endswith(b"\n") and len(data) < 65536:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    if not data:
                        continue
                    request = json.loads(data.decode("utf-8"))
                    response = self.handler(request)
                    raw_resp = (json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8")
                except Exception as exc:
                    logger.warning("IPC request error: %s", exc)
                    raw_resp = (json.dumps({"ok": False, "message": str(exc)}, ensure_ascii=False) + "\n").encode("utf-8")
                try:
                    conn.sendall(raw_resp)
                except OSError:
                    pass

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        if self.socket_path.exists():
            try:
                self.socket_path.unlink()
            except OSError:
                pass


def send_command(
    command: str,
    args: dict | None = None,
    socket_path: Path | None = None,
    timeout: float = 5.0,
) -> dict:
    """Send a JSON command to the daemon over Unix socket."""
    path = socket_path or default_socket_path()
    if not path.exists():
        raise ConnectionError(_("The ADHDesktop daemon does not appear to be running (socket not found)."))
    payload = {"command": command, **(args or {})}
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(str(path))
        sock.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n") and len(data) < 131072:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
    if not data:
        raise ConnectionError(_("Empty response from the ADHDesktop daemon."))
    return json.loads(data.decode("utf-8"))
