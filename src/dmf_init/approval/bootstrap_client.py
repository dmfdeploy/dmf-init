"""The installer's client for the service's first-enrollment routes (decision 98, G9).

It calls `/v1/capabilities`, `/v1/bootstrap`, `/v1/bootstrap/credential`, `/v1/bootstrap/confirm`
and `/v1/bootstrap/result` on the internal listener and no other route. It sends each request
through a transport and holds no token and no address. The client logs nothing, and no error
text holds a response body, the token or the one-time code.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

Transport = Callable[[str, dict], tuple[int, dict | None]]  # a status of 0: no usable answer
EVIDENCE_KEYS = {"session", "registry_version", "credential_id", "public_key", "cose_key", "pk",
                 "bind"}
FIRST_PASSKEY_VALUES = ("none", "pending", "enrolled")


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
class Capabilities:
    """The capability names and `first_passkey`: `none`, `pending` or `enrolled`."""

    names: tuple[str, ...]
    first_passkey: str


@dataclass(frozen=True)
class ConfirmOutcome:
    """`done` with the new registry version, or `unknown` while the audit owner hasn't answered.
    The client doesn't resend: the caller decides."""

    result: str
    registry_version: int | None = None


class BootstrapClient:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def capabilities(self) -> Capabilities:
        status, answer = self._post("/v1/capabilities", {})
        if (status != 200 or set(answer) != {"version", "capabilities", "first_passkey"}
                or not isinstance(answer["capabilities"], list)
                or not all(isinstance(name, str) for name in answer["capabilities"])
                or answer["first_passkey"] not in FIRST_PASSKEY_VALUES):
            raise Unusable("the service's capabilities answer has the wrong form")
        return Capabilities(tuple(answer["capabilities"]), answer["first_passkey"])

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

    def result(self, session: str) -> str:
        """Ask whether the enrollment finished: `done` or `pending`."""
        status, answer = self._post("/v1/bootstrap/result", {"session": session})
        if (status != 200 or set(answer) != {"result"}
                or answer["result"] not in ("done", "pending")):
            raise Unusable("the service's result answer has the wrong form")
        return answer["result"]

    def _post(self, route: str, body: dict) -> tuple[int, dict]:
        """Return the status and the answer. A status the callers can't use raises."""
        status, answer = self._transport(route, body)
        if status not in (200, 202):
            error_type, text = FIXED.get(status, (Unusable, "the service gave no usable answer"))
            raise error_type(text)
        if not isinstance(answer, dict):
            raise Unusable("the service's answer has the wrong form")
        return status, answer
