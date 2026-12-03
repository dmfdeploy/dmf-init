"""The installer's client for the service's three first-enrollment routes (decision 98, G9).

It calls `/v1/bootstrap`, `/v1/bootstrap/credential` and `/v1/bootstrap/confirm` on the internal
listener and no other route. The token file is read on each call and held nowhere. The client
logs nothing, and no error text holds a response body, the token or the one-time code.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TIMEOUT_SECONDS = 10
EVIDENCE_KEYS = {"session", "registry_version", "credential_id", "public_key", "cose_key", "pk",
                 "bind"}


class BootstrapError(Exception):
    """A route's answer the installer can't use. The text is fixed."""


class UnknownSession(BootstrapError):
    """`404`: the session is unknown, expired or done."""


class Refused(BootstrapError):
    """`409`: the service refused the call."""


class NotAuthorized(BootstrapError):
    """`401`: the token review didn't pass."""


class Unusable(BootstrapError):
    """Any other status, no answer, or an answer of the wrong form."""


FIXED = {401: (NotAuthorized, "the service didn't accept the installer's token"),
         404: (UnknownSession, "the service doesn't know the session"),
         409: (Refused, "the service refused the call")}


@dataclass(frozen=True)
class BootstrapRecord:
    """A started first enrollment. `repr` and `str` leave the code out."""

    session: str
    expires_at: int
    code: str = field(repr=False)


@dataclass(frozen=True)
class ConfirmOutcome:
    """`done` with the new registry version, or `unknown` while the audit owner hasn't answered.
    The client doesn't resend: the caller decides."""

    result: str
    registry_version: int | None = None


class BootstrapClient:
    def __init__(self, base_url: str, token_file: Path) -> None:
        self._base_url = base_url.rstrip("/")
        self._token_file = Path(token_file)

    def start(self) -> BootstrapRecord:
        status, answer = self._post("/v1/bootstrap", {})
        if (status != 200 or set(answer) != {"session", "code", "expires_at"}
                or not all(isinstance(answer[k], str) for k in ("session", "code"))
                or type(answer["expires_at"]) is not int):
            raise Unusable("the service's bootstrap answer has the wrong form")
        return BootstrapRecord(answer["session"], answer["expires_at"], answer["code"])

    def credential(self, session: str) -> dict[str, Any]:
        status, answer = self._post("/v1/bootstrap/credential", {"session": session})
        if status != 200 or set(answer) != EVIDENCE_KEYS:
            raise Unusable("the service's credential answer has the wrong form")
        return answer

    def confirm(self, session: str, fingerprint: str, registry_version: int, copy: str,
                group: str | None = None) -> ConfirmOutcome:
        body = {"session": session, "fingerprint": fingerprint,
                "registry_version": registry_version, "copy": copy}
        if group is not None:
            body["group"] = group
        status, answer = self._post("/v1/bootstrap/confirm", body)
        if status == 202 and answer == {"result": "unknown"}:
            return ConfirmOutcome("unknown")
        done = (status == 200 and set(answer) == {"result", "registry_version"}
                and answer["result"] == "done" and type(answer["registry_version"]) is int)
        if not done:
            raise Unusable("the service's confirm answer has the wrong form")
        return ConfirmOutcome("done", answer["registry_version"])

    def _post(self, route: str, body: dict) -> tuple[int, dict]:
        """Return the status and the parsed answer. A status the callers can't use raises."""
        token = self._token_file.read_text().strip()  # read on each call, so rotation just works
        request = urllib.request.Request(
            self._base_url + route, data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        failed = None
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                status, answer = response.status, json.load(response)
        except urllib.error.HTTPError as error:  # its body stays unread
            failed = error.code
        except (OSError, ValueError):
            failed = 0
        if failed is not None:
            error_type, text = FIXED.get(failed, (Unusable, "the service gave no usable answer"))
            raise error_type(text)
        if not isinstance(answer, dict):
            raise Unusable("the service's answer has the wrong form")
        return status, answer
