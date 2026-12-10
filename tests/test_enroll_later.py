"""A later enrollment on the server (D7): cases 4, 20, 24, 27 and 28, and the values that the
service presents for a pending credential (G3, decision 109).

Each expected value is a literal of the build plan (its request digests, G3's `pk`, key digest
and copy) or comes from `hashlib` applied by hand to the message the page receives.
"""

import json
import re

import pytest
from approval_service_support import ADMIN, REFUSAL, independent_challenge, ok
from approval_state_support import WHO
from enroll_support import (
    BIND_RECIPIENT,
    COPY,
    DIGESTS,
    ENROLL_BEGIN,
    LABEL,
    PK_TEXT,
    SECOND_ID,
    Enroller,
    assertion_for,
    credential_record,
    registration_for,
)
from webauthn_support import APPROVER_ID, CRED_ID, POINT, X, Y, b64url


@pytest.fixture
def h(tmp_path):
    harness = Enroller(tmp_path)
    yield harness
    harness.close()


def test_a_later_enrollment_adds_exactly_one_copy_and_changes_no_other(h):  # cases 24 and 28
    before = h.registry()
    session = h.later()
    h.bound(session)
    assert h.registry() == before  # nothing changes before the enrolled assertion
    answer = ok(h.approve(session))
    assert answer == {"result": "done", "registry_version": 2}
    after = h.registry()
    assert after["version"] == 2
    assert after["credentials"][0] == before["credentials"][0]  # byte-identical
    assert json.dumps(after["credentials"][0]) == json.dumps(before["credentials"][0])
    assert [c["id"] for c in after["credentials"]] == [b64url(APPROVER_ID), b64url(CRED_ID)]
    assert after["credentials"][1]["copy"] == COPY
    assert after["credentials"][1]["public_key"] == b64url(POINT)


def test_the_audit_entry_holds_the_fields_g5_lists_and_nothing_else(h):  # G5, G9
    session = h.later()
    h.bound(session)
    h.approve(session)
    sent = h.owner.calls[-1]
    assert set(sent) == {"event", "request_id", "credential_id", "reason"}
    assert sent["event"] == "enroll" and sent["credential_id"] == b64url(CRED_ID)
    assert sent["request_id"].startswith("v1-")
    text = json.dumps(sent)
    for secret in (COPY, PK_TEXT, session):
        assert secret not in text


def test_each_message_carries_the_plans_digests_and_the_challenge_of_d1(h):  # G11
    session = h.later()
    registered = h.offer(session, "register")
    assert registered["message"]["request_digest"] == DIGESTS["register"]
    assert registered["message"]["recipient"] == ""
    assert registered["message"]["registry_version"] == 1
    h.finish_raw(session, "register", registration_for(registered), label=LABEL)
    bind = h.offer(session, "bind", pk=PK_TEXT)
    assert bind["message"]["request_digest"] == DIGESTS["bind"]
    assert bind["message"]["recipient"] == BIND_RECIPIENT
    assert bind["message"]["policy_sha256"] == "0" * 64
    for begun in (registered, bind):
        assert begun["challenge"] == b64url(independent_challenge(begun["message"]))
    h.finish_raw(session, "bind", assertion_for(bind, CRED_ID))
    approve = h.offer(session, "enroll-approve")
    assert approve["message"]["request_digest"] == DIGESTS["enroll-approve"]
    assert approve["message"]["recipient"] == BIND_RECIPIENT
    assert approve["challenge"] == b64url(independent_challenge(approve["message"]))
    assert approve["options"] == [b64url(APPROVER_ID)]


def test_the_credential_route_presents_what_bind_fixed(h):  # G3, decision 109
    session = h.later()
    h.bound(session)
    first = ok(h.credential_route(session))
    assert first["credential_id"] == b64url(CRED_ID)
    assert first["public_key"] == b64url(POINT)
    cose = "a5010203262001215820" + X.hex() + "225820" + Y.hex()
    assert first["cose_key"] == b64url(bytes.fromhex(cose))
    assert first["pk"] == PK_TEXT and first["session"] == session
    assert first["registry_version"] == 1
    bind = first["bind"]
    assert bind["message"]["purpose"] == "bind"
    assert bind["message"]["recipient"] == BIND_RECIPIENT
    assert bind["authenticator_data"] and bind["client_data_json"] and bind["signature"]
    assert ok(h.credential_route(session)) == first  # the same on every call


def test_the_credential_route_gives_nothing_before_bind(h):
    session = h.later()
    assert h.credential_route(session) == REFUSAL
    h.register(session)
    assert h.credential_route(session) == REFUSAL


def test_a_second_register_bind_or_pk_cannot_replace_the_values(h):  # decision 109
    session = h.later()
    h.register(session)
    assert h.offer_raw(session, "register") == REFUSAL  # the first valid registration wins
    h.bind(session)
    fixed = ok(h.credential_route(session))
    assert h.offer_raw(session, "bind", pk=b64url(bytes(32))) == REFUSAL
    assert h.offer_raw(session, "register") == REFUSAL
    other = registration_for(
        {"challenge": fixed["bind"]["message"]["nonce"]}, SECOND_ID)
    assert h.finish_raw(session, "register", other, label=LABEL) == REFUSAL
    assert ok(h.credential_route(session)) == fixed


def test_a_pk_that_is_not_32_bytes_is_refused_and_stored_nowhere(h):  # G11
    session = h.later()
    h.register(session)
    for pk in (bytes(31), bytes(33), b""):
        assert h.offer_raw(session, "bind", pk=b64url(pk)) == REFUSAL
    assert ok(h.bind(session)) == {"result": "bound"}  # the refused tries stored nothing


def test_a_pending_credential_cannot_approve_enroll_approve_or_remove(h):  # case 27
    h.service.state.enroll(1, credential_record(SECOND_ID), WHO)
    session = h.later()
    h.bound(session)
    begun = h.offer(session, "enroll-approve")
    refused = h.finish_raw(session, "enroll-approve", assertion_for(begun, CRED_ID),
                           copy=COPY, registry_version=2)
    assert refused == REFUSAL
    removal = h.later("remove")
    asked = h.begin_removal(removal, b64url(SECOND_ID))
    assert h.finish_raw(removal, "remove-approve", assertion_for(asked, CRED_ID)) == REFUSAL
    approval, begun = h.started()
    assert h.finish(approval, assertion_for(begun, CRED_ID)) == REFUSAL
    assert h.registry()["version"] == 2 and len(h.enrolled_ids()) == 2


def test_an_assertion_of_an_earlier_step_is_refused_at_the_next_step_and_again_at_its_own(h):
    session = h.later()
    assert ok(h.register(session)) == {"result": "registered"}
    begun = h.offer(session, "bind", pk=PK_TEXT)
    signed = assertion_for(begun, CRED_ID)
    assert ok(h.finish_raw(session, "bind", signed)) == {"result": "bound"}
    assert h.finish_raw(session, "bind", signed) == REFUSAL
    next_step = h.offer(session, "enroll-approve")
    assert h.finish_raw(session, "enroll-approve", signed, copy=COPY, registry_version=1) == REFUSAL
    assert next_step["message"]["purpose"] == "enroll-approve" and len(h.enrolled_ids()) == 1


def test_a_pending_credential_cannot_bind_in_another_session(h):  # case 27
    first, second = h.later(), h.later()
    h.bound(first)
    h.register(second, SECOND_ID)
    stolen = h.offer(first, "enroll-approve")  # a signed challenge of the first session
    begun = h.offer(second, "bind", pk=PK_TEXT)
    assert h.finish_raw(second, "bind", assertion_for(stolen, SECOND_ID)) == REFUSAL
    assert h.finish_raw(second, "bind", assertion_for(begun, CRED_ID)) == REFUSAL
    assert ok(h.credential_route(first))["credential_id"] == b64url(CRED_ID)
    assert h.credential_route(second) == REFUSAL


def test_a_console_session_with_no_enrolled_assertion_changes_nothing(h):  # case 20
    session = h.later()
    h.bound(session)
    begun = h.offer(session, "enroll-approve")
    answers = [
        h.finish_raw(session, "enroll-approve", {}, copy=COPY, registry_version=1),
        h.finish_raw(session, "enroll-approve", assertion_for(begun, CRED_ID), copy=COPY,
                     registry_version=1),  # the pending credential isn't enrolled
        h.finish_raw(session, "enroll-approve", assertion_for(begun, APPROVER_ID, flags=0x01),
                     copy=COPY, registry_version=1),  # no user verification
        h.post("/v1/enroll/finish", {"session": session, "step": "enroll-approve",
                                     "copy": COPY, "registry_version": 1}),
    ]
    assert answers == [REFUSAL] * 4
    assert h.registry()["version"] == 1 and len(h.owner.entries) == 1
    h.service.state.enroll(1, credential_record(SECOND_ID), WHO)  # a second, so one can go
    removal = h.later("remove")
    asked = h.begin_removal(removal, b64url(APPROVER_ID))
    assert h.finish_raw(removal, "remove-approve", {}) == REFUSAL
    by_pending = assertion_for(asked, CRED_ID)  # a credential that isn't enrolled
    assert h.finish_raw(removal, "remove-approve", by_pending) == REFUSAL
    assert h.registry()["version"] == 2 and len(h.owner.entries) == 2


def test_an_approver_removed_after_begin_gets_no_copy_and_changes_nothing(h):  # case 4
    h.service.state.enroll(1, credential_record(SECOND_ID), WHO)
    session = h.later()
    h.bound(session)
    begun = h.offer(session, "enroll-approve")
    h.service.state.remove(2, b64url(APPROVER_ID), b64url(SECOND_ID), WHO)
    refused = h.finish_raw(session, "enroll-approve", assertion_for(begun, APPROVER_ID),
                           copy=COPY, registry_version=2)
    assert refused == REFUSAL
    assert h.enrolled_ids() == [b64url(SECOND_ID)] and h.registry()["version"] == 3


def test_a_removed_credential_gets_no_copy_from_an_approval(h):  # case 4
    approval, begun = h.started()
    h.service.state.enroll(1, credential_record(SECOND_ID), WHO)
    h.service.state.remove(2, b64url(APPROVER_ID), b64url(SECOND_ID), WHO)
    assert h.finish(approval, assertion_for(begun, APPROVER_ID)) == REFUSAL


def test_a_credential_bound_at_an_older_version_gets_no_approval(h):  # cases 24 and 4
    session = h.later()
    h.bound(session)
    h.service.state.enroll(1, credential_record(SECOND_ID), WHO)  # the version moves to 2
    assert h.offer_raw(session, "enroll-approve") == REFUSAL
    assert h.enrolled_ids() == [b64url(APPROVER_ID), b64url(SECOND_ID)]


def test_a_message_begun_before_another_enrollment_is_refused_after_it(h):  # case 24
    session = h.later()
    h.bound(session)
    begun = h.offer(session, "enroll-approve")
    h.service.state.enroll(1, credential_record(SECOND_ID), WHO)
    refused = h.finish_raw(session, "enroll-approve", assertion_for(begun, APPROVER_ID),
                           copy=COPY, registry_version=2)
    assert refused == REFUSAL
    assert h.registry()["version"] == 2 and len(h.enroll_entries()) == 2


def test_a_copy_made_against_an_older_version_is_refused(h):  # case 24
    session = h.later()
    h.bound(session)
    begun = h.offer(session, "enroll-approve")
    secret = ok(h.release(session, begun))["secret"]
    assert h.copy_request(session, COPY, 0, secret) == REFUSAL  # made against version 0
    assert h.registry()["version"] == 1 and len(h.enroll_entries()) == 1
    assert h.copy_request(session, COPY, 1, secret) == REFUSAL  # the secret was spent
    assert h.registry()["version"] == 1 and len(h.enroll_entries()) == 1


@pytest.mark.parametrize("copy", [
    b64url(b"\x02" + bytes(60)),  # another version byte
    b64url(b"\x01" + bytes(48)),  # 49 bytes
    b64url(b"\x01" + bytes(4096)),  # 4097 bytes
    b64url(b"\x01" + bytes(60)) + "=",  # padding: it must re-encode to itself
    "", "A" * 5463, None, 7,
])
def test_a_copy_with_another_layout_or_length_is_refused(h, copy):  # G3
    session = h.later()
    h.bound(session)
    assert h.approve(session, copy=copy) == REFUSAL
    assert h.registry()["version"] == 1


@pytest.mark.parametrize("size", [50, 4096])
def test_a_copy_at_the_length_limits_is_stored_as_given(h, size):  # G3
    session = h.later()
    h.bound(session)
    copy = b64url(b"\x01" + bytes(size - 1))
    assert ok(h.approve(session, copy=copy))["result"] == "done"
    assert h.registry()["credentials"][1]["copy"] == copy


def test_the_group_answer_is_stored_as_claimed_and_never_for_unknowns(h):  # the warning
    session = h.later()
    h.bound(session)
    ok(h.approve(session, group="new"))
    claimed = h.owner.calls[-1]["claimed"]  # what was sent, checked against the plan's shape
    assert set(claimed) == {"group"} and re.fullmatch(r"[0-9a-f]{16}", claimed["group"])
    assert h.registry()["credentials"][1]["claimed"] == claimed
    assert "claimed" not in h.registry()["credentials"][0]
    nothing = h.later()
    h.bound(nothing, SECOND_ID)
    assert h.offer(nothing, "enroll-approve")["groups"] == [claimed["group"]]
    assert h.finish_raw(nothing, "enroll-approve", {}, group="no-such-group") == REFUSAL


def test_a_step_the_session_kind_doesnt_allow_is_refused(h):
    enrolling, removing = h.later(), h.later("remove")
    assert h.offer_raw(enrolling, "remove-approve", credential=b64url(APPROVER_ID)) == REFUSAL
    assert h.offer_raw(removing, "register") == REFUSAL
    assert h.offer_raw(enrolling, "approve") == REFUSAL  # no way to approve an operation
    assert h.post(ENROLL_BEGIN, {"session": enrolling, "step": "register", "code": "A"}) == REFUSAL
    assert h.post(ENROLL_BEGIN, {"session": enrolling}) == REFUSAL
    assert ok(h.offer_raw(enrolling, "register"))["message"]["purpose"] == "register"
    assert ADMIN  # the source of every call above
