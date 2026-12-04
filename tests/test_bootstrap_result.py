"""Row D7f: the installer's result question, `POST /v1/bootstrap/result` (decision 154).

The route takes the installer's identity and a body that holds the session. It answers `done`
or `pending` with `200` and `404` for a session that has ended or isn't known. Every `404` check
also reads the review's record, because a path the listener doesn't know answers `404` before
any review.
"""

import json

import pytest
from approval_service_support import CONSOLE, NOW, ok
from approval_state_support import WHO
from enroll_support import (
    INSTALLER,
    SECOND_ID,
    Enroller,
    RaisingOwner,
    credential_record,
    shown,
)
from webauthn_support import CRED_ID

ROUTE = "/v1/bootstrap/result"
NOT_FOUND = {"error": "not found"}


@pytest.fixture
def first(tmp_path):
    harness = Enroller(tmp_path, credential=None, owner=RaisingOwner())
    yield harness
    harness.close()


@pytest.fixture
def later(tmp_path):
    harness = Enroller(tmp_path, owner=RaisingOwner())
    yield harness
    harness.close()


def ask(h, session) -> tuple[int, dict]:
    return h.installer(ROUTE, {"session": session})


def answers(h, session, word: str) -> None:
    assert ask(h, session) == (200, {"result": word})


def not_found(h, session) -> None:
    before = len(h.reviews)
    assert ask(h, session) == (404, NOT_FOUND)
    assert h.reviews[before:] == [("installer", "approval-service")]  # this call was reviewed


def started(h) -> str:
    return h.bootstrap()["session"]


def bound(h) -> str:
    record = h.bootstrap()
    h.bound(record["session"], code=record["code"])
    return record["session"]


# ---- the answers on a live first enrollment ----

def test_a_confirmed_first_enrollment_answers_done(first):
    session = bound(first)
    assert first.confirm(session, shown(CRED_ID, session))[1]["result"] == "done"
    answers(first, session, "done")


def test_a_new_record_answers_pending(first):
    answers(first, started(first), "pending")


def test_a_registered_record_answers_pending(first):
    record = first.bootstrap()
    assert first.register(record["session"], code=record["code"])
    answers(first, record["session"], "pending")


def test_a_bound_record_answers_pending(first):
    answers(first, bound(first), "pending")


def test_a_committing_record_with_an_owner_that_does_not_answer_answers_pending(first):
    session = bound(first)
    first.owner.fail = ConnectionError("the owner isn't running")
    assert first.confirm(session, shown(CRED_ID, session))[1] == {"result": "unknown"}
    answers(first, session, "pending")


def test_a_committing_record_whose_credential_the_registry_holds_answers_done(first):
    session = bound(first)
    first.owner.fail = ConnectionError("the owner isn't running")
    first.confirm(session, shown(CRED_ID, session))
    answers(first, session, "pending")
    first.owner.fail = None
    assert first.service.state.retry() is not None  # the entry resolves; no confirm runs
    assert first.table().named(session) is not None  # the record is still live
    answers(first, session, "done")


def test_asking_changes_nothing_so_a_confirm_after_a_question_still_succeeds(first):
    session = bound(first)
    answers(first, session, "pending")
    assert first.confirm(session, shown(CRED_ID, session))[1]["result"] == "done"


def test_the_answer_holds_the_one_key_result(first):
    status, answer = ask(first, started(first))
    assert (status, list(answer)) == (200, ["result"])


# ---- the answers that are 404 ----

def test_an_unknown_session_gets_404(first):
    started(first)
    not_found(first, "A" * 22)


def test_a_burned_record_gets_404(first):
    session = started(first)
    for _ in range(10):
        first.offer_raw(session, "register", code="WRONGCOD")
    assert first.table().named(session) is None
    not_found(first, session)


def test_an_expired_record_gets_404(first):
    session = bound(first)
    first.clock.now = NOW + 600
    not_found(first, session)


def test_a_retained_entry_after_the_original_expiry_gets_404(first):
    session = bound(first)
    first.confirm(session, shown(CRED_ID, session))
    first.clock.now = NOW + 600
    not_found(first, session)


def test_a_retained_entry_whose_credential_left_the_registry_gets_404(first):
    session = bound(first)
    first.confirm(session, shown(CRED_ID, session))
    answers(first, session, "done")
    first.service.state.enroll(1, credential_record(SECOND_ID, "copy-of-b"), WHO)
    assert ok(first.removal(first.later("remove"), CRED_ID, SECOND_ID))["result"] == "done"
    not_found(first, session)


@pytest.mark.parametrize("entry", ["enroll", "remove"])
def test_a_live_later_enrollment_and_a_live_removal_get_404(later, entry):
    not_found(later, later.later(entry))


# ---- the identity ----

@pytest.mark.parametrize("token, identity", [
    ("good", {"username": CONSOLE, "audiences": ["approval-service"]}),
    (None, None),
    ("wrong", {"username": INSTALLER, "audiences": ["approval-audit-owner"]}),
])
def test_the_console_no_token_and_a_wrong_audience_get_401(first, token, identity):
    first.identity = identity or first.identity
    assert first.internal("POST", ROUTE, {"session": started(first)}, token=token)[0] == 401


def test_a_review_that_does_not_answer_gets_503(first):
    session = started(first)
    first.identity = None
    assert first.internal("POST", ROUTE, {"session": session}, token="good")[0] == 503


# ---- the body ----

@pytest.mark.parametrize("body", [
    {"session": "A" * 22, "extra": 1}, {}, {"session": 7}, {"session": None}, ["A" * 22],
])
def test_a_body_that_is_not_the_session_alone_gets_400(first, body):
    assert first.installer(ROUTE, body) == (400, {"error": "bad request"})


def test_a_body_that_is_not_json_gets_400(first):
    status, raw = first.internal("POST", ROUTE, token="installer", raw="session=abc")
    assert (status, json.loads(raw)) == (400, {"error": "bad request"})
