"""G11: the values each purpose accepts, and the key digest that `bind` signs.

A refused message is checked by its refusal code. Without the purpose rule, the changed
message would still fail later, on the challenge, so a test that only expects a refusal
wouldn't show that the rule ran.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import replace

import pytest
from webauthn_support import (
    BIND_RECIPIENT,
    PK,
    assertion,
    ceremony,
    fields_of,
    registration,
)

from dmf_init.approval.webauthn_cbor import Refusal
from dmf_init.approval.webauthn_purpose import check_purpose, key_digest
from dmf_init.approval.webauthn_types import Registry
from dmf_init.approval.webauthn_verify import verify_assertion, verify_bind, verify_registration

# Another credential's SHA-256 digest request: entry and digest are the plan's, and this
# digest is the plan's `remove-approve` digest, which names the credential 40..4f.
REMOVE_DIGEST = "9363fea39c87c3086c84317aea57de98c8bdb7e67555065307eeb94df4869d9d"
BIND_DIGEST = "3da40cdeda2a775e166b859feef65a79c29916685a883feb0a367a1d34d4d070"
ENROLL_DIGEST = "a23a920e2853a8a7eadd53034a739856faa443a63070e0d75c0a2595d2f62ff3"
REGISTER_DIGEST = "4f2140ee499ca9b03d7d7914cb59524d57682bd09c8dc568780b68b4cdd87f3a"
OTHER_KEY_DIGEST = base64.urlsafe_b64encode(hashlib.sha256(b"\x01" * 32).digest()).rstrip(b"=")


def refuse(purpose: str, why: str, **changes) -> None:
    """Expect a purpose refusal whose reason holds `why`, which names the failed rule."""
    fields = {**fields_of(purpose), **changes.pop("fields", {})}
    with pytest.raises(Refusal) as caught:
        check_purpose(ceremony(purpose, fields=fields, **changes))
    assert caught.value.code == "purpose"
    assert why in caught.value.reason


def accepts(purpose: str, **changes) -> None:
    check_purpose(ceremony(purpose, **changes))


@pytest.mark.parametrize("purpose", ["approve", "register", "bind", "enroll-approve",
                                     "remove-approve"])
def test_each_purposes_vector_fits_its_rules(purpose):
    accepts(purpose)


def test_the_key_digest_is_g3s_digest_of_the_vectors_pk():
    assert PK.hex() == "b1f1b840de7a3241b02748cf9b05b74dc8c5e8451298738817bd76aa8ebe8c2b"
    assert key_digest(PK) == BIND_RECIPIENT
    assert hashlib.sha256(PK).hexdigest() == (
        "01520b9fd72dc69a66a8124bb9126599ca40c3e65da819bbd1c6165aebbcbd6f")


def test_the_vectors_use_the_plans_request_digests():
    assert fields_of("register")["request_digest"] == REGISTER_DIGEST
    assert fields_of("remove-approve")["request_digest"] == REMOVE_DIGEST
    assert fields_of("bind")["request_digest"] == BIND_DIGEST
    assert fields_of("enroll-approve")["request_digest"] == ENROLL_DIGEST


@pytest.mark.parametrize("pk", [b"\x07" * 31, b"\x07" * 33, b""])
def test_a_key_of_the_wrong_length_has_no_digest(pk):
    with pytest.raises(Refusal) as caught:
        key_digest(pk)
    assert caught.value.code == "key"


@pytest.mark.parametrize("recipient", [
    "",
    base64.urlsafe_b64encode(PK).rstrip(b"=").decode(),   # the raw pk in place of its digest
    OTHER_KEY_DIGEST.decode(),                              # the digest of another key
])
def test_bind_refuses_a_recipient_that_is_not_the_key_digest(recipient):
    refuse("bind", "the recipient", fields={"recipient": recipient})


def test_bind_refuses_another_credentials_digest():
    other = "0" * 63 + "1"
    refuse("bind", "the request_digest", fields={"request_digest": other})


@pytest.mark.parametrize("pk", [b"\x07" * 31, b"\x07" * 33])
def test_bind_refuses_a_stored_key_of_the_wrong_length(pk):
    pending = replace(ceremony("bind").pending, pk=pk)
    with pytest.raises(Refusal) as caught:
        check_purpose(ceremony("bind", pending=pending))
    assert caught.value.code == "key"


def test_bind_refuses_a_pending_credential_with_no_key_or_no_credential():
    refuse("bind", "no key to bind", pending=replace(ceremony("bind").pending, pk=None))
    refuse("bind", "no pending credential", pending=None)


def test_bind_needs_the_registry_version_of_its_registration():
    refuse("bind", "the registry_version", fields={"registry_version": 4})


@pytest.mark.parametrize("changes", [
    {"recipient": OTHER_KEY_DIGEST.decode()},
    {"recipient": ""},
    {"registry_version": 4},
    {"policy_sha256": "1" * 64},
    {"entry": "bind"},
])
def test_enroll_approve_refuses_a_changed_field(changes):
    refuse("enroll-approve", f"the {next(iter(changes))}", fields=changes)


def test_enroll_approve_refuses_a_registry_that_moved_after_bind():
    moved = Registry(4, ceremony("approve").registry.entries)
    refuse("enroll-approve", "registry changed", registry=moved)


def test_enroll_approve_refuses_a_credential_that_never_passed_bind():
    unbound = replace(ceremony("enroll-approve").pending, bind_recipient=None, bind_version=None)
    refuse("enroll-approve", "never passed bind", pending=unbound)
    refuse("enroll-approve", "no pending credential", pending=None)


def test_enroll_approve_refuses_a_bind_at_another_version_than_the_message():
    moved = replace(ceremony("enroll-approve").pending, bind_version=2)
    refuse("enroll-approve", "registry changed", pending=moved)


def test_approve_refuses_an_empty_recipient():
    refuse("approve", "executor's key digest", fields={"recipient": ""})


def test_approve_refuses_a_stale_registry_version():
    refuse("approve", "the registry_version", fields={"registry_version": 2})


@pytest.mark.parametrize("purpose", ["register", "remove-approve"])
def test_a_purpose_with_an_empty_recipient_refuses_one(purpose):
    refuse(purpose, "the recipient", fields={"recipient": BIND_RECIPIENT})


def test_remove_approve_refuses_an_unregistered_credential():
    refuse("remove-approve", "isn't registered", removing=bytes(range(0x90, 0xA0)))
    refuse("remove-approve", "isn't registered", removing=None)


@pytest.mark.parametrize("purpose", ["register", "bind", "enroll-approve", "remove-approve"])
def test_a_fixed_purpose_refuses_another_entry_or_policy(purpose):
    refuse(purpose, "the entry", fields={"entry": "ops-admin-password-rotation"})
    refuse(purpose, "the policy_sha256", fields={"policy_sha256": "2" * 64})


def test_register_needs_the_current_registry_version():
    refuse("register", "the registry_version", fields={"registry_version": 3})


def test_register_at_a_later_enrollment_needs_the_registry_version_in_use():
    version3 = Registry(3, ceremony("approve").registry.entries)
    refuse("register", "the registry_version", registry=version3)
    accepts("register", registry=version3, fields={**fields_of("register"),
                                                    "registry_version": 3,
                                                    "request_digest": REGISTER_DIGEST})


def test_the_full_flow_refuses_a_message_with_a_swapped_purpose_field():
    ctx = ceremony("approve", fields={**fields_of("approve"), "purpose": "remove-approve"})
    with pytest.raises(Refusal) as caught:
        verify_assertion(ctx, assertion("approve"))
    assert caught.value.code == "purpose"


def test_the_three_entry_points_refuse_a_session_of_another_purpose():
    for call, purpose, other in ((verify_registration, "register", "bind"),
                                 (verify_bind, "bind", "register"),
                                 (verify_assertion, "approve", "register")):
        ctx = ceremony(other)
        response = registration() if call is verify_registration else assertion(purpose)
        with pytest.raises(Refusal) as caught:
            call(ctx, response)
        assert caught.value.code == "purpose"
