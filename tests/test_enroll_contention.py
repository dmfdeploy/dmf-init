"""Two sessions and one pending entry (D7): the session that goes second is refused.

While one session's entry has no answer from the owner, a step of another session sends that
entry again before anything of its own starts. This keeps a second session from reporting `done`
for the first one's change. The cases are the ones of fix 4: removals and enrollments of the
same credential, an owner that refuses, and two first enrollments.
"""

import pytest
from approval_service_support import REFUSAL, ok
from approval_state_support import WHO
from enroll_support import (
    COPY,
    SECOND_ID,
    THIRD_ID,
    Enroller,
    RaisingOwner,
    assertion_for,
    credential_record,
    shown,
)
from webauthn_support import APPROVER_ID, CRED_ID, b64url

FINISH = "/v1/enroll/finish"
UNKNOWN = {"result": "unknown"}


@pytest.fixture
def h(tmp_path):
    harness = Enroller(tmp_path, owner=RaisingOwner())
    harness.service.state.enroll(1, credential_record(SECOND_ID, "copy-of-b"), WHO)
    harness.service.state.enroll(2, credential_record(THIRD_ID, "copy-of-c"), WHO)
    yield harness
    harness.close()


def removing(h, removed: bytes, approver: bytes) -> dict:
    """A removal session, begun, with the request that finishes it."""
    session = h.later("remove")
    begun = h.offer(session, "remove-approve", credential=b64url(removed))
    return {"session": session, "step": "remove-approve",
            "response": assertion_for(begun, approver)}


def enrolling(h, copy: str) -> dict:
    """A later enrollment of the credential `CRED_ID`, bound, with the request that finishes it."""
    session = h.later()
    h.bound(session)
    begun = h.offer(session, "enroll-approve")
    return {"session": session, "step": "enroll-approve", "copy": copy,
            "response": assertion_for(begun, APPROVER_ID),
            "registry_version": begun["message"]["registry_version"]}


def removals_of(h, credential: bytes) -> list[dict]:
    return [e for e in h.owner.entries
            if e["event"] == "remove" and e["credential_id"] == b64url(credential)]


def test_two_removals_of_one_credential_report_done_for_the_first_only(h):  # row 1
    first = removing(h, THIRD_ID, APPROVER_ID)
    second = removing(h, THIRD_ID, SECOND_ID)
    h.owner.fail = ConnectionError("the owner isn't running")
    assert ok(h.post(FINISH, first)) == UNKNOWN
    assert ok(h.post(FINISH, second)) == UNKNOWN  # nothing of its own starts
    h.owner.fail = None
    assert ok(h.post(FINISH, first))["result"] == "done"
    assert h.post(FINISH, second) == REFUSAL
    assert h.enrolled_ids() == [b64url(APPROVER_ID), b64url(SECOND_ID)]
    assert len(removals_of(h, THIRD_ID)) == 1


def test_the_second_session_is_refused_even_if_it_asks_before_the_first(h):  # row 1
    first = removing(h, THIRD_ID, APPROVER_ID)
    second = removing(h, THIRD_ID, SECOND_ID)
    h.owner.fail = ConnectionError("the owner isn't running")
    assert ok(h.post(FINISH, first)) == UNKNOWN
    assert ok(h.post(FINISH, second)) == UNKNOWN
    h.owner.fail = None
    assert h.post(FINISH, second) == REFUSAL  # this call sends A's entry, then refuses B
    assert ok(h.post(FINISH, first))["result"] == "done"
    assert len(removals_of(h, THIRD_ID)) == 1


def test_two_enrollments_of_one_credential_keep_the_first_copy(h):  # row 2
    first = enrolling(h, COPY)
    other = b64url(b"\x01" + bytes(range(73)))
    second = enrolling(h, other)
    h.owner.fail = ConnectionError("the owner isn't running")
    assert ok(h.post(FINISH, first)) == UNKNOWN
    assert ok(h.post(FINISH, second)) == UNKNOWN
    h.owner.fail = None
    assert ok(h.post(FINISH, first))["result"] == "done"
    assert h.post(FINISH, second) == REFUSAL
    held = [c for c in h.registry()["credentials"] if c["id"] == b64url(CRED_ID)]
    assert len(held) == 1 and held[0]["copy"] == COPY


def test_a_refused_entry_lets_the_second_session_run_its_own(h):  # row 3
    first = removing(h, THIRD_ID, APPROVER_ID)
    second = removing(h, SECOND_ID, APPROVER_ID)
    h.owner.fail = ConnectionError("the owner isn't running")
    assert ok(h.post(FINISH, first)) == UNKNOWN
    assert ok(h.post(FINISH, second)) == UNKNOWN
    h.owner.fail = None
    real = h.owner.append
    h.owner.append = lambda entry: ({"result": "refused"}
                                    if entry["credential_id"] == b64url(THIRD_ID) else real(entry))
    assert ok(h.post(FINISH, second))["result"] == "done"
    assert h.post(FINISH, first) == REFUSAL
    assert h.enrolled_ids() == [b64url(APPROVER_ID), b64url(THIRD_ID)]
    assert [e["credential_id"] for e in h.owner.entries if e["event"] == "remove"] == [
        b64url(SECOND_ID)]


def refuse_the_next_entry(h) -> None:
    """The owner refuses the next entry it receives and answers the later ones as usual."""
    real = h.owner.append
    refused = []

    def append(entry):
        if not refused:
            refused.append(entry)
            return {"result": "refused"}
        return real(entry)

    h.owner.append = append


def test_a_removal_refused_during_the_others_step_is_not_reported_done(h):  # row 3b
    first = removing(h, THIRD_ID, APPROVER_ID)
    second = removing(h, THIRD_ID, SECOND_ID)
    h.owner.fail = ConnectionError("the owner isn't running")
    assert ok(h.post(FINISH, first)) == UNKNOWN
    h.owner.fail = None
    refuse_the_next_entry(h)
    assert ok(h.post(FINISH, second))["result"] == "done"  # A's entry is refused, then its own
    assert h.post(FINISH, first) == REFUSAL
    assert h.enrolled_ids() == [b64url(APPROVER_ID), b64url(SECOND_ID)]
    assert len(removals_of(h, THIRD_ID)) == 1


def test_an_enrollment_refused_during_the_others_step_is_not_reported_done(h):  # row 3c
    first = enrolling(h, COPY)
    other = b64url(b"\x01" + bytes(range(73)))
    second = enrolling(h, other)
    h.owner.fail = ConnectionError("the owner isn't running")
    assert ok(h.post(FINISH, first)) == UNKNOWN
    h.owner.fail = None
    refuse_the_next_entry(h)
    assert ok(h.post(FINISH, second))["result"] == "done"
    assert h.post(FINISH, first) == REFUSAL
    held = [c for c in h.registry()["credentials"] if c["id"] == b64url(CRED_ID)]
    assert len(held) == 1 and held[0]["copy"] == other


def test_an_entry_accepted_during_the_others_step_is_done_for_its_own_session(h):  # row 3d
    first = removing(h, THIRD_ID, APPROVER_ID)
    second = removing(h, SECOND_ID, APPROVER_ID)
    h.owner.fail = ConnectionError("the owner isn't running")
    assert ok(h.post(FINISH, first)) == UNKNOWN
    h.owner.fail = None
    assert h.post(FINISH, second) == REFUSAL  # A's entry is accepted; B's version is old
    assert ok(h.post(FINISH, first))["result"] == "done"
    assert h.enrolled_ids() == [b64url(APPROVER_ID), b64url(SECOND_ID)]


def started(h):
    record = h.bootstrap()
    return record["session"], record["code"]


@pytest.fixture
def empty(tmp_path):
    harness = Enroller(tmp_path, credential=None, owner=RaisingOwner())
    yield harness
    harness.close()


def test_a_first_enrollment_recovers_its_outcome_after_another_resolved_its_entry(empty):  # row 4
    h = empty
    first, code_first = started(h)
    second, code_second = started(h)
    h.bound(first, CRED_ID, code=code_first)
    h.bound(second, SECOND_ID, code=code_second)
    h.owner.fail = ConnectionError("the owner isn't running")
    assert h.confirm(first, shown(CRED_ID, first)) == (202, UNKNOWN)
    assert h.confirm(second, shown(SECOND_ID, second)) == (202, UNKNOWN)
    h.owner.fail = None
    assert h.confirm(second, shown(SECOND_ID, second))[0] == 409  # it sent A's entry, then refused
    assert h.enrolled_ids() == [b64url(CRED_ID)]
    status, answer = h.confirm(first, shown(CRED_ID, first))
    assert (status, answer) == (200, {"result": "done", "registry_version": 1})
    assert h.enrolled_ids() == [b64url(CRED_ID)]


def test_a_new_first_enrollment_on_a_non_empty_registry_is_refused(h):  # row 5
    assert h.installer("/v1/bootstrap", {})[0] == 409
