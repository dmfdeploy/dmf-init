"""D4 registration, with G6's rules: each rule has a literal, byte-level negative test."""

from __future__ import annotations

import inspect
import json
from dataclasses import replace

import pytest
from webauthn_support import (
    ABSENT,
    CRED_ID,
    POINT,
    SESSION,
    X,
    Y,
    attestation,
    cbytes,
    ceremony,
    cint,
    client_data,
    cmap,
    cose_key,
    ctext,
    registration,
    registration_data,
)

from dmf_init.approval.webauthn_cbor import Refusal
from dmf_init.approval.webauthn_types import (
    AssertionResponse,
    PendingCredential,
    RegistrationResponse,
    Registry,
    RegistryEntry,
)
from dmf_init.approval.webauthn_verify import verify_registration


def refusal_code(response, **changes) -> str:
    with pytest.raises(Refusal) as caught:
        verify_registration(ceremony("register", **changes), response)
    return caught.value.code


def _reason(response) -> str:
    with pytest.raises(Refusal) as caught:
        verify_registration(ceremony("register"), response)
    return caught.value.reason


def test_a_valid_registration_returns_a_pending_credential_and_changes_no_registry():
    ctx = ceremony("register")
    pending = verify_registration(ctx, registration())
    assert pending == PendingCredential(SESSION, CRED_ID, POINT, 0, 0)
    assert dict(ctx.registry.entries) == {}


@pytest.mark.parametrize("flags", [0x45, 0x4D, 0x5D])
def test_registration_accepts_the_allowed_backup_flag_pairs(flags):
    assert verify_registration(ceremony("register"), registration(flags=flags))


def test_registration_refuses_backup_state_without_eligibility():
    assert refusal_code(registration(flags=0x55)) == "flags"


@pytest.mark.parametrize("flags, code", [
    (0x41, "user-verified"), (0x44, "user-present"), (0x05, "flags"), (0x47, "flags"),
])
def test_registration_refuses_a_missing_or_reserved_flag(flags, code):
    assert refusal_code(registration(flags=flags)) == code


@pytest.mark.parametrize("changes, code", [
    ({"type": "webauthn.get"}, "type"),
    ({"challenge": "AAAA"}, "challenge"),
    ({"challenge": ABSENT}, "challenge"),
    ({"origin": "https://other.example"}, "origin"),
    ({"origin": "https://approve.dmf.example.com:8443"}, "origin"),
])
def test_registration_refuses_wrong_client_data(changes, code):
    kind = changes.get("type", "webauthn.create")
    data = client_data(kind, "register", **{k: v for k, v in changes.items() if k != "type"})
    assert refusal_code(registration(client_json=data)) == code


def test_registration_refuses_a_wrong_challenge_for_another_purpose():
    other = client_data("webauthn.create", "bind")
    assert refusal_code(registration(client_json=other)) == "challenge"


def test_registration_refuses_a_wrong_rp_id_hash():
    assert refusal_code(registration(rp_id="other.example")) == "rp-id-hash"


@pytest.mark.parametrize("value", ['"https://sandbox.example"', '""', "null"])
def test_registration_refuses_any_top_origin(value):
    raw = client_data("webauthn.create", "register").replace(
        b'"crossOrigin"', b'"topOrigin": ' + value.encode() + b', "crossOrigin"')
    assert refusal_code(registration(client_json=raw)) == "top-origin"


@pytest.mark.parametrize("value", [True, "false", 0, None])
def test_registration_refuses_a_cross_origin_that_is_not_false(value):
    data = client_data("webauthn.create", "register")
    data = data.replace(b'"crossOrigin": false', b'"crossOrigin": ' + json.dumps(value).encode())
    assert refusal_code(registration(client_json=data)) == "cross-origin"


def test_registration_accepts_an_absent_cross_origin():
    data = client_data("webauthn.create", "register", crossOrigin=ABSENT)
    assert verify_registration(ceremony("register"), registration(client_json=data))


def test_registration_refuses_a_duplicate_client_data_key():
    data = client_data("webauthn.create", "register").replace(
        b'"crossOrigin": false', b'"origin": "https://approve.dmf.example.com"')
    assert refusal_code(registration(client_json=data)) == "client-data"


@pytest.mark.parametrize("key, code", ids=[
    "alg-257", "curve-2", "key-type-3", "x-31-bytes", "off-curve", "repeated-label", "extra-label",
], argvalues=[
    (cose_key(alg=-257), "algorithm"), (cose_key(crv=2), "cose-key"),
    (cose_key(kty=3), "cose-key"), (cose_key(x=X[:31]), "cose-key"),
    (cose_key(y=Y[:-1] + bytes([Y[-1] ^ 1])), "cose-key"),
    (cose_key(extra=[(cint(-3), cbytes(Y))]), "cose-key"),  # a repeated label, same value
    (cose_key(extra=[(cint(-4), cint(1))]), "cose-key"),
])
def test_registration_refuses_a_key_the_verifier_cannot_use(key, code):
    assert refusal_code(registration(key=key)) == code


def test_the_algorithm_refusal_tells_an_administrator_what_to_do():
    with pytest.raises(Refusal) as caught:
        verify_registration(ceremony("register"),
                            registration(key=cose_key(alg=-257)))
    assert "-257" in caught.value.reason and "ES256" in caught.value.reason


def test_registration_refuses_an_attestation_format_other_than_none():
    response = RegistrationResponse(CRED_ID, client_data("webauthn.create", "register"),
                                    attestation(registration_data(), fmt="packed"))
    assert refusal_code(response) == "attestation"


@pytest.mark.parametrize("cred_id", [b"\x01" * 15, b"\x01" * 1024])
def test_registration_refuses_a_credential_id_outside_16_to_1023_bytes(cred_id):
    response = replace(registration(cred_id=cred_id), raw_id=cred_id)
    assert refusal_code(response) == "credential-id"
    assert "16 to 1023" in _reason(response)


def test_registration_accepts_the_credential_id_bounds():
    for size in (16, 1023):
        raw = b"\x07" * size
        response = RegistrationResponse(raw, client_data("webauthn.create", "register"),
                                        registration(cred_id=raw).attestation_object)
        assert verify_registration(ceremony("register"), response).credential_id == raw


def test_registration_refuses_a_credential_id_that_differs_from_the_raw_id():
    response = registration()
    other = RegistrationResponse(b"\x09" * 16, response.client_data_json,
                                 response.attestation_object)
    assert refusal_code(other) == "credential-id"


def test_registration_refuses_a_known_credential_id():
    known = Registry(0, {CRED_ID: RegistryEntry(CRED_ID, POINT, 0)})
    assert refusal_code(registration(), registry=known) == "credential-id"


def test_registration_refuses_bytes_after_the_parsed_structures():
    assert refusal_code(registration(extension=b"\x00")) == "trailing-bytes"


EXTENSION = cmap((ctext("hmac-secret"), b"\xf5"))


@pytest.mark.parametrize("extension", [EXTENSION, cmap((ctext("unknown-key"), cint(7)))])
def test_registration_accepts_an_extension_map_and_stores_nothing_from_it(extension):
    plain = verify_registration(ceremony("register"), registration())
    with_map = verify_registration(
        ceremony("register"), registration(flags=0xC5, extension=extension))
    assert with_map == plain


@pytest.mark.parametrize("extension", ids=["array", "empty-array", "cut-short", "byte-after",
                                           "no-bytes"], argvalues=[
    b"\x81\x01", b"\x80", EXTENSION[:-1], EXTENSION + b"\x00", b"",
])
def test_registration_refuses_a_bad_extension_block(extension):
    assert refusal_code(registration(flags=0xC5, extension=extension))


def test_registration_refuses_extension_bytes_without_the_flag():
    assert refusal_code(registration(extension=EXTENSION)) == "trailing-bytes"


def test_the_verifier_takes_no_client_extension_results():
    names = {f for cls in (RegistrationResponse, AssertionResponse)
             for f in inspect.signature(cls).parameters}
    assert names == {"raw_id", "client_data_json", "attestation_object", "authenticator_data",
                     "signature"}


@pytest.mark.parametrize("changes, code", [
    ({"state": "pending"}, "state"),
    ({"now": 1790000000}, "expired"),
    ({"epoch": "AAAAAAAAAAAAAAAAAAAAAA"}, "epoch"),
    ({"used_nonces": frozenset({"QEFCQ0RFRkdISUpLTE1OTw"})}, "nonce"),
    ({"rp_id": "other.example"}, "rp-id"),
])
def test_registration_refuses_a_session_that_isnt_live(changes, code):
    assert refusal_code(registration(), **changes) == code


def test_registration_refuses_a_challenge_with_a_lone_surrogate_escape():
    raw = client_data("webauthn.create", "register").replace(
        b'"challenge": "', b'"challenge": "\\ud800')
    assert b"\\ud800" in raw
    assert refusal_code(registration(client_json=raw)) == "challenge"
