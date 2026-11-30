"""The crash table of G1 as the service sees it, and a delayed try after a restart."""

from __future__ import annotations

import json
import os
import threading

import pytest
from approval_state_support import WHO, A, B, C, Crash, FakeOwner, open_state, two_credentials

from dmf_init.approval.state import PENDING
from dmf_init.approval.state_io import OutcomeUnknown, RecoveryPending


def crash_on_replace(monkeypatch, name):
    real = os.replace

    def replace(src, dst):
        if os.path.basename(dst) == name:
            raise Crash
        return real(src, dst)

    monkeypatch.setattr(os, "replace", replace)


def crashed(call):
    with pytest.raises(Crash):
        call()


def restart(state, tmp_path, owner):
    """Stop the process (its lock goes with it) and start a new one on the same directory."""
    state.close()
    return open_state(tmp_path, owner)


def pending_file(tmp_path, start, credentials, entry=None):
    version = start + 1
    pending = {
        "request_id": f"v{start}-{'0' * 32}",
        "entry": entry
        or {
            "event": "enroll",
            "credential_id": "cred-c",
            "request_id": f"v{start}-{'0' * 32}",
            **WHO,
        },
        "start_version": start,
        "registry": {"version": version, "credentials": credentials},
    }
    (tmp_path / PENDING).write_text(json.dumps(pending))


def write_registry(tmp_path, version, credentials):
    (tmp_path / "registry.json").write_text(
        json.dumps({"version": version, "credentials": credentials})
    )


# The service's rows of the crash table.


def test_service_stops_before_pending_is_renamed(tmp_path, monkeypatch):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    crash_on_replace(monkeypatch, PENDING)
    crashed(lambda: state.enroll(2, C, WHO))
    assert (tmp_path / "pending.json.tmp").exists()
    monkeypatch.undo()
    state = restart(state, tmp_path, owner)
    assert not (tmp_path / "pending.json.tmp").exists()
    assert not (tmp_path / PENDING).exists()
    assert state.registry() == {"version": 2, "credentials": [A, B]}
    assert len(owner.entries) == 2


def test_service_stops_after_pending_and_before_the_send(tmp_path):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    sent = []

    def stop_before_owner(entry):
        sent.append(entry)
        raise Crash

    state._owner = stop_before_owner
    crashed(lambda: state.enroll(2, C, WHO))
    assert (tmp_path / PENDING).exists()
    assert len(owner.entries) == 2
    state = restart(state, tmp_path, owner)
    assert state.registry() == {"version": 3, "credentials": [A, B, C]}
    assert len(owner.entries) == 3
    assert owner.entries[2]["request_id"] == sent[0]["request_id"]
    assert not (tmp_path / PENDING).exists()


def test_service_stops_after_written_and_before_the_rename(tmp_path, monkeypatch):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    crash_on_replace(monkeypatch, "registry.json")
    crashed(lambda: state.enroll(2, C, WHO))
    monkeypatch.undo()
    assert len(owner.entries) == 3
    assert (tmp_path / PENDING).exists()
    state = restart(state, tmp_path, owner)
    assert len(owner.entries) == 3
    assert owner.calls[-1] == owner.calls[-2]
    assert state.registry() == {"version": 3, "credentials": [A, B, C]}
    assert not (tmp_path / PENDING).exists()


def test_service_stops_after_the_rename_and_before_deleting_pending(tmp_path, monkeypatch):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)

    def stop(directory, name):
        raise Crash

    monkeypatch.setattr("dmf_init.approval.state.remove_file", stop)
    crashed(lambda: state.enroll(2, C, WHO))
    monkeypatch.undo()
    assert (tmp_path / PENDING).exists()
    assert json.loads((tmp_path / "registry.json").read_bytes())["version"] == 3
    calls = len(owner.calls)
    state = restart(state, tmp_path, owner)
    assert len(owner.calls) == calls  # the entry was written; nothing is sent again
    assert not (tmp_path / PENDING).exists()
    assert state.registry() == {"version": 3, "credentials": [A, B, C]}
    assert len(owner.entries) == 3


# The owner's rows, as the service sees them: no answer, whatever the owner did.


def _owner_down(owner):
    owner.down = True


def _owner_broken(owner):
    owner.broken = True


def _owner_drops_the_answer(owner):
    owner.drop_answers = 99


def _owner_stops_after_its_write(owner):
    owner.crash_after_write = True


@pytest.mark.parametrize(
    ("fail", "entries_before_restart", "still_failing"),
    [
        (_owner_down, 0, True),
        (_owner_broken, 0, True),
        (_owner_drops_the_answer, 1, True),
        (_owner_stops_after_its_write, 1, False),
    ],
)
def test_owner_failures_end_with_one_entry_and_one_registry_change(
    tmp_path, fail, entries_before_restart, still_failing
):
    owner = FakeOwner()
    state = two_credentials(tmp_path, owner)
    fail(owner)
    try:
        state.enroll(2, C, WHO)
    except (OutcomeUnknown, Crash):
        pass
    assert len(owner.entries) == 2 + entries_before_restart
    assert state.registry()["version"] == 2
    state.close()
    if still_failing:
        with pytest.raises(RecoveryPending):  # still no answer: the state can't be used
            open_state(tmp_path, owner)
    owner.down = owner.broken = False
    owner.drop_answers = 0
    state = open_state(tmp_path, owner)
    assert len(owner.entries) == 3
    assert state.registry() == {"version": 3, "credentials": [A, B, C]}
    assert not (tmp_path / PENDING).exists()


# A delayed try after a restart.


def test_a_held_try_after_the_same_bytes_committed_and_a_restart_changes_nothing(tmp_path):
    owner = FakeOwner()
    state = open_state(tmp_path, owner)
    owner.down = True
    with pytest.raises(OutcomeUnknown):
        state.enroll(0, A, WHO)
    entry = json.loads((tmp_path / PENDING).read_bytes())["entry"]
    gate = threading.Event()
    held = {}

    def held_try():
        gate.wait()  # the network held it before the owner's lock
        held["answer"] = owner.append(entry)

    thread = threading.Thread(target=held_try)
    thread.start()
    owner.down = False
    state.retry()
    state = restart(state, tmp_path, owner)
    registry = (tmp_path / "registry.json").read_bytes()
    gate.set()
    thread.join()
    assert held["answer"]["result"] == "written"
    assert held["answer"]["seq"] == 1
    assert len(owner.entries) == 1
    assert (tmp_path / "registry.json").read_bytes() == registry
    assert state.registry() == {"version": 1, "credentials": [A]}
    assert not (tmp_path / PENDING).exists()
