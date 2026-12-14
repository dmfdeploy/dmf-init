"""The encrypting side's four checks of a pending first credential.

The installer calls `check_first_credential` with the answer of `/v1/bootstrap/credential`
before it makes the first copy. It reuses the service's own pieces: the message decoder, the
digests of `webauthn_purpose` and the signature check. The checks need none of the service's
state, only the evidence.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from .approve_flow import FlowRefused, unb64url
from .enrollment import COSE_PREFIX, COSE_Y_LABEL
from .session_message import SessionMessageRefused, encode
from .webauthn_cbor import Refusal
from .webauthn_data import UV, parse_assertion_data
from .webauthn_purpose import PK_BYTES, ZERO_POLICY, credential_digest, key_digest
from .webauthn_types import AssertionResponse
from .webauthn_verify import _check_signature

COSE_BYTES = len(COSE_PREFIX) + 32 + len(COSE_Y_LABEL) + 32


class CopyCheckRefused(ValueError):
    """A check failed. The text is fixed and holds no value from the evidence."""


UNREADABLE = "the first credential's evidence can't be read"


def _unb64url(text: str) -> bytes:
    try:
        return unb64url(text)
    except FlowRefused:
        raise ValueError from None


def _refuse(number: int, what: str) -> None:
    raise CopyCheckRefused(f"check {number} of the first credential failed: {what}")


def _message_bytes(message: dict, credential_id: bytes, pk: bytes) -> bytes:
    """Check 1 and 2: `pk` and the credential ID are the ones the `bind` message names."""
    if len(pk) != PK_BYTES or key_digest(pk) != message.get("recipient"):
        _refuse(1, "the key doesn't match the message's recipient")
    try:
        data = encode(message)
    except SessionMessageRefused:
        _refuse(2, "the message isn't a valid session message")
    expected = {"purpose": "bind", "entry": "bind", "policy_sha256": ZERO_POLICY,
                "request_digest": credential_digest("bind", credential_id)}
    if any(message[name] != value for name, value in expected.items()):
        _refuse(2, "the message doesn't fit the purpose bind")
    return data


def _check_assertion(response: AssertionResponse, data: bytes, cose_key: bytes,
                     public_key: bytes) -> None:
    """Check 3: the challenge, the user-verified flag, the COSE key and the signature."""
    authenticator_data, client_data = response.authenticator_data, response.client_data_json
    challenge = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    try:
        sent = json.loads(client_data).get("challenge")
        flags = parse_assertion_data(authenticator_data).flags
    except (ValueError, AttributeError, Refusal):
        _refuse(3, "the assertion can't be read")
    if sent != challenge or not flags & UV:
        _refuse(3, "the challenge or the user-verified flag is wrong")
    if len(cose_key) != COSE_BYTES or not cose_key.startswith(COSE_PREFIX):
        _refuse(3, "the key isn't an ES256 COSE key")
    point = b"\x04" + cose_key[len(COSE_PREFIX):][:32] + cose_key[-32:]
    if point != public_key:
        _refuse(3, "the COSE key isn't the public key")
    try:
        _check_signature(point, response)
    except Refusal:
        _refuse(3, "the signature doesn't verify")


def check_first_credential(evidence: dict[str, Any], registry_version: int) -> tuple[bytes, bytes]:
    """Return `pk` and the credential ID, or raise `CopyCheckRefused` unless all four checks hold.

    The fourth check is the current registry version. The client calls no route to fetch it.
    It compares the evidence's `registry_version` with the value it will send in `confirm`,
    and the service checks that version again under its lock.
    """
    try:
        bind = evidence["bind"]
        message = bind["message"]
        pk, credential_id = _unb64url(evidence["pk"]), _unb64url(evidence["credential_id"])
        cose_key, public_key = _unb64url(evidence["cose_key"]), _unb64url(evidence["public_key"])
        response = AssertionResponse(b"", _unb64url(bind["client_data_json"]),
                                     _unb64url(bind["authenticator_data"]),
                                     _unb64url(bind["signature"]))
        message_version = message["registry_version"]
        evidence_version = evidence["registry_version"]
    except (KeyError, TypeError, ValueError):
        raise CopyCheckRefused(UNREADABLE) from None
    data = _message_bytes(message, credential_id, pk)
    _check_assertion(response, data, cose_key, public_key)
    if message_version != registry_version or evidence_version != registry_version:
        _refuse(4, "the registry version isn't the one that confirm will send")
    return pk, credential_id
