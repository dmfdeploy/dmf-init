"""The approval state: transactions, refusals, unknown outcomes and the two simultaneous races."""

from __future__ import annotations

import json
import re
import threading

import pytest
from approval_state_support import (
    WHO,
    A,
    B,
    C,
    FakeOwner,
    open_state,
    registry_file,
    two_credentials,
)

from dmf_init.approval.state import PENDING, ApprovalState
from dmf_init.approval.state_io import OutcomeUnknown, Refused
from dmf_init.audit.schema import AuditSchemaError


def test_first_transaction_commits_version_one(tmp_path):
    owner = FakeOwner()
    state = open_state(tmp_path, owner)
    assert state.registry() == {"version": 0, "credentials": []}
    answer = state.enroll(0, A, WHO)
    assert answer["seq"] == 1
    assert state.registry() == {"version": 1, "credentials": [A]}
    assert json.loads((tmp_path / "registry.json").read_bytes()) == {
        "version": 1,
        "credentials": [{"id": "cred-a", "copy": "copy-a", "attestation": {"x": 1, "y": [1, 2]}}],
    }
    assert not (tmp_path / PENDING).exists()
    entry = owner.entries[0]
    assert re.fullmatch(r"v0-[0-9a-f]{32}", entry["request_id"])
    assert {k: v for k, v in entry.items() if k not in ("request_id", "seq", "prev", "hash")} == {
        "event": "enroll",
        "credential_id": "cred-a",
        **WHO,
    }


def test_request_id_names_the_starting_version(tmp_path):
    owner = FakeOwner()
    two_credentials(tmp_path, owner)
    assert re.fullmatch(r"v1-[0-9a-f]{32}", owner.entries[1]["request_id"])
    assert owner.entries[0]["request_id"] != owner.entries[1]["request_id"]


def test_enrollment_adds_one_copy_and_keeps_the_others_byte_identical(tmp_path):
    state = two_credentials(tmp_path, FakeOwner())
    before = json.loads(registry_file(tmp_path))
    state.enroll(2, C, WHO)
    after = json.loads(registry_file(tmp_path))
    assert after == {"version": 3, "credentials": [A, B, C]}
    assert after["credentials"][:2] == before["credentials"]
    assert registry_file(tmp_path).count(b'"copy-a"') == 1


def test_removal_takes_exactly_one_credential_and_copy_away(tmp_path):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    state.enroll(2, C, WHO)
    state.remove(3, "cred-b", "cred-a", WHO)
    assert json.loads(registry_file(tmp_path)) == {"version": 4, "credentials": [A, C]}
    assert owner.entries[-1]["event"] == "remove"
    assert owner.entries[-1]["credential_id"] == "cred-b"
    assert b"copy-b" not in registry_file(tmp_path)


def test_stale_version_is_refused_with_no_entry(tmp_path):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    with pytest.raises(Refused):
        state.enroll(1, C, WHO)
    with pytest.raises(Refused):
        state.enroll(3, C, WHO)
    assert len(owner.entries) == 2
    assert state.registry()["version"] == 2
    assert not (tmp_path / PENDING).exists()


def test_a_credential_cannot_approve_its_own_removal(tmp_path):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    with pytest.raises(Refused, match="own removal"):
        state.remove(2, "cred-a", "cred-a", WHO)
    assert len(owner.entries) == 2
    assert state.registry()["credentials"] == [A, B]


def test_the_only_credential_cannot_be_removed(tmp_path):
    owner = FakeOwner()
    state = open_state(tmp_path, owner)
    state.enroll(0, A, WHO)
    with pytest.raises(Refused, match="last credential"):
        state.remove(1, "cred-a", "cred-b", WHO)
    assert len(owner.entries) == 1
    assert state.registry() == {"version": 1, "credentials": [A]}


def test_removing_a_credential_that_is_not_enrolled_is_refused(tmp_path):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    with pytest.raises(Refused, match="isn't enrolled"):
        state.remove(2, "cred-z", "cred-a", WHO)
    assert len(owner.entries) == 2


def test_enrolling_a_second_copy_of_an_id_is_refused(tmp_path):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    with pytest.raises(Refused, match="already enrolled"):
        state.enroll(2, {"id": "cred-a", "copy": "other"}, WHO)
    assert len(owner.entries) == 2


def test_a_schema_failure_never_reaches_the_owner(tmp_path):
    owner = FakeOwner()
    state = open_state(tmp_path, owner)
    with pytest.raises(AuditSchemaError):
        state.enroll(0, A, {**WHO, "reason": "a biometric scan"})
    assert owner.calls == []
    assert not (tmp_path / PENDING).exists()
    assert state.registry()["version"] == 0


def test_refused_deletes_pending_and_leaves_the_registry(tmp_path):
    owner = FakeOwner()
    answers = [{"result": "refused"}]
    state = ApprovalState(tmp_path, lambda entry: answers.pop() if answers else owner(entry))
    with pytest.raises(Refused, match="audit owner"):
        state.enroll(0, A, WHO)
    assert not (tmp_path / PENDING).exists()
    assert not (tmp_path / "registry.json").exists()
    assert state.registry() == {"version": 0, "credentials": []}
    # Nothing is pending, so another transaction can start.
    state.enroll(0, A, WHO)
    assert state.registry()["version"] == 1
    assert len(owner.entries) == 1


def test_unknown_outcome_keeps_pending_blocks_others_and_the_return_commits(tmp_path):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    owner.down = True
    old = registry_file(tmp_path)
    with pytest.raises(OutcomeUnknown):
        state.enroll(2, C, WHO)
    assert registry_file(tmp_path) == old
    assert (tmp_path / PENDING).exists()
    with pytest.raises(OutcomeUnknown):
        state.enroll(2, {"id": "cred-d", "copy": "d"}, WHO)
    with pytest.raises(OutcomeUnknown):
        state.remove(2, "cred-b", "cred-a", WHO)
    owner.down = False
    answer = state.retry()
    assert answer["seq"] == 3
    assert json.loads(registry_file(tmp_path)) == {"version": 3, "credentials": [A, B, C]}
    assert not (tmp_path / PENDING).exists()
    assert state.retry() is None
    assert [e["credential_id"] for e in owner.entries] == ["cred-a", "cred-b", "cred-c"]


def test_a_broken_record_is_an_unknown_outcome(tmp_path):
    owner = FakeOwner()
    state = open_state(tmp_path, owner)
    owner.broken = True
    with pytest.raises(OutcomeUnknown):
        state.enroll(0, A, WHO)
    assert not (tmp_path / "registry.json").exists()
    assert (tmp_path / PENDING).exists()
    with pytest.raises(OutcomeUnknown):
        state.enroll(0, B, WHO)
    assert owner.entries == []
    owner.broken = False
    state.retry()
    assert state.registry()["credentials"] == [A]


@pytest.mark.parametrize(
    "answer",
    [
        None,
        "written",
        {},
        {"result": "written"},
        {"result": "written", "seq": 1},
        {"result": "written", "seq": "1", "hash": "h"},
        {"result": "written", "seq": True, "hash": "h"},
        {"result": "written", "seq": 1, "hash": ""},
        {"result": "written", "seq": 1, "hash": "h", "extra": 1},
        {"result": "refused", "extra": 1},
        {"result": "ok"},
    ],
)
def test_any_other_answer_is_an_unknown_outcome(tmp_path, answer):
    state = ApprovalState(tmp_path, lambda entry: answer)
    with pytest.raises(OutcomeUnknown):
        state.enroll(0, A, WHO)
    assert (tmp_path / PENDING).exists()
    assert not (tmp_path / "registry.json").exists()


def test_lost_reply_sends_the_same_bytes_and_commits_once(tmp_path):
    owner = FakeOwner()
    state = open_state(tmp_path, owner)
    owner.drop_answers = 1
    with pytest.raises(OutcomeUnknown):
        state.enroll(0, A, WHO)
    assert len(owner.entries) == 1
    assert state.registry()["version"] == 0
    state.retry()
    assert len(owner.entries) == 1
    assert owner.calls[0] == owner.calls[1]
    assert json.dumps(owner.calls[0]) == json.dumps(owner.calls[1])
    assert json.loads(registry_file(tmp_path)) == {"version": 1, "credentials": [A]}


def test_the_pending_file_holds_the_entry_the_version_and_the_new_registry(tmp_path):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    owner.down = True
    with pytest.raises(OutcomeUnknown):
        state.enroll(2, C, WHO)
    pending = json.loads((tmp_path / PENDING).read_bytes())
    assert set(pending) == {"request_id", "entry", "start_version", "registry"}
    assert pending["start_version"] == 2
    assert re.fullmatch(r"v2-[0-9a-f]{32}", pending["request_id"])
    assert pending["entry"] == {
        "event": "enroll",
        "credential_id": "cred-c",
        "request_id": pending["request_id"],
        **WHO,
    }
    assert pending["registry"] == {"version": 3, "credentials": [A, B, C]}


def _race(calls):
    outcomes = [None] * len(calls)
    barrier = threading.Barrier(len(calls))

    def run(index, call):
        barrier.wait()
        try:
            call()
            outcomes[index] = "committed"
        except Refused:
            outcomes[index] = "refused"

    threads = [threading.Thread(target=run, args=(i, c)) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return sorted(outcomes)


def test_two_simultaneous_enrollments_commit_one(tmp_path):
    owner = FakeOwner()
    state = open_state(tmp_path, owner)
    outcomes = _race([lambda: state.enroll(0, A, WHO), lambda: state.enroll(0, B, WHO)])
    assert outcomes == ["committed", "refused"]
    assert [e["event"] for e in owner.entries] == ["enroll"]
    assert state.registry()["version"] == 1
    assert len(state.registry()["credentials"]) == 1


def test_two_simultaneous_removals_commit_one_and_one_credential_remains(tmp_path):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    outcomes = _race(
        [
            lambda: state.remove(2, "cred-b", "cred-a", WHO),
            lambda: state.remove(2, "cred-a", "cred-b", WHO),
        ]
    )
    assert outcomes == ["committed", "refused"]
    assert [e["event"] for e in owner.entries] == ["enroll", "enroll", "remove"]
    assert len(state.registry()["credentials"]) == 1
    assert state.registry()["version"] == 3


def test_a_closed_state_refuses_work(tmp_path):
    state = open_state(tmp_path, FakeOwner())
    state.close()
    with pytest.raises(RuntimeError):
        state.enroll(0, A, WHO)
