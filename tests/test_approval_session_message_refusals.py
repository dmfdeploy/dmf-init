"""D1: one refused vector for each class the build plan names, plus a few more.

The vectors for the plan's classes start from the plan's worked example and change one
thing, so each fails for the change it names and for nothing else. A few further
vectors (a non-object top level, non-UTF-8 input) are short inputs of their own.
"""

from __future__ import annotations

import json
import re

import pytest
from test_approval_session_message import PLAN_FIELDS, PLAN_MESSAGE, RECIPIENT, SESSION, build

from dmf_init.approval import session_message as sm


def change(old: bytes, new: bytes) -> bytes:
    assert PLAN_MESSAGE.count(old) == 1, old
    return PLAN_MESSAGE.replace(old, new)


def with_value(name: str, raw: bytes) -> bytes:
    """Replace one field's value with raw bytes."""
    pattern = rb'("%s":)("[^"]*"|\d+)' % name.encode()
    assert re.search(pattern, PLAN_MESSAGE)
    return re.sub(pattern, lambda m: m.group(1) + raw, PLAN_MESSAGE)


STRUCTURE = {
    "unsorted key": change(
        b'"entry":"ops-admin-password-rotation","epoch":"EBESExQVFhcYGRobHB0eHw",',
        b'"epoch":"EBESExQVFhcYGRobHB0eHw","entry":"ops-admin-password-rotation",'),
    "duplicate key": change(b'"v":1}', b'"v":1,"v":1}'),
    "escape": change(b'"purpose":"approve"', b'"purpose":"\\u0061pprove"'),
    "whitespace after colon": change(b'"v":1}', b'"v": 1}'),
    "whitespace after comma": change(b'"purpose":"approve","recipient"',
                                     b'"purpose":"approve", "recipient"'),
    "trailing newline": PLAN_MESSAGE + b"\n",
    "missing field": change(b',"v":1}', b"}"),
    "unknown field": change(b'"v":1}', b'"v":1,"x":1}'),
    "over 1,024 bytes": PLAN_MESSAGE + b" " * (1025 - len(PLAN_MESSAGE)),
}

SIGN = with_value("registry_version", b"-0")
VALUES = {
    "null": with_value("recipient", b"null"),
    "null integer": with_value("expires_at", b"null"),
    "boolean": with_value("registry_version", b"true"),
    "boolean for v": change(b'"v":1}', b'"v":true}'),
    "float": with_value("registry_version", b"3.0"),
    "sign": SIGN,
    "plus sign": with_value("registry_version", b"+3"),
    "leading zero": with_value("registry_version", b"03"),
    "exponent": with_value("registry_version", b"3e0"),
    "uppercase hex": change(b"2e08fe196b56", b"2E08FE196B56"),
    "uppercase request digest": change(b"0c7646cd3862", b"0C7646CD3862"),
    "padding": with_value("session", b'"AAECAwQFBgcICQoLDA0O=="'),
    "padding added": with_value("session", b'"AAECAwQFBgcICQoLDA0ODw=="'),
    "trailing bit, 22 characters": with_value("session", b'"AAECAwQFBgcICQoLDA0ODx"'),
    "trailing bit, 43 characters": with_value("recipient", b'"' + RECIPIENT[:-1] + b'9"'),
    "wrong v": change(b'"v":1}', b'"v":2}'),
    "v zero": change(b'"v":1}', b'"v":0}'),
    "unknown purpose": change(b'"purpose":"approve"', b'"purpose":"other"'),
    "uppercase purpose": change(b'"purpose":"approve"', b'"purpose":"Approve"'),
    "negative integer": with_value("expires_at", b"-1"),
    "integer string": with_value("expires_at", b'"1790000000"'),
    "uppercase entry": with_value("entry", b'"Ops"'),
    "uppercase rp_id": with_value("rp_id", b'"Approve.example.com"'),
    "plus in base64url": with_value("nonce", b'"QEFCQ0RFRkdISUpLTE1OT+"'),
}


@pytest.mark.parametrize("name", STRUCTURE)
def test_structure_class_is_refused(name: str) -> None:
    with pytest.raises(sm.SessionMessageRefused):
        sm.decode(STRUCTURE[name])


@pytest.mark.parametrize("name", VALUES)
def test_value_class_is_refused(name: str) -> None:
    with pytest.raises(sm.SessionMessageRefused):
        sm.decode(VALUES[name])


@pytest.mark.parametrize(
    "name",
    ["purpose", "session", "epoch", "entry", "policy_sha256", "request_digest", "rp_id", "nonce"],
)
def test_empty_string_is_refused_outside_recipient(name: str) -> None:
    with pytest.raises(sm.SessionMessageRefused):
        sm.decode(with_value(name, b'""'))


def test_empty_recipient_is_the_one_empty_string_allowed() -> None:
    assert sm.decode(with_value("recipient", b'""'))["recipient"] == ""


TOO_LONG = {
    "session": SESSION + b"A",
    "epoch": b"EBESExQVFhcYGRobHB0eHwA",
    "nonce": b"QEFCQ0RFRkdISUpLTE1OTwA",
    "recipient": RECIPIENT + b"A",
    "entry": b"e" * 65,
    "policy_sha256": b"2e08fe196b5610e6cc585c171e375395478243551b2be2bdf393d92a86b0a5d70",
    "request_digest": b"0c7646cd3862b7a8707a759db02dc3d5e003b5579de0ecaa092f8818197f7d3e0",
}


@pytest.mark.parametrize("name", TOO_LONG)
def test_a_value_too_long_for_its_field_is_refused(name: str) -> None:
    with pytest.raises(sm.SessionMessageRefused):
        sm.decode(with_value(name, b'"' + TOO_LONG[name] + b'"'))


@pytest.mark.parametrize("raw", [b"NaN", b"Infinity", b"-Infinity"])
def test_non_finite_numbers_are_refused(raw: bytes) -> None:
    with pytest.raises(sm.SessionMessageRefused):
        sm.decode(with_value("registry_version", raw))


@pytest.mark.parametrize(
    "data", [b"[]", b'"x"', b"1", b"null", b"true", b"[" + PLAN_MESSAGE + b"]", b"", b"{",
             PLAN_MESSAGE[:-1], b"[" * 1000],
)
def test_input_that_is_not_one_object_is_refused(data: bytes) -> None:
    with pytest.raises(sm.SessionMessageRefused):
        sm.decode(data)


NON_ASCII = [
    change(b"example", "exämple".encode()),
    change(b"example", b"ex\xe4mple"),
    b"\xef\xbb\xbf" + PLAN_MESSAGE,
    b"\xff\xfe",
]


@pytest.mark.parametrize("data", NON_ASCII)
def test_non_ascii_and_non_utf8_input_is_refused(data: bytes) -> None:
    with pytest.raises(sm.SessionMessageRefused):
        sm.decode(data)


def _parser_must_not_run(*_args: object, **_kwargs: object) -> None:
    raise AssertionError("the parser ran before the input was refused")


def test_the_size_limit_is_checked_before_any_parse(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(json, "loads", _parser_must_not_run)
    with pytest.raises(sm.SessionMessageRefused):
        sm.decode(STRUCTURE["over 1,024 bytes"])


@pytest.mark.parametrize("data", NON_ASCII)
def test_non_ascii_is_refused_before_any_parse(
    data: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(json, "loads", _parser_must_not_run)
    with pytest.raises(sm.SessionMessageRefused):
        sm.decode(data)


def test_decode_refuses_text_instead_of_bytes() -> None:
    with pytest.raises(sm.SessionMessageRefused):
        sm.decode(PLAN_MESSAGE.decode())  # type: ignore[arg-type]


# The encoder refuses a value outside the table, too.
def with_field(**changes: object) -> dict[str, object]:
    return {**PLAN_FIELDS, **changes}


@pytest.mark.parametrize(
    "fields",
    [
        with_field(registry_version=True),
        with_field(v=True),
        with_field(expires_at=False),
        with_field(registry_version=3.0),
        with_field(registry_version=None),
        with_field(registry_version=2**53),
        with_field(registry_version=-1),
        with_field(v=2),
        with_field(purpose="other"),
        with_field(purpose=["approve"]),
        with_field(entry=""),
        with_field(entry="Ops"),
        with_field(session="AAECAwQFBgcICQoLDA0ODx"),
        with_field(recipient=None),
        with_field(rp_id="a" * 64),
        with_field(rp_id="é.example.com"),
        {k: v for k, v in PLAN_FIELDS.items() if k != "v"},
        {**PLAN_FIELDS, "extra": 1},
        {**PLAN_FIELDS, 1: 1},
        [],
        None,
    ],
)
def test_encode_refuses_a_value_outside_the_table(fields: object) -> None:
    with pytest.raises(sm.SessionMessageRefused):
        sm.encode(fields)  # type: ignore[arg-type]


def test_the_session_constant_is_the_one_in_the_plan_vector() -> None:
    assert SESSION in PLAN_MESSAGE and build() == PLAN_MESSAGE
