"""The values each purpose accepts.

The service builds every message field from its own state when it handles `begin`, and the
verifier recomputes the message at `finish`. These rules refuse a message whose fields don't
fit its purpose, so an assertion for one thing can't stand for another. For `approve`, the
entry, policy and request digest come from the catalogue, which this module
doesn't read. The key digest of `bind` is the SHA-256 of the 32
bytes `pk`, in base64url without padding.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Callable
from typing import Any

from .session_message import request_digest
from .webauthn_cbor import Refusal
from .webauthn_types import Ceremony, PendingCredential

ZERO_POLICY = "0" * 64
PK_BYTES = 32


def key_digest(pk: bytes) -> str:
    """The `recipient` that binds `pk`: 43 characters of base64url."""
    if len(pk) != PK_BYTES:
        raise Refusal("key", f"the bound key is {len(pk)} bytes, and it must be {PK_BYTES}")
    return base64.urlsafe_b64encode(hashlib.sha256(pk).digest()).rstrip(b"=").decode("ascii")


def credential_digest(entry: str, credential_id: bytes) -> str:
    digest = hashlib.sha256(credential_id).hexdigest()
    return request_digest(entry, {"credential_sha256": digest})


def _require(ctx: Ceremony, **expected: Any) -> None:
    for name, value in expected.items():
        if ctx.fields[name] != value:
            raise Refusal("purpose", f"the {name} doesn't fit the purpose {ctx.fields['purpose']}")


def _fixed(ctx: Ceremony, digest: str, version: int, recipient: str) -> None:
    purpose = ctx.fields["purpose"]
    _require(ctx, entry=purpose, policy_sha256=ZERO_POLICY, request_digest=digest,
             registry_version=version, recipient=recipient)


def _pending(ctx: Ceremony) -> PendingCredential:
    if ctx.pending is None:
        raise Refusal("purpose", "the session has no pending credential")
    return ctx.pending


def _approve(ctx: Ceremony) -> None:
    if ctx.fields["recipient"] == "":
        raise Refusal("purpose", "an approval needs the executor's key digest as its recipient")
    _require(ctx, registry_version=ctx.registry.version)


def _unseal(ctx: Ceremony) -> None:
    if ctx.fields["recipient"] == "":
        raise Refusal("purpose", "an unseal needs the service's key digest as its recipient")
    digest = request_digest("unseal", {})
    _require(ctx, entry="unseal", policy_sha256=ZERO_POLICY, request_digest=digest,
             registry_version=ctx.registry.version)


def _register(ctx: Ceremony) -> None:
    _fixed(ctx, request_digest("register", {}), ctx.registry.version, "")


def _bind(ctx: Ceremony) -> None:
    pending = _pending(ctx)
    if pending.pk is None:
        raise Refusal("purpose", "the pending credential has no key to bind")
    digest = credential_digest("bind", pending.credential_id)
    _fixed(ctx, digest, pending.registry_version, key_digest(pending.pk))


def _enroll_approve(ctx: Ceremony) -> None:
    pending = _pending(ctx)
    if pending.bind_recipient is None or pending.bind_version is None:
        raise Refusal("purpose", "the pending credential never passed bind")
    if ctx.registry.version != pending.bind_version:
        raise Refusal("purpose", "the registry changed after the credential's bind")
    digest = credential_digest("enroll-approve", pending.credential_id)
    _fixed(ctx, digest, ctx.registry.version, pending.bind_recipient)


def _remove_approve(ctx: Ceremony) -> None:
    if ctx.removing is None or ctx.removing not in ctx.registry.entries:
        raise Refusal("purpose", "the credential to remove isn't registered")
    digest = credential_digest("remove-approve", ctx.removing)
    _fixed(ctx, digest, ctx.registry.version, "")


_RULES: dict[str, Callable[[Ceremony], None]] = {
    "approve": _approve,
    "register": _register,
    "bind": _bind,
    "enroll-approve": _enroll_approve,
    "remove-approve": _remove_approve,
    "unseal": _unseal,
}


def check_purpose(ctx: Ceremony) -> None:
    """Refuse a message whose fields don't fit its purpose."""
    _RULES[ctx.fields["purpose"]](ctx)
