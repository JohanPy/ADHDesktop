"""Nextcloud authentication via Login Flow v2 (browser authorization)."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import shutil
import subprocess
import threading
import time
import webbrowser

import requests

from adhdesktop.i18n import _

logger = logging.getLogger(__name__)
USER_AGENT = "ADHDesktop/1.0"


@dataclass(frozen=True)
class LoginFlowSession:
    login_url: str
    poll_endpoint: str
    poll_token: str


@dataclass(frozen=True)
class LoginCredentials:
    server: str
    login_name: str
    app_password: str


class LoginFlowError(RuntimeError):
    """Error during the Nextcloud authentication flow."""


def start_login_flow(server_url: str, timeout: int = 15) -> LoginFlowSession:
    """Start a Nextcloud Login Flow v2 session."""
    base = server_url.strip().rstrip("/")
    if not base.startswith(("https://", "http://")):
        raise LoginFlowError(_("Invalid Nextcloud server URL: {url}").format(url=repr(server_url)))

    endpoint = f"{base}/index.php/login/v2"
    try:
        resp = requests.post(
            endpoint,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise LoginFlowError(_("Unable to reach {endpoint}: {error}").format(endpoint=endpoint, error=exc)) from exc

    if resp.status_code != 200:
        raise LoginFlowError(
            _("Nextcloud server rejected Login Flow v2 (HTTP {code}).").format(code=resp.status_code)
        )

    try:
        payload = resp.json()
        login_url = payload["login"]
        poll_endpoint = payload["poll"]["endpoint"]
        poll_token = payload["poll"]["token"]
    except (ValueError, KeyError, TypeError) as exc:
        raise LoginFlowError(_("Invalid Login Flow v2 response: {error}").format(error=exc)) from exc

    return LoginFlowSession(
        login_url=login_url,
        poll_endpoint=poll_endpoint,
        poll_token=poll_token,
    )


def open_in_browser(url: str) -> bool:
    """Open the authorization URL in the default browser."""
    xdg_open = shutil.which("xdg-open")
    if xdg_open:
        try:
            subprocess.Popen(
                [xdg_open, url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        except OSError as exc:
            logger.warning("xdg-open failed: %s", exc)
    try:
        return webbrowser.open(url)
    except Exception as exc:
        logger.warning("webbrowser.open failed: %s", exc)
        return False


def poll_login_flow(
    session: LoginFlowSession,
    cancel_event: threading.Event | None = None,
    timeout: float = 300.0,
    interval: float = 2.0,
) -> LoginCredentials:
    """Wait for browser approval and return the generated app password."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cancel_event and cancel_event.is_set():
            raise LoginFlowError(_("Connection canceled by user."))
        try:
            resp = requests.post(
                session.poll_endpoint,
                data={"token": session.poll_token},
                headers={"User-Agent": USER_AGENT},
                timeout=15,
            )
        except requests.RequestException as exc:
            logger.warning("Temporary error polling Login Flow v2: %s", exc)
        else:
            if resp.status_code == 200:
                try:
                    data = resp.json()
                    return LoginCredentials(
                        server=data["server"],
                        login_name=data["loginName"],
                        app_password=data["appPassword"],
                    )
                except (ValueError, KeyError, TypeError) as exc:
                    raise LoginFlowError(_("Invalid credentials returned: {error}").format(error=exc)) from exc
            if resp.status_code != 404:
                raise LoginFlowError(
                    _("Unexpected error while waiting for approval (HTTP {code}).").format(code=resp.status_code)
                )

        if cancel_event:
            if cancel_event.wait(interval):
                raise LoginFlowError(_("Connection canceled by user."))
        else:
            time.sleep(interval)

    raise LoginFlowError(_("Timed out (5 min): connection was not approved in the browser."))
