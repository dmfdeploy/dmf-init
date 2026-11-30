"""A removal on the server (D7): cases 4, 21, 22 and 23.

Expected values are the plan's: the `remove` entry's fields (G5), the digest of G11 for the
credential `40..4f`, and the registry's own bytes before and after.
"""

import json

import pytest
from approval_service_support import REFUSAL, ok
from approval_state_support import WHO
from enroll_support import DIGESTS, SECOND_ID, THIRD_ID, Enroller, assertion_for, credential_record
from webauthn_support import APPROVER_ID, CRED_ID, b64url

A, B, C = b64url(APPROVER_ID), b64url(SECOND_ID), b64url(THIRD_ID)


@pytest.fixture
def h(tmp_path):
    harness = Enroller(tmp_path)
    harness.service.state.enroll(1, credential_record(SECOND_ID, "copy-of-b"), WHO)
    yield harness
    harness.close()


def test_a_removal_approved_by_another_passkey_takes_one_credential_and_its_copy(h):  # case 23
    before = h.registry()
    session = h.later("remove")
    begun = h.offer(session, "remove-approve", credential=A)
    assert begun["message"]["request_digest"] != DIGESTS["remove-approve"]  # A isn't 40..4f
    assert begun["message"]["recipient"] == "" and begun["options"] == sorted([A, B])
    answer = ok(h.finish_raw(session, "remove-approve", assertion_for(begun, SECOND_ID)))
    assert answer == {"result": "done", "registry_version": 3}
    after = h.registry()
    assert after["version"] == 3 and [c["id"] for c in after["credentials"]] == [B]
    assert json.dumps(after["credentials"][0]) == json.dumps(before["credentials"][1])
    assert "copy-of-the-approver" not in json.dumps(after)  # the copy is gone
    entry = h.owner.calls[-1]
    assert set(entry) == {"event", "request_id", "credential_id", "reason"}
    assert entry["event"] == "remove" and entry["credential_id"] == A
    assert "which the entry doesn't name" in entry["reason"]  # the entry states the limit
    assert "claimed" not in entry


def test_the_remove_message_digest_is_the_plans_for_the_credential_40_to_4f(h):  # G11
    h.service.state.enroll(2, credential_record(CRED_ID), WHO)
    session = h.later("remove")
    begun = h.offer(session, "remove-approve", credential=b64url(CRED_ID))
    assert begun["message"]["request_digest"] == DIGESTS["remove-approve"]
    assert begun["message"]["registry_version"] == 3


def test_a_passkey_cannot_approve_its_own_removal(h):  # case 21
    session = h.later("remove")
    begun = h.offer(session, "remove-approve", credential=A)
    own = h.finish_raw(session, "remove-approve", assertion_for(begun, APPROVER_ID))
    assert own == REFUSAL
    assert h.enrolled_ids() == [A, B] and h.registry()["version"] == 2
    assert [e["event"] for e in h.owner.entries] == ["enroll", "enroll"]
    other = h.finish_raw(session, "remove-approve", assertion_for(begun, SECOND_ID, counter=2))
    assert ok(other)["result"] == "done"  # the session stayed open for another passkey


def test_the_last_passkey_is_never_removed(h):  # case 22
    h.service.state.remove(2, A, B, WHO)
    assert h.enrolled_ids() == [B]
    session = h.later("remove")
    begun = h.offer(session, "remove-approve", credential=B)
    assert h.finish_raw(session, "remove-approve", assertion_for(begun, SECOND_ID)) == REFUSAL
    assert h.enrolled_ids() == [B]
    assert [e["event"] for e in h.owner.entries].count("remove") == 1  # only the setup's


def test_a_credential_that_isnt_registered_cannot_be_named_for_removal(h):  # G11
    session = h.later("remove")
    assert h.offer_raw(session, "remove-approve", credential=C) == REFUSAL
    assert h.offer_raw(session, "remove-approve", credential="not base64!") == REFUSAL
    assert h.offer_raw(session, "remove-approve") == REFUSAL
    assert h.enrolled_ids() == [A, B]


def test_a_credential_removed_after_begin_cannot_be_removed_again(h):  # case 4
    first, second = h.later("remove"), h.later("remove")
    begun_first = h.offer(first, "remove-approve", credential=B)
    begun_second = h.offer(second, "remove-approve", credential=B)
    done = h.finish_raw(first, "remove-approve", assertion_for(begun_first, APPROVER_ID))
    assert ok(done)["result"] == "done"
    again = h.finish_raw(second, "remove-approve", assertion_for(begun_second, APPROVER_ID))
    assert again == REFUSAL
    assert h.enrolled_ids() == [A] and [e["event"] for e in h.owner.entries][-1] == "remove"
    assert len(h.owner.entries) == 3


def test_a_removal_changes_nothing_until_the_assertion(h):  # case 20
    session = h.later("remove")
    h.offer(session, "remove-approve", credential=A)
    assert h.registry()["version"] == 2 and len(h.owner.entries) == 2
