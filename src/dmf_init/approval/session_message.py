"""The session message: canonical encoder, strict decoder, request digest, challenge.

The service and the approval page both compute these bytes, and the challenge is their
SHA-256. Every byte is ASCII. The decoder accepts input only when the canonical encoder
reproduces it exactly, so no second parser has to agree with the first.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Callable, Mapping
from typing import Any

MAX_MESSAGE_BYTES = 1024
MAX_INTEGER = 2**53 - 1
MAX_PARAMS = 32
MAX_RP_ID_CHARS = 253

PURPOSES = frozenset(
    {"approve", "register", "bind", "enroll-approve", "remove-approve", "unseal"})

_ENTRY = r"[a-z0-9-]{1,64}"
_HEX64 = r"[0-9a-f]{64}"
_BASE64URL_16 = r"[A-Za-z0-9_-]{22}"
_BASE64URL_32 = r"[A-Za-z0-9_-]{43}"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_PARAM_NAME = r"[a-z0-9_]{1,64}"
_PARAM_TEXT = r"[A-Za-z0-9._-]{1,256}"


class SessionMessageRefused(ValueError):
    """The input or value is outside what the session message allows."""


def _refuse(reason: str) -> None:
    raise SessionMessageRefused(reason)


def _text(shape: str) -> Callable[[Any], None]:
    compiled = re.compile(shape)

    def rule(value: Any) -> None:
        if type(value) is not str or compiled.fullmatch(value) is None:
            _refuse(f"value does not match {shape}")

    return rule


def _integer(low: int, high: int) -> Callable[[Any], None]:
    def rule(value: Any) -> None:
        if type(value) is not int or not low <= value <= high:
            _refuse(f"value is not an integer from {low} to {high}")

    return rule


def _round_trips(value: str) -> None:
    """Refuse base64url text that doesn't decode and re-encode to itself."""
    raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != value:
        _refuse("base64url value is not canonical")


def _base64url(shape: str) -> Callable[[Any], None]:
    shaped = _text(shape)

    def rule(value: Any) -> None:
        shaped(value)
        _round_trips(value)

    return rule


_recipient_bytes = _base64url(_BASE64URL_32)
_label = _text(_LABEL)


def _recipient(value: Any) -> None:
    if value != "":
        _recipient_bytes(value)


def _purpose(value: Any) -> None:
    if type(value) is not str or value not in PURPOSES:
        _refuse("purpose is not one of the six allowed")


def _rp_id(value: Any) -> None:
    if type(value) is not str or len(value) > MAX_RP_ID_CHARS:
        _refuse("rp_id is not a string of at most 253 characters")
    for label in value.split("."):
        _label(label)


_entry = _text(_ENTRY)
_RULES: dict[str, Callable[[Any], None]] = {
    "v": _integer(1, 1),
    "purpose": _purpose,
    "session": _base64url(_BASE64URL_16),
    "epoch": _base64url(_BASE64URL_16),
    "entry": _entry,
    "policy_sha256": _text(_HEX64),
    "request_digest": _text(_HEX64),
    "rp_id": _rp_id,
    "registry_version": _integer(0, MAX_INTEGER),
    "recipient": _recipient,
    "nonce": _base64url(_BASE64URL_16),
    "expires_at": _integer(0, MAX_INTEGER),
}


def _canonical(value: Any) -> bytes:
    """Sorted keys, no whitespace, ASCII. Callers validate the value first."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False)
    return text.encode("ascii")


def encode(fields: Mapping[str, Any]) -> bytes:
    """Return the canonical bytes, or refuse a value outside the field table."""
    if not isinstance(fields, Mapping):
        _refuse("the message is not a mapping")
    if set(fields) != set(_RULES):
        _refuse("the message must hold exactly the twelve fields")
    for name, rule in _RULES.items():
        rule(fields[name])
    return _canonical(dict(fields))


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len({key for key, _ in pairs}) != len(pairs):
        _refuse("duplicate key")
    return dict(pairs)


def _no_constant(name: str) -> None:
    _refuse(f"{name} is not allowed")


def decode(data: bytes) -> dict[str, Any]:
    """Return the fields of canonical message bytes, or refuse anything else."""
    if not isinstance(data, bytes):
        _refuse("the input is not bytes")
    if len(data) > MAX_MESSAGE_BYTES:
        _refuse("the input is over 1,024 bytes")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        _refuse("the input is not ASCII")
    try:
        parsed = json.loads(text, object_pairs_hook=_no_duplicate_keys,
                            parse_constant=_no_constant)
    except (ValueError, RecursionError):
        _refuse("the input is not one JSON value")
    if type(parsed) is not dict:
        _refuse("the top level is not an object")
    if encode(parsed) != data:
        _refuse("the input is not the canonical encoding of its fields")
    return parsed


_param_name = _text(_PARAM_NAME)
_param_text = _text(_PARAM_TEXT)
_param_integer = _integer(0, MAX_INTEGER)


def request_digest(entry: str, params: Mapping[str, int | str]) -> str:
    """Return the lowercase hex SHA-256 of the canonical request."""
    _entry(entry)
    if not isinstance(params, Mapping) or len(params) > MAX_PARAMS:
        _refuse("params is not a mapping of at most 32 names")
    for name, value in params.items():
        _param_name(name)
        (_param_integer if type(value) is int else _param_text)(value)
    return hashlib.sha256(_canonical({"entry": entry, "params": dict(params)})).hexdigest()


def challenge(message: bytes) -> bytes:
    """Return the 32-byte WebAuthn challenge for canonical message bytes."""
    decode(message)
    return hashlib.sha256(message).digest()


def challenge_base64url(message: bytes) -> str:
    """Return the challenge as base64url without padding."""
    return base64.urlsafe_b64encode(challenge(message)).rstrip(b"=").decode("ascii")
