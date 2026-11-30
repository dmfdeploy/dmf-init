"""The approval state: transactions, refusals, unknown outcomes and the two simultaneous races."""

from __future__ import annotations

import json
import re
import threading

import pytest
from approval_state_support import (
    COPY_A,
    COPY_B,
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


def test_first_transaction_commits_version_one(tmp_path):
    owner = FakeOwner()
    state = open_state(tmp_path, owner)
    assert state.registry() == {"version": 0, "credentials": []}
    answer = state.enroll(0, A, WHO)
    assert answer["seq"] == 1
    assert state.registry() == {"version": 1, "credentials": [A]}
    assert json.loads((tmp_path / "registry.json").read_bytes()) == {
        "version": 1,
        "credentials": [
            {
                "id": "cred-a",
                "copy": 'caf\u00e9 \u2028 "q" \\ end',
                "attestation": {"x": 1, "y": [1, 2]},
            }
        ],
    }
    assert not (tmp_path / PENDING).exists()
    entry = owner.entries[0]
    assert re.fullmatch(r"v0-[0-9a-f]{32}", entry["request_id"])
    assert {k: v for k, v in entry.items() if k not in ("request_id", "seq", "prev", "hash")} == {
        "event": "enroll",
        "credential_id": "cred-a",
        **WHO,
    }


def test_enrollment_adds_one_copy_and_keeps_the_others_byte_identical(tmp_path):
    state = two_credentials(tmp_path, FakeOwner())
    old = registry_file(tmp_path)
    assert old.count(COPY_A) == 1
    assert old.count(COPY_B) == 1
    state.enroll(2, C, WHO)
    new = registry_file(tmp_path)
    assert new.count(COPY_A) == 1
    assert new.count(COPY_B) == 1
    assert new.count(b'"copy-c"') == 1
    assert json.loads(new) == {"version": 3, "credentials": [A, B, C]}


def test_removal_takes_exactly_one_credential_and_copy_away(tmp_path):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    state.enroll(2, C, WHO)
    state.remove(3, "cred-b", "cred-a", WHO)
    new = registry_file(tmp_path)
    assert new.count(COPY_A) == 1
    assert new.count(b'"copy-c"') == 1
    assert COPY_B not in new
    assert json.loads(new) == {"version": 4, "credentials": [A, C]}
    assert owner.entries[-1]["event"] == "remove"
    assert owner.entries[-1]["credential_id"] == "cred-b"


def test_a_closed_object_cannot_disturb_the_object_that_holds_the_volume(tmp_path):
    owner = FakeOwner()
    old = open_state(tmp_path, owner)
    owner.down = True
    with pytest.raises(OutcomeUnknown):
        old.enroll(0, A, WHO)
    old.close()  # A is pending in the old object
    owner.down = False
    current = open_state(tmp_path, owner)  # recovery commits A
    owner.drop_answers = 1
    with pytest.raises(OutcomeUnknown):
        current.enroll(1, B, WHO)  # B is written, its reply lost, its pending.json on disk
    files = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.name != "volume.lock"}
    calls = len(owner.calls)
    with pytest.raises(RuntimeError):
        old.retry()
    with pytest.raises(RuntimeError):
        old.enroll(1, C, WHO)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.name != "volume.lock"} == files
    assert len(owner.calls) == calls
    current.close()
    reopened = open_state(tmp_path, owner)
    assert reopened.registry() == {"version": 2, "credentials": [A, B]}
    assert [e["credential_id"] for e in owner.entries] == ["cred-a", "cred-b"]


def test_close_waits_for_a_call_in_flight(tmp_path):
    owner = FakeOwner()
    state = open_state(tmp_path, owner)
    entered, release = threading.Event(), threading.Event()

    def slow_owner(entry):
        entered.set()
        release.wait()
        return owner(entry)

    state._owner = slow_owner
    enrolling = threading.Thread(target=lambda: state.enroll(0, A, WHO))
    enrolling.start()
    entered.wait()
    closing = threading.Thread(target=state.close)
    closing.start()
    closing.join(0.3)
    still_closing = closing.is_alive()  # the lock is held while the owner call runs
    release.set()  # release before asserting, so a failure can't leave a thread waiting
    enrolling.join()
    closing.join()
    assert still_closing
    assert json.loads(registry_file(tmp_path)) == {"version": 1, "credentials": [A]}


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
