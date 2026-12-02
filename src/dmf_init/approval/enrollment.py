"""What an enrollment or removal session holds, and how its requests are read (D7).

The rules come from "Transaction protocol (G1)", "Copy design (G3)" and "Purpose semantics
(G11)" in the build plan. A session of kind `bootstrap` is a first enrollment (decision 98), one
of kind `enroll` is a later enrollment, and one of kind `remove` is a removal. Sessions live in
memory only, so a restart ends them.

A later enrollment's `finish` takes two requests (decision 111 and "Limits and the uniform
refusal (G4)"). The first, in stage `bound`, holds the approver's assertion and releases that
approver's own copy. The second, in stage `released`, posts the new credential's copy.

`Evidence` is what the `bind` step fixed for a pending credential: the message and the
assertion bytes. The encrypting side takes them from the service (G3), and nothing replaces
them once `bind` has passed.
"""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .approve_flow import FlowRefused, b64url, unb64url
from .webauthn_types import PendingCredential, RegistrationResponse

COPY_VERSION = 1
COPY_LENGTHS = range(50, 4097)
MAX_COPY_TEXT = 5462  # base64url characters of 4096 bytes
COSE_PREFIX = bytes.fromhex("a5010203262001215820")  # ES256, P-256, then `x`
COSE_Y_LABEL = bytes.fromhex("225820")


@dataclass(frozen=True)
class Evidence:
    message: Mapping[str, Any]
    authenticator_data: bytes
    client_data_json: bytes
    signature: bytes


@dataclass(frozen=True)
class Release:
    """What a later enrollment's first request released: whose copy, at which version, and the
    one-time secret that the second request must present.

    The copy itself is never kept. This lives in memory with the session (decision 111). The
    secret is never logged or written, and the session ends when the second request commits.
    """

    approver_id: bytes
    version: int
    secret: bytes


@dataclass
class Enrollment:
    kind: str  # bootstrap, enroll or remove
    code: str | None = None  # a bootstrap record's one-time code. Held here and nowhere else
    stage: str = "new"  # new, registered, bound, released, committing
    release: Release | None = None  # set when the approver's own copy was released
    secret: bytes | None = None  # the release's secret, kept until the session ends to compare
    fields: dict[str, Any] = field(default_factory=dict)  # the message of the step begun
    used: frozenset[str] = frozenset()  # nonces of passed steps
    pending: PendingCredential | None = None
    evidence: Evidence | None = None
    options: frozenset[bytes] = frozenset()
    removing: bytes | None = None
    listed: int | None = None  # a removal's registry version when it listed the passkeys
    transaction: Any = None  # set while an unknown outcome is open


def check_secret(held: bytes | None, sent: object) -> None:
    """Refuse a second request, or its retry, that doesn't carry the release's secret."""
    given = unb64url(sent, "secret")
    if held is None or not hmac.compare_digest(given, held):
        raise FlowRefused("secret")


def only(request: Mapping[str, Any], required: set[str], optional: set[str] = frozenset()) -> None:
    """Refuse a request that lacks a required key or holds any key not listed."""
    keys = set(request)
    if not required <= keys or not keys <= required | optional:
        raise FlowRefused("request")


LABEL_CHARACTERS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 ,'.-")


def check_label(value: object) -> str:
    """The label rule (case 54): 1 to 40 characters from a fixed set, the first a letter or digit.
    Anything else, a non-string included, is refused with the fixed word `label`."""
    if (not isinstance(value, str) or not 1 <= len(value) <= 40
            or not value[0].isalnum() or not set(value) <= LABEL_CHARACTERS):
        raise FlowRefused("label")
    return value


def label_in_use(label: str, credentials: list[dict]) -> bool:
    """Decision 147 item 1: two labels are the same when they are equal after the spaces at both
    ends go, each run of spaces becomes one, and the case of letters is ignored."""
    def same(text: str) -> str:
        return " ".join(text.lower().split())
    return any(same(c["label"]) == same(label) for c in credentials)


def parse_registration(response: object) -> RegistrationResponse:
    names = ("raw_id", "client_data_json", "attestation_object")
    if not isinstance(response, dict) or set(response) != set(names):
        raise FlowRefused("response")
    return RegistrationResponse(*(unb64url(response[name]) for name in names))


def check_copy(value: object) -> str:
    """G3's server check: base64url that re-encodes to itself, version 1, 50 to 4096 bytes."""
    if not isinstance(value, str) or len(value) > MAX_COPY_TEXT:
        raise FlowRefused("copy")
    raw = unb64url(value, "copy")
    if raw[:1] != bytes([COPY_VERSION]) or len(raw) not in COPY_LENGTHS:
        raise FlowRefused("copy")
    return value


def cose_key(point: bytes) -> bytes:
    """The canonical ES256 COSE key of an uncompressed P-256 point."""
    return COSE_PREFIX + point[1:33] + COSE_Y_LABEL + point[33:65]


def claimed_group(requested: object, credentials: list[dict]) -> dict | None:
    """The `claimed` field: no answer is unknown, `new` starts a group, else an existing one."""
    if requested is None:
        return None
    known = {c["claimed"]["group"] for c in credentials if "claimed" in c}
    if requested == "new":
        return {"group": secrets.token_hex(8)}
    if isinstance(requested, str) and requested in known:
        return {"group": requested}
    raise FlowRefused("group")


def passkey_list(credentials: list[dict]) -> list[dict]:
    """The removal's list, oldest first. Each entry is built from three named reads, so a field
    added to a stored credential never reaches it (decision 42). A credential without a label or
    date lists `null` for it."""
    return [{"id": c["id"], "label": c.get("label"), "date": c.get("date")} for c in credentials]


def evidence_of(session_id: str, pending: PendingCredential, evidence: Evidence) -> dict:
    """What the service presents for a pending credential. These values never change."""
    return {
        "session": session_id, "registry_version": pending.bind_version,
        "credential_id": b64url(pending.credential_id),
        "public_key": b64url(pending.public_key), "cose_key": b64url(cose_key(pending.public_key)),
        "pk": b64url(pending.pk or b""),
        "bind": {"message": dict(evidence.message),
                 "authenticator_data": b64url(evidence.authenticator_data),
                 "client_data_json": b64url(evidence.client_data_json),
                 "signature": b64url(evidence.signature)},
    }
