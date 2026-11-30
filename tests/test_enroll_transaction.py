"""The transaction of G1 as the service runs it for an enrollment and a removal (D7).

Case 39 (an owner that can't write), case 40 (a crash at each journal boundary), and the two
races: two simultaneous enrollments and two simultaneous removals. A crash stops the process
with `Crash`, a `BaseException`, so no handler of the service sees it. A restart opens a new
service on the same state directory and the same record.
"""

import json
import os
import threading

import pytest
from approval_service_support import CREDENTIAL, REFUSAL, ok
from approval_state_support import WHO, Crash
from enroll_support import (
    COPY,
    SECOND_ID,
    Enroller,
    RaisingOwner,
    assertion_for,
    credential_record,
    http_error,
)
from webauthn_support import APPROVER_ID, CRED_ID, b64url

from dmf_init.approval import state as state_module
from dmf_init.approval.state import PENDING
from dmf_init.approval.state_io import RecoveryPending

A, B = b64url(APPROVER_ID), b64url(SECOND_ID)


def approving(h, raw_id=CRED_ID):
    """A later enrollment of `raw_id`, bound and begun. Returns the session and what to send."""
    session = h.later()
    h.bound(session, raw_id)
    begun = h.offer(session, "enroll-approve")
    return session, {"session": session, "step": "enroll-approve", "copy": COPY,
                     "response": assertion_for(begun, APPROVER_ID),
                     "registry_version": begun["message"]["registry_version"]}


def restart(h, tmp_path, name="again"):
    """Stop the process, and start a new service on the same state directory and record."""
    state_dir, owner = h.service.state._dir, h.owner
    h.close()
    return Enroller(tmp_path / name, credential=None, state_dir=state_dir, owner=owner)


def new_entries(h):
    return [e for e in h.owner.entries if e["credential_id"] == b64url(CRED_ID)]


# ---- case 39: an owner that can't write ----

@pytest.mark.parametrize("fail", [
    ConnectionError("the owner isn't running"), TimeoutError("no answer in 10 seconds"),
    http_error(401), http_error(503), ValueError("the record doesn't verify")],
    ids=["down", "timeout", "401", "503", "broken"])
def test_an_owner_that_cant_write_leaves_the_registry_unchanged(tmp_path, fail):  # case 39
    h = Enroller(tmp_path, owner=RaisingOwner())
    first, request = approving(h)
    second, other = approving(h, SECOND_ID)
    h.owner.fail = fail
    answer = h.post("/v1/enroll/finish", request)
    assert ok(answer) == {"result": "unknown"}  # it hasn't completed
    assert h.registry()["version"] == 1 and h.enrolled_ids() == [A]
    assert (h.service.state._dir / PENDING).exists()
    sent = len(h.owner.calls)
    assert ok(h.post("/v1/enroll/finish", other)) == {"result": "unknown"}
    assert len(h.owner.calls) == sent + 1  # the pending entry is sent again, and only it
    assert h.owner.calls[-1]["request_id"] == h.owner.calls[-2]["request_id"]
    h.owner.fail = None
    assert ok(h.post("/v1/enroll/finish", request))["result"] == "done"
    assert h.registry()["version"] == 2 and len(new_entries(h)) == 1
    assert h.post("/v1/enroll/finish", other) == REFUSAL  # it was made against version 1
    assert h.registry()["version"] == 2 and h.enrolled_ids() == [A, b64url(CRED_ID)]
    h.close()


def test_a_refusal_from_the_owner_refuses_the_enrollment_and_changes_nothing(tmp_path):
    h = Enroller(tmp_path)
    session, request = approving(h)
    h.owner.append = lambda entry: {"result": "refused"}
    assert h.post("/v1/enroll/finish", request) == REFUSAL
    assert h.registry()["version"] == 1 and not (h.service.state._dir / PENDING).exists()
    h.close()


# ---- case 40: a crash at each journal boundary ----

def finish_in_process(h, request):
    return h.service.public.enrollment.finish(request["session"], request)


def test_a_crash_before_pending_is_renamed_changes_nothing(tmp_path, monkeypatch):  # case 40
    h = Enroller(tmp_path)
    session, request = approving(h)
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda s, d: (_ for _ in ()).throw(Crash)
                        if os.path.basename(d) == PENDING else real(s, d))
    with pytest.raises(Crash):
        finish_in_process(h, request)
    monkeypatch.undo()
    assert (h.service.state._dir / (PENDING + ".tmp")).exists()  # the half-written file
    h = restart(h, tmp_path)
    assert not (h.service.state._dir / (PENDING + ".tmp")).exists()  # removed at start
    assert h.registry()["version"] == 1 and not (h.service.state._dir / PENDING).exists()
    assert not new_entries(h) and h.post("/v1/enroll/finish", request) == REFUSAL
    h.close()


def test_a_crash_after_pending_and_before_the_send_is_sent_at_restart(tmp_path):  # case 40
    h = Enroller(tmp_path, owner=RaisingOwner())
    session, request = approving(h)
    h.owner.fail = Crash()
    with pytest.raises(Crash):
        finish_in_process(h, request)
    assert (h.service.state._dir / PENDING).exists() and not new_entries(h)
    h.owner.fail = None
    h = restart(h, tmp_path)
    assert h.registry()["version"] == 2 and len(new_entries(h)) == 1
    assert not (h.service.state._dir / PENDING).exists()
    h.close()


def test_a_crash_after_written_and_before_the_rename_renames_at_restart(tmp_path):  # case 40
    h = Enroller(tmp_path)
    session, request = approving(h)
    h.owner.crash_after_write = True
    with pytest.raises(Crash):
        finish_in_process(h, request)
    assert h.registry()["version"] == 1 and len(new_entries(h)) == 1  # written, not renamed
    seq = new_entries(h)[0]["seq"]
    h = restart(h, tmp_path)
    assert h.registry()["version"] == 2 and len(new_entries(h)) == 1  # one entry, not two
    assert new_entries(h)[0]["seq"] == seq
    h.close()


def test_a_crash_after_the_rename_and_before_pending_is_removed(tmp_path, monkeypatch):  # case 40
    h = Enroller(tmp_path)
    session, request = approving(h)
    real = state_module.remove_file
    monkeypatch.setattr(state_module, "remove_file", lambda d, name: (_ for _ in ()).throw(Crash)
                        if name == PENDING else real(d, name))
    with pytest.raises(Crash):
        finish_in_process(h, request)
    monkeypatch.undo()
    state_dir = h.service.state._dir
    assert (state_dir / PENDING).exists()
    assert json.loads((state_dir / "registry.json").read_text())["version"] == 2
    h = restart(h, tmp_path)
    assert not (state_dir / PENDING).exists() and h.registry()["version"] == 2
    assert len(new_entries(h)) == 1
    h.close()


def test_the_service_doesnt_serve_until_the_owner_answers_the_pending_entry(tmp_path):  # case 40
    h = Enroller(tmp_path, owner=RaisingOwner())
    session, request = approving(h)
    h.owner.fail = Crash()
    with pytest.raises(Crash):
        finish_in_process(h, request)
    state_dir, owner = h.service.state._dir, h.owner
    h.close()
    owner.fail = ConnectionError("the owner isn't running")
    with pytest.raises(RecoveryPending):  # no listener opened, so nothing could be asked
        Enroller(tmp_path / "again", credential=None, state_dir=state_dir, owner=owner)
    owner.fail = None
    again = Enroller(tmp_path / "later", credential=None, state_dir=state_dir, owner=owner)
    assert again.registry()["version"] == 2 and len(new_entries(again)) == 1
    again.close()


def test_a_session_of_an_earlier_start_is_unknown_after_a_restart(tmp_path):  # case 3
    h = Enroller(tmp_path)
    session = h.later()
    h = restart(h, tmp_path)
    assert h.offer_raw(session, "register") == REFUSAL
    h.close()


# ---- the races ----

def together(*calls):
    barrier = threading.Barrier(len(calls))
    results = [None] * len(calls)

    def run(i, call):
        barrier.wait()
        results[i] = call()

    threads = [threading.Thread(target=run, args=(i, c)) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def test_two_simultaneous_enrollments_commit_one_and_refuse_the_other(tmp_path):  # G1
    h = Enroller(tmp_path)
    first, one = approving(h)
    second, two = approving(h, SECOND_ID)
    existing = dict(CREDENTIAL)  # the fixture's whole record, copy included, before the race
    assert h.registry()["credentials"] == [existing]
    results = together(lambda: h.post("/v1/enroll/finish", one),
                       lambda: h.post("/v1/enroll/finish", two))
    assert sorted(r == REFUSAL for r in results) == [False, True]
    assert h.registry()["version"] == 2 and len(h.enrolled_ids()) == 2
    assert len(h.enroll_entries()) == 2  # the setup's and exactly one more
    assert json.dumps(h.registry()["credentials"][0]) == json.dumps(existing)  # byte for byte
    h.close()


def test_two_simultaneous_removals_commit_one_and_leave_one_credential(tmp_path):  # G1, case 22
    h = Enroller(tmp_path)
    h.service.state.enroll(1, credential_record(SECOND_ID), WHO)
    one, two = h.later("remove"), h.later("remove")
    first = h.offer(one, "remove-approve", credential=A)
    second = h.offer(two, "remove-approve", credential=B)
    results = together(
        lambda: h.finish_raw(one, "remove-approve", assertion_for(first, SECOND_ID)),
        lambda: h.finish_raw(two, "remove-approve", assertion_for(second, APPROVER_ID)))
    assert sorted(r == REFUSAL for r in results) == [False, True]
    assert len(h.enrolled_ids()) == 1 and h.registry()["version"] == 3
    assert [e["event"] for e in h.owner.entries].count("remove") == 1
    h.close()
