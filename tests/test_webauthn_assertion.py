"""D4 assertion and `bind`, with G6's rules and the case-table rows 5, 8 to 11, 26 and 27."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from webauthn_support import (
    ABSENT,
    APPROVER_ID,
    BIND_RECIPIENT,
    CRED_ID,
    NONCE,
    SESSION,
    assertion,
    b64url,
    ceremony,
    cint,
    client_data,
    cmap,
    ctext,
    header,
)

from dmf_init.approval.webauthn_cbor import Refusal
from dmf_init.approval.webauthn_types import Registry, RegistryEntry
from dmf_init.approval.webauthn_verify import verify_assertion, verify_bind

OPERATIONS = ["approve", "enroll-approve", "remove-approve"]
ALL_FOUR = [*OPERATIONS, "bind"]


def run(purpose: str, response, **changes):
    ctx = ceremony(purpose, **changes)
    return (verify_bind if purpose == "bind" else verify_assertion)(ctx, response)


def code(purpose: str, response, **changes) -> str:
    with pytest.raises(Refusal) as caught:
        run(purpose, response, **changes)
    return caught.value.code


def signer(purpose: str) -> bytes:
    return CRED_ID if purpose == "bind" else APPROVER_ID


def make(purpose: str, **kwargs):
    return assertion(purpose, raw_id=signer(purpose), **kwargs)


@pytest.mark.parametrize("purpose", ALL_FOUR)
def test_a_valid_assertion_is_accepted_for_each_purpose(purpose):
    assert run(purpose, make(purpose, counter=5))


def test_a_valid_bind_returns_the_credential_marked_as_bound():
    bound = run("bind", make("bind"))
    assert (bound.bind_recipient, bound.bind_version, bound.counter) == (BIND_RECIPIENT, 3, 1)
    assert bound.session == SESSION


@pytest.mark.parametrize("purpose", ALL_FOUR)
def test_user_verified_clear_is_refused_before_the_signature(purpose):
    response = make(purpose, flags=0x01, signature=b"not a signature")
    assert code(purpose, response) == "user-verified"
    assert code(purpose, make(purpose, flags=0x01)) == "user-verified"  # with a valid signature
    assert run(purpose, make(purpose, flags=0x05))


@pytest.mark.parametrize("purpose", ALL_FOUR)
def test_prf_bytes_in_the_client_results_change_nothing(purpose):
    # The verifier has no input for client results. A response that came with them is the same.
    assert code(purpose, make(purpose, flags=0x01)) == "user-verified"


def test_user_present_clear_is_refused_though_user_verified_is_set():
    assert code("approve", make("approve", flags=0x04)) == "user-present"


@pytest.mark.parametrize("flags", [0x05, 0x0D, 0x1D])
def test_assertion_accepts_the_allowed_backup_flag_pairs(flags):
    assert run("approve", make("approve", flags=flags))


def test_assertion_refuses_backup_state_without_eligibility():
    assert code("approve", make("approve", flags=0x15)) == "flags"


def test_a_change_of_backup_eligibility_since_registration_decides_nothing():
    for flags in (0x0D, 0x05):
        assert run("approve", make("approve", flags=flags))


def test_assertion_refuses_the_attested_data_flag():
    data = header(0x45, 1) + bytes(16) + b"\x00\x10" + CRED_ID
    assert code("approve", make("approve", data=data)) == "flags"


@pytest.mark.parametrize("flags", [0x25, 0x07])
def test_assertion_refuses_a_reserved_flag_bit(flags):
    assert code("approve", make("approve", flags=flags)) == "flags"


EXTENSION = cmap((ctext("hmac-secret"), b"\xf5"))


@pytest.mark.parametrize("extension", [EXTENSION, cmap((ctext("unknown-key"), cint(7)))])
def test_assertion_accepts_an_extension_map(extension):
    data = header(0x85, 1) + extension
    assert run("approve", make("approve", data=data))


@pytest.mark.parametrize("extension", ids=["array", "empty-array", "cut-short", "byte-after",
                                           "no-bytes"], argvalues=[
    b"\x81\x01", b"\x80", EXTENSION[:-1], EXTENSION + b"\x00", b"",
])
def test_assertion_refuses_a_bad_extension_block(extension):
    assert code("approve", make("approve", data=header(0x85, 1) + extension))


def test_assertion_refuses_bytes_after_the_header_without_the_flag():
    assert code("approve", make("approve", data=header(0x05, 1) + b"\x00")) == "trailing-bytes"


@pytest.mark.parametrize("changes, expected", [
    ({"type": "webauthn.create"}, "type"),
    ({"challenge": b64url(bytes(32))}, "challenge"),
    ({"origin": "https://other.example"}, "origin"),
    ({"origin": "https://approve.dmf.example.com:8443"}, "origin"),
])
@pytest.mark.parametrize("purpose", OPERATIONS)
def test_assertion_refuses_wrong_client_data(purpose, changes, expected):
    raw = client_data("webauthn.get", purpose, **changes)
    assert code(purpose, make(purpose, client_json=raw)) == expected


def test_assertion_needs_the_port_when_the_origin_has_one():
    ported = "https://approve.dmf.example.com:8443"
    raw = client_data("webauthn.get", "approve", origin=ported)
    assert run("approve", make("approve", client_json=raw), origin=ported)


@pytest.mark.parametrize("purpose", ["approve", "bind"])
def test_changed_client_data_breaks_the_signature(purpose):
    good = make(purpose)
    changed = client_data("webauthn.get", purpose, extra="x")
    assert code(purpose, replace(good, client_data_json=changed)) == "signature"


def test_a_wrong_rp_id_hash_is_refused():
    assert code("approve", make("approve", data=header(0x05, 1, "other.example"))) == "rp-id-hash"


def test_a_bad_signature_is_refused():
    good = make("approve")
    flipped = good.signature[:-1] + bytes([good.signature[-1] ^ 1])
    assert code("approve", replace(good, signature=flipped)) == "signature"


@pytest.mark.parametrize("value", ["https://sandbox.example", "", None])
@pytest.mark.parametrize("purpose", ["approve", "bind"])
def test_assertion_refuses_any_top_origin(purpose, value):
    raw = client_data("webauthn.get", purpose, topOrigin=value)
    assert code(purpose, make(purpose, client_json=raw)) == "top-origin"


@pytest.mark.parametrize("value", [True, "false", 0, None])
@pytest.mark.parametrize("purpose", ["approve", "bind"])
def test_assertion_refuses_a_cross_origin_that_is_not_false(purpose, value):
    fields = json.loads(client_data("webauthn.get", purpose))
    fields["crossOrigin"] = value
    assert code(purpose, make(purpose, client_json=json.dumps(fields).encode())) == "cross-origin"


@pytest.mark.parametrize("purpose", ["approve", "bind"])
def test_assertion_accepts_an_absent_cross_origin(purpose):
    raw = client_data("webauthn.get", purpose, crossOrigin=ABSENT)
    assert run(purpose, make(purpose, client_json=raw))


def test_assertion_signed_for_another_purpose_is_refused():
    # The challenge in the signed client data is for `remove-approve`.
    other = client_data("webauthn.get", "remove-approve")
    assert code("approve", make("approve", client_json=other)) == "challenge"
    bind_data = client_data("webauthn.get", "bind")
    assert code("enroll-approve", make("enroll-approve", client_json=bind_data)) == "challenge"


@pytest.mark.parametrize("purpose", ["approve", "enroll-approve"])
def test_a_credential_that_isnt_registered_is_refused(purpose):
    response = assertion(purpose, raw_id=CRED_ID)
    assert code(purpose, response, registry=Registry(3, {})) == "credential"
    assert code(purpose, response) == "credential"  # the pending credential isn't in the registry


def test_a_credential_removed_after_begin_is_refused():
    gone = Registry(3, {})
    assert code("approve", make("approve"), registry=gone) == "credential"


def test_a_credential_that_begin_didnt_offer_is_refused():
    other = bytes(range(0x90, 0xA0))
    registry = Registry(3, {other: RegistryEntry(other, ceremony("approve").registry.entries[
        APPROVER_ID].public_key, 0)})
    response = assertion("approve", raw_id=other)
    assert code("approve", response, registry=registry) == "credential"
    assert run("approve", response, registry=registry, options=frozenset({other}))


@pytest.mark.parametrize("purpose", ALL_FOUR)
def test_an_assertion_needs_a_live_pending_session(purpose):
    response = make(purpose)
    state = "open" if purpose == "bind" else "pending"
    assert code(purpose, response, state="done") == "state"
    assert code(purpose, response, state="burned" if purpose == "bind" else "asserted") == "state"
    assert code(purpose, response, now=1790000000) == "expired"
    assert code(purpose, response, epoch="AAAAAAAAAAAAAAAAAAAAAA") == "epoch"
    assert code(purpose, response, used_nonces=frozenset({"QEFCQ0RFRkdISUpLTE1OTw"})) == "nonce"
    assert run(purpose, response, state=state)


def test_a_replay_with_the_nonce_marked_used_is_refused():
    response = make("approve")
    assert run("approve", response)
    assert code("approve", response, used_nonces=frozenset({NONCE})) == "nonce"


def stored(counter: int):
    entry = RegistryEntry(APPROVER_ID, ceremony("approve").registry.entries[APPROVER_ID].public_key,
                          counter)
    return {"registry": Registry(3, {APPROVER_ID: entry})}


def test_a_stored_counter_of_zero_skips_the_check():
    assert run("approve", make("approve", counter=0), **stored(0)).counter == 0
    assert run("approve", make("approve", counter=7), **stored(0)).counter == 7


def test_counters_that_rise_are_accepted():
    assert run("approve", make("approve", counter=8), **stored(7)).counter == 8


@pytest.mark.parametrize("reported", [7, 3, 0])
def test_a_counter_that_doesnt_rise_is_refused(reported):
    assert code("approve", make("approve", counter=reported), **stored(7)) == "counter"


PENDING_ID = bytes(range(0xA0, 0xB0))


@pytest.mark.parametrize("purpose", OPERATIONS)
def test_a_pending_credential_cant_pass_an_operation_assertion(purpose):
    """The key is the registered one's, so only the registry lookup keeps this refused."""
    pending_id = CRED_ID if purpose == "enroll-approve" else PENDING_ID
    pending = replace(ceremony("bind").pending, credential_id=pending_id)
    response = assertion(purpose, raw_id=pending_id)
    changes = {"options": frozenset({pending_id})}
    if purpose != "enroll-approve":
        changes["pending"] = pending
    assert code(purpose, response, **changes) == "credential"


def test_a_pending_credential_cant_pass_another_sessions_bind():
    pending = ceremony("bind").pending
    other = replace(pending, session="BBBBBBBBBBBBBBBBBBBBBB")
    assert code("bind", make("bind"), pending=other) == "credential"
    assert code("bind", make("bind"), pending=None) == "purpose"


def test_bind_refuses_an_assertion_from_another_credential():
    assert code("bind", assertion("bind", raw_id=APPROVER_ID)) == "credential"


def test_bind_refuses_a_reused_register_nonce():
    assert code("bind", make("bind"), used_nonces=frozenset({NONCE})) == "nonce"


def test_bind_uses_the_pending_credentials_key_and_counter():
    pending = replace(ceremony("bind").pending, counter=9)
    assert code("bind", make("bind", counter=9), pending=pending) == "counter"
    assert run("bind", make("bind", counter=10), pending=pending).counter == 10


def test_bind_refuses_a_signature_that_the_pending_key_didnt_make():
    good = make("bind")
    forged = good.signature[:-1] + bytes([good.signature[-1] ^ 1])
    assert code("bind", replace(good, signature=forged)) == "signature"


@pytest.mark.parametrize("purpose", ["approve", "bind"])
def test_assertion_refuses_a_challenge_with_a_lone_surrogate_escape(purpose):
    raw = client_data("webauthn.get", purpose).replace(
        b'"challenge": "', b'"challenge": "\\ud800')
    assert b"\\ud800" in raw
    assert code(purpose, make(purpose, client_json=raw)) == "challenge"
