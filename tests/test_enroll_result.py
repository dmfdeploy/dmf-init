"""The result call on the server (D7c): decision 124 and its retention (decisions 135 and 136).

The call is `POST /v1/enroll/result` with exactly `session` and `credential`. Expected answers
are literal bytes written here from the plan's rule, and expiry times come from the plan's 600
seconds. A "retained" session is one that a completed enrollment left behind.
"""

import json
import logging

import pytest
from approval_service_support import ADMIN, CREDENTIAL, NOW, REFUSAL, Harness, ok
from approval_state_support import WHO, Clock
from enroll_support import (
    APPROVER,
    COPY,
    SECOND_ID,
    THIRD_ID,
    Enroller,
    RaisingOwner,
    credential_record,
    shown,
)
from webauthn_support import APPROVER_ID, CRED_ID, b64url

from dmf_init.approval.approve_flow import FlowRefused
from dmf_init.approval.sessions import SessionTable

RESULT = "/v1/enroll/result"
CRED = b64url(CRED_ID)
OTHER = "198.51.100.99"
HEAD = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n"
        b"Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n"
        b"Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; "
        b"connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'\r\n"
        b"Referrer-Policy: no-referrer\r\nConnection: close\r\n\r\n")


def answered(word: str) -> bytes:
    """The exact bytes of a `200` that holds one word under `result`, written by hand."""
    body = b'{"result": "' + word.encode() + b'"}'
    return HEAD % len(body) + body


DONE, NOT_YET = answered("done"), answered("not-yet")


def ask(h, session: str, credential: str = CRED, source: str = ADMIN, **extra) -> bytes:
    return h.post(RESULT, {"session": session, "credential": credential, **extra}, source)


def at_flow(h, session: str, request: dict) -> str:
    """The word of the `FlowRefused` that the flow raises for `request`."""
    with pytest.raises(FlowRefused) as refused:
        h.service.public.enrollment.result(session, request)
    return refused.value.code


def reasons(h) -> list[str]:
    return [a["reason"] for a in h.counter().recent()]


@pytest.fixture
def h(tmp_path):
    harness = Enroller(tmp_path, owner=RaisingOwner())
    yield harness
    harness.close()


@pytest.fixture
def first(tmp_path):
    harness = Enroller(tmp_path, credential=None, owner=RaisingOwner())
    yield harness
    harness.close()


def retained(h) -> str:
    """A later enrollment of `CRED_ID` that has committed, so its session is retained."""
    session = h.later()
    h.bound(session)
    assert ok(h.approve(session)) == {"result": "done", "registry_version": 2}
    return session


def committing(h, raw_id: bytes = CRED_ID) -> str:
    """A later enrollment whose commit has an unknown outcome: stage `committing`."""
    session = h.later()
    h.bound(session, raw_id)
    request = h.second_request(session)
    h.owner.fail = ConnectionError("the owner isn't running")
    assert ok(h.post("/v1/enroll/finish", request)) == {"result": "unknown"}
    h.owner.fail = None
    return session


def bootstrapped(h) -> tuple[str, str]:
    record = h.bootstrap()
    h.bound(record["session"], code=record["code"])
    return record["session"], record["code"]


# ---- the answers on a live session ----

def test_a_passing_result_call_on_a_bound_session_whose_credential_the_registry_lacks_is_not_yet(
    h,
):  # case 68, A2
    session = h.later()
    h.bound(session)
    assert ask(h, session) == NOT_YET
    assert h.registry()["version"] == 1  # the call changes nothing


def test_a_passing_result_call_on_a_released_session_whose_credential_the_registry_lacks_is_not_yet(
    h,
):  # case 68, A2
    session = h.later()
    h.bound(session)
    h.second_request(session)  # the first request releases the approver's copy
    assert ask(h, session) == NOT_YET


def test_a_result_call_on_a_committing_session_follows_the_registry_read_at_each_call(
    h,
):  # case 68, A3
    session = committing(h)
    assert h.enrolled_ids() == [b64url(APPROVER_ID)]
    assert ask(h, session) == NOT_YET
    other = h.later()  # a step of another session sends the open entry again
    h.bound(other)
    assert h.post("/v1/enroll/finish", h.second_request(other)) == REFUSAL
    assert CRED in h.enrolled_ids()
    assert ask(h, session) == DONE  # the registry read at this call decides
    assert h.registry()["version"] == 2


def test_the_answer_follows_a_registry_that_changes_between_two_calls_on_one_session(
    first,
):  # case 68, D1
    session, _ = bootstrapped(first)
    assert ask(first, session) == NOT_YET
    first.service.state.enroll(0, credential_record(CRED_ID), WHO)
    assert ask(first, session) == DONE  # case 33's registry check isn't applied to this call
    assert ask(first, session) == DONE


def test_a_passing_result_call_on_a_bound_first_enrollment_with_an_empty_registry_is_not_yet(
    first,
):  # case 68, D1
    session, _ = bootstrapped(first)
    assert first.registry() == {"version": 0, "credentials": []}
    assert ask(first, session) == NOT_YET


def test_a_result_call_on_a_committing_first_enrollment_with_an_empty_registry_answers_not_yet(
    first,
):  # case 68, D1
    session, _ = bootstrapped(first)
    first.owner.fail = ConnectionError("the owner isn't running")
    assert first.confirm(session, shown(CRED_ID, session))[1] == {"result": "unknown"}
    assert ask(first, session) == NOT_YET


# ---- the answers on a retained session ----

def test_a_passing_result_call_on_a_retained_session_whose_credential_the_registry_holds_is_done(
    h,
):  # case 68, A4
    session = retained(h)
    assert h.table().named(session) is None  # the session is over: no other call finds it
    assert ask(h, session) == DONE


def test_a_passing_result_call_on_a_retained_first_enrollment_is_done_and_the_code_is_refused(
    first,
):  # case 68, D2
    session, code = bootstrapped(first)
    assert first.confirm(session, shown(CRED_ID, session))[0] == 200
    assert ask(first, session) == DONE
    assert first.offer_raw(session, "register", code=code) == REFUSAL  # any other call


def test_the_same_answer_comes_from_each_of_several_calls_and_none_of_them_ends_the_session(
    h,
):  # case 68, B3
    session = h.later()
    h.bound(session)
    assert [ask(h, session) for _ in range(3)] == [NOT_YET] * 3
    assert ok(h.approve(session)) == {"result": "done", "registry_version": 2}
    assert [ask(h, session) for _ in range(3)] == [DONE] * 3


def test_two_requesters_that_name_the_same_credential_get_the_same_bytes_whatever_key_they_hold(
    h,
):  # case 68, decision 136, B1
    session = retained(h)
    answers = {ask(h, session, source=source) for source in (ADMIN, OTHER)}
    assert answers == {DONE}
    live = h.later()
    h.bound(live, SECOND_ID)
    assert {ask(h, live, b64url(SECOND_ID), source) for source in (ADMIN, OTHER)} == {NOT_YET}


def test_the_answer_holds_one_key_and_nothing_of_the_registry(h):  # case 68, decision 136
    session = retained(h)
    body = ask(h, session).partition(b"\r\n\r\n")[2]
    assert list(json.loads(body)) == ["result"]
    for text in (COPY, CREDENTIAL["copy"], b64url(APPROVER_ID), "registry_version", "2"):
        assert text.encode() not in body


# ---- the refusals ----

@pytest.mark.parametrize("stage", ["new", "registered"])
def test_a_result_call_on_a_later_enrollment_in_a_stage_before_bound_gets_the_uniform_refusal(
    h,
    stage,
):  # case 68, A1
    session = h.later()
    if stage == "registered":
        h.register(session)
    request = {"session": session, "credential": CRED}
    assert ask(h, session) == REFUSAL
    assert at_flow(h, session, request) == "state"
    assert reasons(h) == ["state"]  # counted for that session, as a live failure


def test_a_result_call_on_a_first_enrollment_before_its_credential_is_bound_is_refused(
    first,
):  # case 68, A1
    record = first.bootstrap()
    assert ask(first, record["session"]) == REFUSAL
    first.register(record["session"], code=record["code"])
    assert ask(first, record["session"]) == REFUSAL
    assert reasons(first) == ["state", "state"]


@pytest.mark.parametrize("make", ["live", "retained"])
def test_a_result_call_that_names_another_credential_gets_the_uniform_refusal(
    h,
    make,
):  # case 68, B2
    session = h.later() if make == "live" else retained(h)
    if make == "live":
        h.bound(session)
    wrong = b64url(SECOND_ID)
    assert ask(h, session, wrong) == REFUSAL
    assert at_flow(h, session, {"session": session, "credential": wrong}) == "credential"
    assert reasons(h) == ["credential"]


@pytest.mark.parametrize("request_extra", [{"step": "register"}, {"extra": 1}, {"copy": "x"}])
def test_a_result_call_with_an_extra_key_gets_the_uniform_refusal(h, request_extra):  # case 68, B2
    session = retained(h)
    assert ask(h, session, **request_extra) == REFUSAL
    body = {"session": session, "credential": CRED, **request_extra}
    assert at_flow(h, session, body) == "request"
    assert reasons(h) == ["request"]


def test_a_result_call_with_no_credential_or_one_that_is_not_base64url_gets_the_uniform_refusal(
    h,
):  # case 68, B2
    session = retained(h)
    assert h.post(RESULT, {"session": session}) == REFUSAL
    assert at_flow(h, session, {"session": session}) == "request"
    for bad in (CRED + "=", CRED_ID.hex(), 5, None, ""):
        assert h.post(RESULT, {"session": session, "credential": bad}) == REFUSAL
        assert at_flow(h, session, {"session": session, "credential": bad}) == "credential"
    assert ask(h, session) == DONE  # none of these ended the session


def test_a_result_call_that_names_the_credential_of_another_session_gets_the_uniform_refusal(
    h,
):  # case 68, C2
    mine = h.later()
    h.bound(mine)
    theirs = h.later()
    h.bound(theirs, SECOND_ID)
    other = b64url(SECOND_ID)
    assert ask(h, mine, other) == REFUSAL
    assert ask(h, theirs, CRED) == REFUSAL
    assert at_flow(h, mine, {"session": mine, "credential": other}) == "credential"
    assert ask(h, mine) == NOT_YET and ask(h, theirs, other) == NOT_YET


def test_a_result_call_on_a_live_removal_session_gets_the_uniform_refusal(h):  # case 68, C3
    session = h.later("remove")
    request = {"session": session, "credential": CRED}
    assert ask(h, session) == REFUSAL
    assert at_flow(h, session, request) == "kind"
    h.service.state.enroll(1, credential_record(SECOND_ID, "copy-of-b"), WHO)
    h.begin_removal(session, b64url(APPROVER_ID))
    assert ask(h, session, b64url(APPROVER_ID)) == REFUSAL


def test_a_removal_that_has_committed_is_not_retained_and_its_result_call_gets_the_uniform_refusal(
    h,
):  # case 68, C3
    h.service.state.enroll(1, credential_record(SECOND_ID, "copy-of-b"), WHO)
    session = h.later("remove")
    assert ok(h.removal(session, APPROVER_ID, SECOND_ID))["result"] == "done"
    assert h.table().retained(session) is None
    assert not h.table().anything_retained()
    assert h.call("GET", "/") == REFUSAL  # nothing live and nothing retained
    h.later()  # something live, so the call reaches step 4
    assert ask(h, session, b64url(APPROVER_ID)) == REFUSAL
    assert ask(h, session, b64url(SECOND_ID)) == REFUSAL
    assert reasons(h) == ["unknown-session", "unknown-session"]


def test_a_session_ended_by_a_valid_assertion_of_a_credential_with_no_copy_is_never_retained(
    tmp_path,
):  # case 68, C4 (case 7)
    bare = {k: v for k, v in APPROVER.items() if k != "copy"}
    h = Enroller(tmp_path, credential=bare)
    try:
        session = h.later()
        h.bound(session)
        assert h.approve(session) == REFUSAL  # the release finds no stored copy: case 7
        assert h.table().retained(session) is None and not h.table().anything_retained()
        assert h.call("GET", "/") == REFUSAL
        assert ask(h, h.later()) == REFUSAL  # keeps step 1 open; this session isn't bound
        assert ask(h, session) == REFUSAL
        assert reasons(h)[-1] == "unknown-session"
    finally:
        h.close()


def test_a_burned_or_expired_bootstrap_record_gets_the_uniform_refusal(first):  # case 68, D3
    burned = first.bootstrap()["session"]
    for _ in range(10):
        first.offer_raw(burned, "register", code="WRONGCOD")
    assert first.table().named(burned) is None
    assert ask(first, burned) == REFUSAL
    expired, _ = bootstrapped(first)
    assert ask(first, expired) == NOT_YET
    first.clock.now = NOW + 600
    first.bootstrap()  # something live again, so the call reaches step 4
    assert ask(first, expired) == REFUSAL
    assert reasons(first)[-1] == "unknown-session"


def test_a_removal_after_the_commit_makes_the_retained_sessions_result_call_refused_not_not_yet(
    h,
):  # case 68, A5
    session = retained(h)
    assert ask(h, session) == DONE
    remover = h.later("remove")
    assert ok(h.removal(remover, CRED_ID, APPROVER_ID))["result"] == "done"
    assert h.enrolled_ids() == [b64url(APPROVER_ID)]
    assert ask(h, session) == REFUSAL  # never `not-yet`
    assert at_flow(h, session, {"session": session, "credential": CRED}) == "credential"
    assert reasons(h) == ["credential"]  # the call through the listener; the flow call counts none


def test_a_retained_first_enrollment_whose_credential_leaves_the_registry_gets_the_refusal(
    first,
):  # case 68, A5
    session, _ = bootstrapped(first)
    first.confirm(session, shown(CRED_ID, session))
    assert ask(first, session) == DONE
    first.service.state.enroll(1, credential_record(SECOND_ID, "copy-of-b"), WHO)
    remover = first.later("remove")
    assert ok(first.removal(remover, CRED_ID, SECOND_ID))["result"] == "done"
    assert ask(first, session) == REFUSAL


# ---- expiry and the static files ----

def test_the_result_call_and_a_static_file_get_200_just_before_the_original_expiry_not_at_it(
    h,
):  # case 3, case 68, A6, E1
    session = retained(h)
    h.clock.now = NOW + 599  # the session was made at NOW; nothing extends its 600 seconds
    assert ask(h, session) == DONE
    assert h.call("GET", "/").startswith(b"HTTP/1.1 200 OK")
    assert h.call("GET", "/app.js").startswith(b"HTTP/1.1 200 OK")
    h.clock.now = NOW + 600
    assert ask(h, session) == REFUSAL
    assert h.call("GET", "/") == REFUSAL
    assert not h.table().anything_retained()


def test_a_commit_late_in_the_session_does_not_extend_the_retained_time(h):  # case 3, A6
    session = h.later()
    h.bound(session)
    request = h.second_request(session)
    h.clock.now = NOW + 590
    assert ok(h.post("/v1/enroll/finish", request))["result"] == "done"
    h.clock.now = NOW + 599
    assert ask(h, session) == DONE
    h.clock.now = NOW + 600
    assert ask(h, session) == REFUSAL


def test_a_result_call_on_an_expired_retained_id_is_a_step_4_failure_counted_as_an_unknown_session(
    h,
):  # case 3, A6
    session = retained(h)
    h.clock.now = NOW + 600
    h.later()  # keeps the listener from refusing at step 1
    before = len(reasons(h))
    assert ask(h, session) == REFUSAL
    assert reasons(h)[before:] == ["unknown-session"]


def test_static_files_get_200_while_a_session_is_retained_and_nothing_else_is_live(
    h,
):  # case 68, E1
    retained(h)
    assert not h.table().anything_live() and h.table().anything_retained()
    assert h.call("GET", "/").startswith(b"HTTP/1.1 200 OK")
    assert h.call("GET", "/missing") == REFUSAL


# ---- a restart, and nothing live or retained ----

def test_a_new_session_table_knows_no_retained_entry(h):  # case 68, A7
    session = retained(h)
    assert h.table().retained(session) is not None
    fresh = SessionTable(Clock(NOW))
    assert fresh.retained(session) is None and not fresh.anything_retained()


def test_a_second_service_over_the_same_state_volume_refuses_the_result_call_and_the_static_files(
    h,
    tmp_path,
):  # case 68, A7
    session = retained(h)
    state_dir, owner = h.service.state._dir, h.owner
    h.close()
    again = Enroller(tmp_path / "again", credential=None, state_dir=state_dir, owner=owner)
    try:
        assert again.enrolled_ids() == [b64url(APPROVER_ID), CRED]
        assert ask(again, session) == REFUSAL
        assert again.call("GET", "/") == REFUSAL
        assert again.call("GET", "/app.js") == REFUSAL
        again.later()  # a new live session shows the restart left nothing retained
        assert ask(again, session) == REFUSAL
    finally:
        again.close()


def test_with_nothing_live_or_retained_every_path_and_method_gets_the_refusal_and_counts_nothing(
    tmp_path,
):  # case 15
    h = Harness(tmp_path)
    try:
        body = json.dumps({"session": "A" * 22, "credential": CRED}).encode()
        assert h.call("POST", RESULT, body, refused_early=True) == REFUSAL
        assert h.call("GET", RESULT) == REFUSAL
        assert h.call("PUT", RESULT, body, refused_early=True) == REFUSAL
        assert h.call("GET", "/") == REFUSAL
        assert h.call("GET", "/app.js") == REFUSAL
        assert h.counter().total == 0
    finally:
        h.close()


# ---- every other call on a retained session ----

def test_every_other_call_on_a_retained_session_is_refused_and_counted_as_an_unknown_session(
    h,
):  # case 2, case 68, C1
    session = retained(h)
    before = len(reasons(h))
    calls = [
        lambda: h.offer_raw(session, "register"),
        lambda: h.offer_raw(session, "bind", pk="x"),
        lambda: h.offer_raw(session, "enroll-approve"),
        lambda: h.finish_raw(session, "enroll-approve", {}),
        lambda: h.credential_route(session),
    ]
    assert [call() for call in calls] == [REFUSAL] * len(calls)
    assert reasons(h)[before:] == ["unknown-session"] * len(calls)  # step 4, not step 5
    limits = h.service.public.limits
    assert limits.pause_left(ADMIN) > 0  # five counted failures start a pause
    assert h.post("/v1/approve/begin", {"session": session}) == REFUSAL
    assert h.post("/v1/approve/finish", {"session": session, "response": {}}) == REFUSAL
    assert len(reasons(h)) == before + 5  # the paused source's calls aren't counted
    assert ask(h, session) == DONE  # a pause never touches the result call (step 5)


def test_every_call_other_than_the_result_call_on_a_retained_first_enrollment_gets_the_refusal(
    first,
):  # case 2, case 68, C1
    session, code = bootstrapped(first)
    first.confirm(session, shown(CRED_ID, session))
    assert first.offer_raw(session, "register", code=code) == REFUSAL
    assert first.credential_route(session) == REFUSAL
    assert first.installer("/v1/bootstrap/credential", {"session": session})[0] == 404
    status, _ = first.confirm(session, shown(CRED_ID, session))
    assert status == 404
    assert ask(first, session) == DONE


def test_the_internal_listener_has_no_result_route_and_the_public_listener_has_no_create(
    h,
):  # case 16, case 68
    retained(h)
    assert h.internal("POST", RESULT, {"session": "x", "credential": CRED})[0] == 404
    assert h.post("/v1/sessions", {"entry": "x"}) == REFUSAL


# ---- the counter and the limits ----

def test_a_refused_result_call_on_a_live_or_retained_session_counts_a_fixed_word_and_no_pause(
    h,
):  # case 68, B2
    session = retained(h)
    live = h.later()
    h.bound(live, SECOND_ID)
    wrong = b64url(THIRD_ID)
    for _ in range(8):
        assert ask(h, session, wrong) == REFUSAL
        assert ask(h, live, wrong) == REFUSAL
    assert reasons(h) == ["credential"] * 16
    limits = h.service.public.limits
    assert limits.pause_left(ADMIN) == 0 and limits.tracked_sources() == []
    assert ask(h, session) == DONE and ask(h, live, b64url(SECOND_ID)) == NOT_YET


def test_a_result_call_that_gets_200_adds_nothing_to_the_counter(h):  # case 68
    session = retained(h)
    live = h.later()
    h.bound(live, SECOND_ID)
    before = h.counter().total
    assert ask(h, session) == DONE and ask(h, live, b64url(SECOND_ID)) == NOT_YET
    assert h.counter().total == before


def test_a_result_call_with_the_wrong_method_or_an_oversize_body_is_a_step_3_failure(
    h,
):  # case 68, F1
    session = retained(h)
    before = len(reasons(h))
    assert h.call("GET", RESULT) == REFUSAL
    big = json.dumps({"session": session, "credential": CRED, "pad": "x" * 17000}).encode()
    assert h.call("POST", RESULT, big, refused_early=True) == REFUSAL
    assert reasons(h)[before:] == ["method", "oversize"]


# ---- case 52: nothing of the call reaches a log or the counter ----

def test_no_credential_id_and_no_answer_word_reaches_a_log_or_the_counter_in_any_case_above(
    tmp_path,
    capfd,
    caplog,
):  # case 52
    caplog.set_level(logging.DEBUG)
    h = Enroller(tmp_path, owner=RaisingOwner())
    try:
        done = retained(h)
        live = h.later()
        h.bound(live, SECOND_ID)
        second = b64url(SECOND_ID)
        stuck = committing(h, THIRD_ID)
        third = b64url(THIRD_ID)
        wrong = b64url(bytes(range(0x60, 0x70)))
        ask(h, done)
        ask(h, live, second)
        ask(h, stuck, third)
        ask(h, done, wrong)
        ask(h, live, CRED)
        ask(h, done, step="register")
        ask(h, h.later(), second)
        h.post(RESULT, {"session": done})
        h.clock.now = NOW + 600
        h.later()
        ask(h, done)
    finally:
        h.close()
    seen = capfd.readouterr()
    logged = seen.out + seen.err + caplog.text
    counted = (tmp_path / "counter" / "attempts.jsonl").read_text()
    secrets = [CRED, second, third, wrong, CRED_ID.hex(), SECOND_ID.hex(), THIRD_ID.hex(),
               repr(CRED_ID), repr(SECOND_ID), repr(THIRD_ID), done, live, stuck]
    for secret in secrets:
        assert secret not in logged, secret[:8]
        assert secret not in counted, secret[:8]
    for word in ("not-yet", "done"):
        assert word not in logged.replace("committing", "")
        assert word not in counted
    assert counted  # the refused calls were recorded with a source and a fixed word only
