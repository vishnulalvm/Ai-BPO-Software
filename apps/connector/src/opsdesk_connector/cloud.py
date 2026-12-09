"""Talking to the company's Opsdesk. Every request goes out from here; nothing comes in.

Plain HTTPS with the standard library, through the proxy the computer is set up with, if any.
"""

import json
import ssl
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlencode

from . import __version__

API = "/api/v1/connector"
USER_AGENT = f"opsdesk-connector/{__version__}"


class CloudError(Exception):
    """Opsdesk answered no. ``detail`` is its sentence."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


class UnpairedError(CloudError):
    """Opsdesk does not know this computer (any more). It must be paired again."""


class OfflineError(Exception):
    """Opsdesk could not be reached. Trying again later is all there is to do."""


def _detail(body: bytes, fallback: str) -> str:
    try:
        said = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return fallback
    return str(said.get("detail") or said.get("title") or fallback) if isinstance(said, dict) else fallback


class Cloud:
    def __init__(self, server: str, token: str = "", *, timeout: float = 30.0) -> None:
        self.server = server.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _send(
        self,
        path: str,
        *,
        body: bytes,
        content_type: str,
        query: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        url = f"{self.server}{API}{path}" + (f"?{urlencode(query)}" if query else "")
        headers = {"Content-Type": content_type, "User-Agent": USER_AGENT, "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310 (our own server)
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:  # noqa: S310
                answer = response.read()
        except urllib.error.HTTPError as error:
            detail = _detail(error.read(), error.reason or "Opsdesk refused the request.")
            if error.code == 401:
                raise UnpairedError(error.code, detail) from error
            if error.code >= 500:
                raise OfflineError(f"Opsdesk answered {error.code}.") from error
            raise CloudError(error.code, detail) from error
        except (urllib.error.URLError, TimeoutError, ssl.SSLError, ConnectionError, OSError) as error:
            raise OfflineError(str(getattr(error, "reason", error))) from error
        if not answer:
            return None
        try:
            return json.loads(answer)
        except ValueError as error:
            # Something between here and Opsdesk answered in its place: a sign-in page of the office network.
            raise OfflineError("The answer did not come from Opsdesk.") from error

    def _json(self, path: str, body: dict[str, Any], *, timeout: float | None = None) -> Any:
        return self._send(path, body=json.dumps(body).encode(), content_type="application/json", timeout=timeout)

    def pair(self, code: str, *, name: str, platform: str) -> dict[str, Any]:
        paired: dict[str, Any] = self._json(
            "/pair", {"code": code, "name": name, "version": __version__, "platform": platform}
        )
        return paired

    def poll(self, health: dict[str, Any], *, wait: float) -> dict[str, Any]:
        """Ask for work. The request stays open up to ``wait`` seconds while there is none."""
        work: dict[str, Any] = self._json("/poll", {"health": health, "wait": wait}, timeout=wait + self.timeout)
        return work

    def answer(self, command: str, body: dict[str, Any]) -> None:
        try:
            self._json(f"/commands/{command}/result", body)
        except CloudError as error:
            if isinstance(error, UnpairedError) or error.status != 404:
                raise
            # Opsdesk no longer waits for this one. There is nobody to tell.

    def fetched(self, command: str, name: str, data: bytes) -> None:
        """Send the file a command asked for. This is the command's answer."""
        self._send(
            f"/commands/{command}/file",
            body=data,
            content_type="application/octet-stream",
            query={"name": name},
            timeout=max(self.timeout, 120.0),
        )

    def file(self, folder: str, name: str, mark: str, data: bytes) -> dict[str, Any]:
        """Send a file that arrived in a watched folder."""
        sent: dict[str, Any] = self._send(
            "/files",
            body=data,
            content_type="application/octet-stream",
            query={"folder": folder, "name": name, "mark": mark},
            timeout=max(self.timeout, 120.0),
        )
        return sent
