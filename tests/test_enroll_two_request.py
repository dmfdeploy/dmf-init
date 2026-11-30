"""A later enrollment's two requests (D7a, decision 111 and case row 44).

The first request holds the approver's assertion and releases that approver's own copy with a
one-time secret. The second posts the new copy and the secret. The cases are the rows of the
work order: order, replay, another session, a changed registry version, the secret's rules and
two simultaneous second requests.
"""

import threading

import pytest
from approval_service_support import CREDENTIAL, REFUSAL, ok
from approval_state_support import WHO
from enroll_support import (
    COPY,
    SECOND_ID,
    THIRD_ID,
    Enroller,
    RaisingOwner,
    assertion_for,
    credential_record,
)
from webauthn_support import APPROVER_ID, CRED_ID, b64url


@pytest.fixture
def h(tmp_path):
    harness = Enroller(tmp_path, owner=RaisingOwner())
    yield harness
    harness.close()


def released(h, signer: bytes = APPROVER_ID):
    """A bound later enrollment with the first request done. Returns session, begun, answer."""
    session = h.later()
    h.bound(session)
    begun = h.offer(session, "enroll-approve")
    return session, begun, ok(h.release(session, begun, signer))


def second(session_id, begun, answer, /, **change):
    return {"session": session_id, "step": "enroll-approve", "copy": COPY,
            "registry_version": begun["message"]["registry_version"],
            "secret": answer["secret"], **change}


def test_the_two_requests_in_order_add_one_copy(h):  # row 1
    session, begun, answer = released(h)
    assert answer["result"] == "released" and set(answer) == {"result", "copy", "secret"}
    assert answer["copy"] == CREDENTIAL["copy"]
    assert ok(h.post("/v1/enroll/finish", second(session, begun, answer)))["result"] == "done"
    assert len(h.enrolled_ids()) == 2 and len(h.enroll_entries()) == 2


def test_the_answer_holds_the_copy_of_the_signing_credential_only(h):
    h.service.state.enroll(1, credential_record(SECOND_ID, "copy-of-b"), WHO)
    session = h.later()
    h.bound(session)
    begun = h.offer(session, "enroll-approve")
    assert ok(h.release(session, begun, SECOND_ID))["copy"] == "copy-of-b"


def test_the_second_request_first_is_refused_and_the_first_still_works(h):  # row 2
    session = h.later()
    h.bound(session)
    begun = h.offer(session, "enroll-approve")
    early = {"session": session, "step": "enroll-approve", "copy": COPY, "registry_version": 1,
             "secret": b64url(bytes(32))}
    assert h.post("/v1/enroll/finish", early) == REFUSAL
    assert ok(h.release(session, begun))["result"] == "released"
    assert h.registry()["version"] == 1


def test_a_replay_of_the_first_request_is_refused(h):  # row 3 and 11
    session, begun, _ = released(h)
    assert h.release(session, begun) == REFUSAL
    assert h.offer_raw(session, "enroll-approve") == REFUSAL  # no way to ask again


def test_a_replay_of_the_second_request_is_refused(h):  # row 4
    session, begun, answer = released(h)
    body = second(session, begun, answer)
    assert ok(h.post("/v1/enroll/finish", body))["result"] == "done"
    assert h.post("/v1/enroll/finish", body) == REFUSAL
    assert len(h.enroll_entries()) == 2


def test_the_first_request_with_a_copy_or_the_second_with_a_response_is_refused(h):  # 16, 17
    session = h.later()
    h.bound(session)
    begun = h.offer(session, "enroll-approve")
    assert h.release(session, begun, copy=COPY, registry_version=1) == REFUSAL
    answer = ok(h.release(session, begun))
    body = second(session, begun, answer, response=assertion_for(begun, APPROVER_ID))
    assert h.post("/v1/enroll/finish", body) == REFUSAL


def test_a_second_request_of_another_session_is_refused(h):  # row 6
    one, begun_one, answer_one = released(h)
    two, begun_two, answer_two = released(h)
    mixed = second(two, begun_two, answer_two, secret=answer_one["secret"])
    assert h.post("/v1/enroll/finish", mixed) == REFUSAL
    unknown = second(one, begun_one, answer_one, session=b64url(bytes(16)))
    assert h.post("/v1/enroll/finish", unknown) == REFUSAL
    assert len(h.enrolled_ids()) == 1


def test_a_registry_change_between_the_requests_refuses_the_second(h):  # row 7 and 9
    session, begun, answer = released(h)
    h.service.state.enroll(1, credential_record(SECOND_ID), WHO)
    assert h.post("/v1/enroll/finish", second(session, begun, answer)) == REFUSAL
    assert h.registry()["version"] == 2 and len(h.enrolled_ids()) == 2


def test_an_approver_without_a_stored_copy_ends_the_session(tmp_path):  # row 15
    h = Enroller(tmp_path, credential={**CREDENTIAL, "copy": ""})
    try:
        session = h.later()
        h.bound(session)
        begun = h.offer(session, "enroll-approve")
        assert h.release(session, begun) == REFUSAL
        assert h.offer_raw(session, "enroll-approve") == REFUSAL
    finally:
        h.close()


def test_the_retry_after_an_unknown_outcome_has_the_second_shape(h):  # row 10
    session, begun, answer = released(h)
    body = second(session, begun, answer)
    h.owner.fail = ConnectionError("the owner isn't running")
    assert ok(h.post("/v1/enroll/finish", body)) == {"result": "unknown"}
    assert h.release(session, begun) == REFUSAL  # the first shape is not a retry
    h.owner.fail = None
    assert ok(h.post("/v1/enroll/finish", body))["result"] == "done"
    assert len(h.enroll_entries()) == 2


@pytest.mark.parametrize("change", [
    {"secret": b64url(bytes(32))},  # a wrong secret
    {"secret": "not base64 !"},
    {"secret": ""},
])
def test_a_wrong_secret_is_refused_and_the_real_device_still_succeeds(h, change):  # race
    session, begun, answer = released(h)
    assert h.post("/v1/enroll/finish", second(session, begun, answer, **change)) == REFUSAL
    assert len(h.enrolled_ids()) == 1 and h.registry()["version"] == 1
    assert ok(h.post("/v1/enroll/finish", second(session, begun, answer)))["result"] == "done"


def test_a_missing_secret_is_refused(h):  # race
    session, begun, answer = released(h)
    body = second(session, begun, answer)
    del body["secret"]
    assert h.post("/v1/enroll/finish", body) == REFUSAL
    assert len(h.enrolled_ids()) == 1
    assert ok(h.post("/v1/enroll/finish", second(session, begun, answer)))["result"] == "done"


def test_a_spent_secret_is_refused_even_with_a_valid_request(h):  # once
    session, begun, answer = released(h)
    assert h.post("/v1/enroll/finish", second(session, begun, answer, copy="x")) == REFUSAL
    assert h.post("/v1/enroll/finish", second(session, begun, answer)) == REFUSAL
    assert len(h.enrolled_ids()) == 1


def test_two_second_requests_at_once_commit_exactly_one(h):  # once, concurrent
    session, begun, answer = released(h)
    body = second(session, begun, answer)
    results, gate = [], threading.Barrier(2)

    def send():
        gate.wait()
        results.append(h.post("/v1/enroll/finish", body))

    threads = [threading.Thread(target=send) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r == REFUSAL for r in results) == [False, True]
    assert len(h.enrolled_ids()) == 2 and len(h.enroll_entries()) == 2


WRONG = b64url(bytes(32))
FINISH = "/v1/enroll/finish"


def test_a_retry_of_a_written_transaction_needs_the_secret(h):  # retry, written
    session, begun, answer = released(h)
    body = second(session, begun, answer)
    h.owner.fail = ConnectionError("the owner isn't running")
    assert ok(h.post(FINISH, body)) == {"result": "unknown"}
    h.owner.fail = None
    for change in ({"secret": WRONG}, {"secret": ""}):
        assert h.post(FINISH, {**body, **change}) == REFUSAL
    assert len(h.enrolled_ids()) == 1 and len(h.enroll_entries()) == 1
    assert ok(h.post(FINISH, body))["result"] == "done"
    assert len(h.enrolled_ids()) == 2 and len(h.enroll_entries()) == 2


def test_a_retry_queued_behind_another_entry_needs_the_secret(tmp_path):  # retry, queued
    h = Enroller(tmp_path, owner=RaisingOwner())
    try:
        h.service.state.enroll(1, credential_record(SECOND_ID), WHO)
        h.service.state.enroll(2, credential_record(THIRD_ID), WHO)
        other = h.later("remove")
        begun_other = h.offer(other, "remove-approve", credential=b64url(THIRD_ID))
        removal = {"session": other, "step": "remove-approve",
                   "response": assertion_for(begun_other, APPROVER_ID)}
        session, begun, answer = released(h)
        body = second(session, begun, answer)
        h.owner.fail = ConnectionError("the owner isn't running")
        assert ok(h.post(FINISH, removal)) == {"result": "unknown"}
        assert ok(h.post(FINISH, body)) == {"result": "unknown"}  # waits behind the removal
        h.owner.fail = None
        sent, written = len(h.owner.calls), len(h.owner.entries)
        version = h.registry()["version"]
        assert h.post(FINISH, {**body, "secret": WRONG}) == REFUSAL
        assert len(h.owner.calls) == sent and len(h.owner.entries) == written  # nothing started
        assert h.registry()["version"] == version
        real = h.owner.append
        h.owner.append = lambda entry: ({"result": "refused"} if entry["event"] == "remove"
                                        else real(entry))
        assert ok(h.post(FINISH, body))["result"] == "done"
        assert b64url(CRED_ID) in h.enrolled_ids()
    finally:
        h.close()


def test_the_second_request_after_expiry_is_refused(h):  # row 44, expiry
    session, begun, answer = released(h)
    h.clock.now += 600
    assert h.post(FINISH, second(session, begun, answer)) == REFUSAL
    assert h.registry()["version"] == 1 and len(h.enrolled_ids()) == 1
    assert len(h.enroll_entries()) == 1


def test_the_evidence_is_the_same_between_the_two_requests(h):  # reviewer: G3, later enrollment
    session = h.later()
    h.bound(session)
    before = h.credential_route(session)
    assert ok(before)["credential_id"]
    begun = h.offer(session, "enroll-approve")
    answer = ok(h.release(session, begun))
    between = h.credential_route(session)
    assert between == before  # the same bytes, in stage `released`
    assert answer["copy"].encode() not in between and answer["secret"].encode() not in between
    assert set(ok(between)) == set(ok(before))
    body = {"session": session, "step": "enroll-approve", "copy": COPY,
            "registry_version": begun["message"]["registry_version"], "secret": answer["secret"]}
    assert ok(h.post(FINISH, body))["result"] == "done"
    assert len(h.enrolled_ids()) == 2
