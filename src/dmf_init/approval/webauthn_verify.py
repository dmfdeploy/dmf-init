"""The WebAuthn verifier: registration, `bind` and assertion, from the build plan's D4.

Each public function takes a `Ceremony` (what the service knows) and the client's response, and
returns a result or raises `Refusal`. It writes no state and starts nothing. A refusal leaves
the session as it was, so the caller keeps it `pending`.

Where the rules come from, in the build plan:
- "Verifier checks (D4)": the checks and their order.
- "Registration and PRF evidence (G6)": which bytes to trust. The verifier reads the flags,
  the attested data and the signature. It reads nothing about the PRF output or the client's
  extension results, and it accepts ES256 only (decision 106).
- "Purpose semantics (G11)": the values each purpose allows (`webauthn_purpose`).
- "Session message (D1)": the message and challenge are recomputed with D1's encoder.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from base64 import urlsafe_b64encode
from dataclasses import replace
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from . import session_message
from .webauthn_cbor import Refusal, parse_attestation_object
from .webauthn_data import (
    UP,
    UV,
    AuthData,
    parse_assertion_data,
    parse_registration_data,
    public_key_point,
)
from .webauthn_purpose import check_purpose
from .webauthn_types import (
    AssertionResponse,
    Ceremony,
    PendingCredential,
    RegistrationResponse,
    Verified,
)

ASSERTION_PURPOSES = frozenset({"approve", "enroll-approve", "remove-approve"})
ENROLLMENT_STATES = frozenset({"open"})
ASSERTION_STATES = frozenset({"pending"})


def _challenge(ctx: Ceremony, purposes: frozenset[str], states: frozenset[str]) -> bytes:
    """Check the session, then return the challenge of the message recomputed from its fields."""
    try:
        message = session_message.encode(ctx.fields)
    except session_message.SessionMessageRefused as error:
        raise Refusal("message", f"the session message is invalid: {error}") from None
    fields = ctx.fields
    checks = (
        (fields["purpose"] in purposes, "purpose", "the session has another purpose"),
        (ctx.state in states, "state", "the session isn't in the state this step needs"),
        (ctx.now < fields["expires_at"], "expired", "the session has expired"),
        (fields["epoch"] == ctx.epoch, "epoch", "the session is from an earlier start"),
        (fields["nonce"] not in ctx.used_nonces, "nonce", "the nonce was used before"),
        (fields["rp_id"] == ctx.rp_id, "rp-id", "the message names another RP ID"),
    )
    for passed, code, reason in checks:
        if not passed:
            raise Refusal(code, reason)
    check_purpose(ctx)
    return hashlib.sha256(message).digest()


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len({name for name, _ in pairs}) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def _no_constant(name: str) -> None:
    raise ValueError(name)


def _check_client_data(ctx: Ceremony, raw: bytes, kind: str, challenge: bytes) -> None:
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                          parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise Refusal("client-data", "clientDataJSON isn't one valid JSON object") from None
    if type(data) is not dict:
        raise Refusal("client-data", "clientDataJSON isn't one valid JSON object")
    expected = urlsafe_b64encode(challenge).rstrip(b"=")
    got = data.get("challenge")
    checks = (
        (data.get("type") == kind, "type", f"the ceremony type isn't {kind}"),
        (type(got) is str and got.isascii() and hmac.compare_digest(got.encode("ascii"), expected),
         "challenge",
         "the challenge isn't the one for this session"),
        (data.get("origin") == ctx.origin, "origin", "the origin isn't the approval page's"),
        (data.get("crossOrigin", False) is False, "cross-origin", "crossOrigin isn't false"),
        ("topOrigin" not in data, "top-origin", "the ceremony ran in a frame of another site"),
    )
    for passed, code, reason in checks:
        if not passed:
            raise Refusal(code, reason)


def _check_rp_hash(ctx: Ceremony, auth: AuthData) -> None:
    if not hmac.compare_digest(auth.rp_id_hash, hashlib.sha256(ctx.rp_id.encode()).digest()):
        raise Refusal("rp-id-hash", "the RP ID hash isn't the approval page's")


def _check_user_flags(auth: AuthData) -> None:
    """User present and user verified, each tested alone. The signature isn't read yet."""
    if not auth.flags & UP:
        raise Refusal("user-present", "the authenticator didn't report user presence")
    if not auth.flags & UV:
        raise Refusal("user-verified", "the authenticator didn't verify the user")


def _check_signature(public_key: bytes, response: AssertionResponse) -> None:
    signed = response.authenticator_data + hashlib.sha256(response.client_data_json).digest()
    try:
        key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public_key)
        key.verify(response.signature, signed, ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError):
        raise Refusal("signature", "the signature doesn't verify") from None


def _check_counter(stored: int, reported: int) -> None:
    """A stored zero is skipped. Otherwise the counter must rise (decision 103)."""
    if stored != 0 and reported <= stored:
        raise Refusal("counter", "the signature counter didn't rise, and the key may be cloned")


def _assert(ctx: Ceremony, response: AssertionResponse, challenge: bytes, key: tuple) -> int:
    """Run the assertion checks for a credential's key and stored counter; return the counter."""
    public_key, stored_counter = key
    _check_client_data(ctx, response.client_data_json, "webauthn.get", challenge)
    auth = parse_assertion_data(response.authenticator_data)
    _check_rp_hash(ctx, auth)
    _check_user_flags(auth)
    _check_signature(public_key, response)
    _check_counter(stored_counter, auth.counter)
    return auth.counter


def verify_registration(ctx: Ceremony, response: RegistrationResponse) -> PendingCredential:
    """Check a registration and return its pending credential. The registry doesn't change."""
    challenge = _challenge(ctx, frozenset({"register"}), ENROLLMENT_STATES)
    _check_client_data(ctx, response.client_data_json, "webauthn.create", challenge)
    auth = parse_registration_data(parse_attestation_object(response.attestation_object))
    _check_rp_hash(ctx, auth)
    _check_user_flags(auth)
    if auth.credential_id != response.raw_id:
        raise Refusal("credential-id", "the credential ID isn't the raw ID")
    if auth.credential_id in ctx.registry.entries:
        raise Refusal("credential-id", "the credential is already registered")
    return PendingCredential(
        session=ctx.fields["session"],
        credential_id=auth.credential_id,
        public_key=public_key_point(auth.key_x, auth.key_y),
        counter=auth.counter,
        registry_version=ctx.fields["registry_version"],
    )


def verify_bind(ctx: Ceremony, response: AssertionResponse) -> PendingCredential:
    """Check the pending credential's `bind` assertion. Return it, marked as bound."""
    challenge = _challenge(ctx, frozenset({"bind"}), ENROLLMENT_STATES)
    pending = ctx.pending
    if pending is None or pending.session != ctx.fields["session"]:
        raise Refusal("credential", "the pending credential belongs to another session")
    if response.raw_id != pending.credential_id:
        raise Refusal("credential", "the assertion isn't from the pending credential")
    counter = _assert(ctx, response, challenge, (pending.public_key, pending.counter))
    return replace(pending, counter=counter, bind_recipient=ctx.fields["recipient"],
                   bind_version=ctx.fields["registry_version"])


def verify_assertion(ctx: Ceremony, response: AssertionResponse) -> Verified:
    """Check an `approve`, `enroll-approve` or `remove-approve` assertion by a registered key."""
    challenge = _challenge(ctx, ASSERTION_PURPOSES, ASSERTION_STATES)
    entry = ctx.registry.entries.get(response.raw_id)
    if entry is None or response.raw_id not in ctx.options:
        raise Refusal("credential", "the credential isn't registered or wasn't offered")
    counter = _assert(ctx, response, challenge, (entry.public_key, entry.counter))
    return Verified(entry.credential_id, counter)
