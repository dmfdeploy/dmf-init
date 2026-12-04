"""Row D7g: `POST /v1/capabilities` says whether a first approval passkey exists.

The answer's `first_passkey` is `none`, `pending` or `enrolled`. A pending audit entry is sent to
the owner once for each call, through the committer. Each test counts the owner's calls:
`h.owner.calls` holds one item for each entry sent.
"""

import json

import pytest
from approval_service_support import REFUSAL, ok
from approval_state_support import WHO
from enroll_support import (
    APPROVER,
    INSTALLER,
    SECOND_ID,
    Enroller,
    RaisingOwner,
    assertion_for,
    credential_record,
    shown,
)
from webauthn_support import APPROVER_ID, CRED_ID, b64url

from dmf_init.approval.state import PENDING
from dmf_init.approval.state_io import OutcomeUnknown

ROUTE = "/v1/capabilities"
APPROVER_TEXT, SECOND_TEXT = b64url(APPROVER_ID), b64url(SECOND_ID)
NO_ANSWER = ConnectionError("the owner isn't running")
BAD_ENTRY = {"id": "!!", "public_key": "!!", "counter": 0, "copy": "copy-of-a-bad-entry"}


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


@pytest.fixture
def removal(tmp_path):
    harness = Enroller(tmp_path, owner=RaisingOwner())
    harness.service.state.enroll(1, credential_record(SECOND_ID, "copy-of-b"), WHO)
    yield harness
    harness.close()


def refuse(h) -> None:
    h.owner.fail = None
    h.owner.append = lambda entry: {"result": "refused"}


def report(h, token="installer", body=None, raw=None) -> tuple[int, dict, int]:
    """The installer's call: the status, the parsed answer and the owner calls it made."""
    before = len(h.owner.calls)
    status, text = h.internal("POST", ROUTE, {} if body is None else body, token=token, raw=raw)
    return status, json.loads(text), len(h.owner.calls) - before


def field(h) -> tuple[str, int]:
    """The `first_passkey` of a call that gets 200, and the owner calls that call made."""
    status, answer, calls = report(h)
    assert status == 200, answer
    return answer["first_passkey"], calls


def pending_file(h) -> bool:
    return (h.service.state._dir / PENDING).exists()


def first_pending(h) -> str:
    """A first enrollment whose confirmation got no answer from the owner. Returns the session."""
    record = h.bootstrap()
    session = record["session"]
    h.bound(session, code=record["code"])
    h.owner.fail = NO_ANSWER
    assert h.confirm(session, shown(CRED_ID, session)) == (202, {"result": "unknown"})
    assert pending_file(h) and h.registry()["version"] == 0
    return session


def confirm_again(h, session) -> tuple[int, dict]:
    return h.confirm(session, shown(CRED_ID, session))


def later_pending(h) -> dict:
    """A later enrollment whose commit got no answer. Returns its second request."""
    session = h.later()
    h.bound(session)
    request = h.second_request(session)
    h.owner.fail = NO_ANSWER
    assert ok(h.post("/v1/enroll/finish", request)) == {"result": "unknown"}
    assert pending_file(h)
    return request


def removal_pending(h) -> tuple[str, dict]:
    """A removal whose commit got no answer. Returns the session and the page's assertion."""
    session = h.later("remove")
    begun = h.begin_removal(session, APPROVER_TEXT)
    response = assertion_for(begun, SECOND_ID)
    h.owner.fail = NO_ANSWER
    assert ok(h.finish_raw(session, "remove-approve", response)) == {"result": "unknown"}
    assert pending_file(h)
    return session, response


# ---- nothing pending: no owner call ----

def test_an_empty_registry_with_nothing_pending_reports_none_and_makes_no_owner_call(first):
    assert field(first) == ("none", 0)
    assert first.registry() == {"version": 0, "credentials": []}


def test_a_live_first_enrollment_record_reports_none_with_no_owner_call_before_and_after_bind(
    first,
):
    record = first.bootstrap()
    assert field(first) == ("none", 0)
    first.bound(record["session"], code=record["code"])
    assert field(first) == ("none", 0)
    assert first.owner.calls == []


# ---- a pending first enrollment: one resend, then the waiting session's confirm ----

def test_a_pending_first_enrollment_that_the_owner_writes_reports_enrolled_with_one_owner_call(
    first,
):
    session = first_pending(first)
    first.owner.fail = None
    assert field(first) == ("enrolled", 1)
    assert first.enrolled_ids() == [b64url(CRED_ID)] and not pending_file(first)
    assert confirm_again(first, session) == (200, {"result": "done", "registry_version": 1})
    assert len(first.owner.calls) == 2  # the confirm's own send, and the report's


def test_a_pending_first_enrollment_that_the_owner_refuses_reports_none_with_one_owner_call(
    first,
):
    first_pending(first)
    refuse(first)
    assert field(first) == ("none", 1)
    assert first.registry() == {"version": 0, "credentials": []} and not pending_file(first)
    assert len(first.owner.calls) == 2


def test_the_waiting_confirm_gets_409_after_a_report_that_recorded_the_owners_refusal(first):
    session = first_pending(first)
    refuse(first)
    assert field(first) == ("none", 1)
    sent = len(first.owner.calls)
    assert confirm_again(first, session) == (409, {"error": "refused"})
    assert len(first.owner.calls) == sent  # the refusal is recorded, so nothing is sent
    assert first.registry() == {"version": 0, "credentials": []}


def test_a_pending_first_enrollment_with_no_owner_answer_reports_pending_with_one_owner_call(
    first,
):
    first_pending(first)
    assert field(first) == ("pending", 1)
    assert first.registry() == {"version": 0, "credentials": []} and pending_file(first)


def test_the_waiting_confirm_after_an_unanswered_report_sends_again_and_the_answer_decides(first):
    session = first_pending(first)
    assert field(first) == ("pending", 1)
    sent = len(first.owner.calls)
    assert confirm_again(first, session) == (202, {"result": "unknown"})
    assert len(first.owner.calls) == sent + 1
    first.owner.fail = None
    assert confirm_again(first, session) == (200, {"result": "done", "registry_version": 1})
    assert first.enrolled_ids() == [b64url(CRED_ID)]


# ---- the same call twice ----

def test_two_reports_with_no_owner_answer_each_make_one_owner_call(first):
    first_pending(first)
    assert field(first) == ("pending", 1)
    assert field(first) == ("pending", 1)
    assert len(first.owner.calls) == 3  # the confirm's own send, and one for each report


def test_a_second_report_after_the_owner_wrote_the_entry_makes_no_owner_call(first):
    first_pending(first)
    first.owner.fail = None
    assert field(first) == ("enrolled", 1)
    assert field(first) == ("enrolled", 0)


def test_a_second_report_after_the_owner_refused_the_entry_makes_no_owner_call(first):
    first_pending(first)
    refuse(first)
    assert field(first) == ("none", 1)
    assert field(first) == ("none", 0)


# ---- a later enrollment or a removal pending while a passkey is enrolled ----

@pytest.mark.parametrize("owner_answer", ["written", "refused", "nothing"])
def test_a_pending_later_enrollment_reports_enrolled_and_makes_one_owner_call(later, owner_answer):
    later_pending(later)
    if owner_answer == "written":
        later.owner.fail = None
    elif owner_answer == "refused":
        refuse(later)
    assert field(later) == ("enrolled", 1)
    assert later.enrolled_ids().count(APPROVER_TEXT) == 1
    assert pending_file(later) == (owner_answer == "nothing")


def test_a_report_that_resolved_a_later_enrollment_records_done_on_the_waiting_session(later):
    request = later_pending(later)
    later.owner.fail = None
    assert field(later) == ("enrolled", 1)
    sent = len(later.owner.calls)
    assert ok(later.post("/v1/enroll/finish", request)) == {
        "result": "done", "registry_version": 2}
    assert len(later.owner.calls) == sent
    assert later.enrolled_ids() == [APPROVER_TEXT, b64url(CRED_ID)]


def test_a_report_that_resolved_a_later_enrollment_records_the_refusal_on_the_waiting_session(
    later,
):
    request = later_pending(later)
    refuse(later)
    assert field(later) == ("enrolled", 1)
    sent = len(later.owner.calls)
    assert later.post("/v1/enroll/finish", request) == REFUSAL
    assert len(later.owner.calls) == sent
    assert later.enrolled_ids() == [APPROVER_TEXT]


@pytest.mark.parametrize("owner_answer", ["written", "refused", "nothing"])
def test_a_pending_removal_reports_enrolled_and_makes_one_owner_call(removal, owner_answer):
    removal_pending(removal)
    if owner_answer == "written":
        removal.owner.fail = None
    elif owner_answer == "refused":
        refuse(removal)
    assert field(removal) == ("enrolled", 1)
    assert pending_file(removal) == (owner_answer == "nothing")
    expected = [SECOND_TEXT] if owner_answer == "written" else [APPROVER_TEXT, SECOND_TEXT]
    assert removal.enrolled_ids() == expected


def test_a_report_that_resolved_a_removal_records_the_refusal_on_the_waiting_session(removal):
    session, response = removal_pending(removal)
    refuse(removal)
    assert field(removal) == ("enrolled", 1)
    sent = len(removal.owner.calls)
    assert removal.finish_raw(session, "remove-approve", response) == REFUSAL
    assert len(removal.owner.calls) == sent
    assert removal.enrolled_ids() == [APPROVER_TEXT, SECOND_TEXT]


# ---- an enrolled passkey: no owner call ----

def test_a_finished_first_enrollment_reports_enrolled_inside_and_after_ten_minutes_with_no_call(
    first,
):
    record = first.bootstrap()
    first.bound(record["session"], code=record["code"])
    assert first.confirm(record["session"], shown(CRED_ID, record["session"]))[0] == 200
    sent = len(first.owner.calls)
    assert field(first) == ("enrolled", 0)
    first.clock.now += 601
    assert field(first) == ("enrolled", 0)
    assert len(first.owner.calls) == sent


def test_a_passkey_from_an_earlier_run_reports_enrolled_with_no_owner_call(first, tmp_path):
    record = first.bootstrap()
    first.bound(record["session"], code=record["code"])
    assert first.confirm(record["session"], shown(CRED_ID, record["session"]))[0] == 200
    state_dir, owner = first.service.state._dir, first.owner
    first.close()
    again = Enroller(tmp_path / "again", credential=None, state_dir=state_dir, owner=owner)
    try:
        sent = len(owner.calls)
        assert field(again) == ("enrolled", 0)
        assert len(owner.calls) == sent
    finally:
        again.close()


# ---- a registry that the verifier's view refuses ----

def test_a_registry_that_the_view_refuses_gets_409_with_no_field_and_no_owner_call(first):
    first.service.state.enroll(0, BAD_ENTRY, WHO)
    status, answer, calls = report(first)
    assert (status, answer, calls) == (409, {"error": "refused"}, 0)


def test_a_registry_that_the_view_refuses_still_sends_a_pending_entry_once_before_the_409(later):
    later.service.state.enroll(1, BAD_ENTRY, WHO)
    later.owner.fail = NO_ANSWER
    with pytest.raises(OutcomeUnknown):
        later.service.state.enroll(2, credential_record(SECOND_ID), WHO)
    assert pending_file(later)
    later.owner.fail = None
    status, answer, calls = report(later)
    assert (status, answer, calls) == (409, {"error": "refused"}, 1)
    assert not pending_file(later)
    assert SECOND_TEXT in later.enrolled_ids()


# ---- the callers that get no field and cause no owner call ----

@pytest.mark.parametrize("case, status", [
    ("no token", 401), ("wrong identity", 401), ("console token", 401), ("wrong audience", 401),
    ("no review answer", 503), ("body with a field", 400), ("body not json", 400),
    ("body not an object", 400)])
def test_a_caller_that_fails_a_check_gets_its_status_and_no_owner_call_with_an_entry_pending(
    first, case, status
):
    first_pending(first)
    first.owner.fail = None
    token, body, raw = "good", None, None
    if case == "no token":
        token = None
    elif case == "wrong identity":
        first.identity = {"username": INSTALLER + "-other", "audiences": ["approval-service"]}
    elif case == "wrong audience":
        first.identity = {"username": INSTALLER, "audiences": ["approval-audit-owner"]}
    elif case == "no review answer":
        first.identity = None
    elif case == "body with a field":
        token, body = "installer", {"x": 1}
    elif case == "body not json":
        token, raw = "installer", "not json"
    elif case == "body not an object":
        token, raw = "installer", "[]"
    got, answer, calls = report(first, token=token, body=body, raw=raw)
    assert (got, calls) == (status, 0)
    assert "first_passkey" not in answer
    assert pending_file(first)


# ---- the answer's shape ----

def test_the_answer_holds_exactly_a_version_the_capabilities_and_first_passkey(first):
    status, answer, _ = report(first)
    assert status == 200
    assert set(answer) == {"version", "capabilities", "first_passkey"}
    assert answer["capabilities"] == ["first-enrollment"]
    assert answer["first_passkey"] in {"none", "pending", "enrolled"}


def test_an_enrolled_registry_from_the_fixture_reports_enrolled(later):
    assert later.enrolled_ids() == [APPROVER_TEXT] and APPROVER["id"] == APPROVER_TEXT
    assert field(later) == ("enrolled", 0)
