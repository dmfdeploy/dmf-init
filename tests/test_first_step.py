"""The install's first approval passkey step, one test for each row of the case table
(row D11, part 2b2). Row 1, the skip, is not in this file."""

import base64
import json
import os
import threading
import time
from types import SimpleNamespace

import pytest
from approval_service_support import ok
from bootstrap_http_support import http_transport
from enroll_support import Enroller, shown
from test_unseal_key import Cluster
from webauthn_support import CRED_ID, non_canonical

from dmf_init.approval import first_step, unseal_key
from dmf_init.approval.bootstrap_client import (
    BootstrapClient,
    BootstrapRecord,
    ConfirmOutcome,
    NotAuthorized,
    Refused,
    UnknownSession,
    Unusable,
)
from dmf_init.approval.copy_seal import SealError
from dmf_init.approval.first_step import FirstCopy, run_first_step
from dmf_init.approval.unseal_key import NO_SHARE, InnerRefused, first_copy_inner
from dmf_init.main import _resume_cursor_path, make_resume_journal_fn
from dmf_init.orchestrate import (
    COMPARE_PAUSE_ID,
    SERVICE_WAIT_PAUSE_ID,
    BootstrapRun,
    TaskFailed,
    TaskStep,
    run_worker,
)

PAGE = "approve.example.test"
INNER = b"inner package stand-in"
FIRST = FirstCopy(PAGE, lambda: INNER)


def caps(first_passkey="none", names=("first-enrollment",)):
    """What the client's `capabilities` returns: the names and the field."""
    return SimpleNamespace(names=tuple(names), first_passkey=first_passkey)


CAPS = caps()
NOT_LISTED = caps(names=())
MATCH, AGAIN, CANCEL = ({"action": a} for a in ("match", "again", "cancel"))
LOST, REFUSED = Unusable("x"), Refused("x")
NO, NOT_AUTH = UnknownSession("x"), NotAuthorized("x")
DONE, UNKNOWN = ConfirmOutcome("done", 1), ConfirmOutcome("unknown")
ENROLLED_LINE = "the service reports that an approval passkey is enrolled"
SECRET_TEXT = "SESSION-FAKE-0123456789 CODE-FAKE-1"


class Clock:
    def __init__(self) -> None:
        self.now, self.slept = 1000.0, []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class Script:
    """A client whose calls answer from lists; the last item repeats. An exception is raised."""

    def __init__(self, started, evidence, **answers) -> None:
        self.answers = {"capabilities": [CAPS], "start": [started], "credential": [evidence],
                        "confirm": [DONE], "result": ["done"], **answers}
        self.calls = []

    def _call(self, name, *args):
        self.calls.append((name, args))
        item = self.answers[name].pop(0) if len(self.answers[name]) > 1 else self.answers[name][0]
        if isinstance(item, Exception):
            raise item
        return item

    def names(self):
        return [name for name, _ in self.calls]

    capabilities = lambda self: self._call("capabilities")  # noqa: E731
    start = lambda self: self._call("start")  # noqa: E731
    credential = lambda self, *a: self._call("credential", *a)  # noqa: E731
    confirm = lambda self, *a: self._call("confirm", *a)  # noqa: E731
    result = lambda self, *a: self._call("result", *a)  # noqa: E731


class FakeRun:
    """What the step needs of the engine. Each pause takes its answer from the list."""

    def __init__(self, *answers) -> None:
        self.answers, self.pauses, self.secrets, self.task_data = list(answers), [], [], None
        self.events = []

    def emit(self, event):
        self.events.append(event)

    def add_secret(self, value):
        self.secrets.append((value, len(self.pauses)))

    def pause(self, pause_id, title, payload, timeout=None):
        shown_now = self.task_data.view() if self.task_data else None
        self.pauses.append((pause_id, payload, timeout, shown_now))
        return self.answers.pop(0)


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
    h = Enroller(tmp_path_factory.mktemp("service"), credential=None)
    first = h.bootstrap()
    h.bound(first["session"], code=first["code"])
    record = BootstrapRecord(first["session"], 0, first["code"])
    yield record, ok(h.credential_route(first["session"]))
    h.close()


def ending(client, run, clock=None):
    clock = clock or Clock()
    try:
        return run_first_step(run, client, FIRST, clock, clock.sleep).reason
    except TaskFailed as failed:
        return failed.reason


def script(evidence, **answers):
    return Script(evidence[0], evidence[1], **answers)


def test_row_02(evidence):  # capabilities lists first-enrollment: no pause, on to start
    client, run = script(evidence), FakeRun(MATCH)
    assert ending(client, run) == "enrolled"
    assert client.names()[:2] == ["capabilities", "start"]
    assert SERVICE_WAIT_PAUSE_ID not in [p[0] for p in run.pauses]


def test_row_03(evidence):  # not listed, or no usable answer: pause, resume asks again, no bound
    client = script(evidence, capabilities=[NOT_LISTED, LOST, NO, CAPS])
    run = FakeRun({}, {}, {}, MATCH)
    assert ending(client, run) == "enrolled"
    assert run.pauses[:3] == [(SERVICE_WAIT_PAUSE_ID, {}, None, None)] * 3
    assert client.names().count("capabilities") == 5  # the last read is the one before sealing


@pytest.mark.parametrize("error", [NOT_AUTH, REFUSED])
@pytest.mark.parametrize("call", ["capabilities", "start"])
def test_row_04(evidence, call, error):
    client = script(evidence, **{call: [error]})
    assert ending(client, FakeRun()) == "refused-before-confirm"


def test_row_05(evidence):  # a record: the code is registered before any pause, stage waiting
    client, run = script(evidence), FakeRun(MATCH)
    clock = Clock()
    ending(client, run, clock)
    assert run.secrets[0] == (evidence[0].code, 0)
    assert run.task_data.deadline == 1000.0 + 600
    assert run.task_data.view()["stage"] == "compare"
    assert run.task_data.link == f"https://{PAGE}/#{evidence[0].session}.first"


def test_row_06(evidence):
    assert ending(script(evidence, start=[LOST]), FakeRun()) == "no-answer-before-confirm"


def test_row_07(evidence):  # 409: wait 5 seconds, ask again, end only at the bound
    client = script(evidence, credential=[REFUSED] * 3 + [evidence[1]])
    clock = Clock()
    assert ending(client, FakeRun(MATCH), clock) == "enrolled"
    assert clock.slept == [5, 5, 5]
    stuck = script(evidence, credential=[REFUSED])
    clock = Clock()
    assert ending(stuck, FakeRun(), clock) == "session-ended"
    assert clock.slept == [5] * 120


def test_row_08(evidence):
    client = script(evidence, credential=[REFUSED, NO])
    assert ending(client, FakeRun()) == "record-ended"


def test_row_09(evidence):
    good = evidence[1]
    clock = Clock()
    twice = script(evidence, credential=[LOST, good])
    assert ending(twice, FakeRun(MATCH), clock) == "enrolled"
    assert clock.slept == [5]
    lost = script(evidence, credential=[LOST, LOST])
    assert ending(lost, FakeRun()) == "no-answer-before-confirm"
    between = script(evidence, credential=[LOST, REFUSED, LOST, good])
    assert ending(between, FakeRun(MATCH)) == "enrolled"
    assert ending(script(evidence, credential=[NOT_AUTH]), FakeRun()) == "refused-before-confirm"


def test_row_10(evidence, monkeypatch):
    changed = {**evidence[1], "pk": "A" * 43}
    assert ending(script(evidence, credential=[changed]), FakeRun()) == "check-stopped"
    other = {**evidence[1], "public_key": non_canonical(evidence[1]["public_key"])}
    assert ending(script(evidence, credential=[other]), FakeRun(MATCH)) == "check-stopped"
    for bad in ("x", None, 1.5):
        client = script(evidence, credential=[{**evidence[1], "registry_version": bad}])
        assert ending(client, FakeRun()) == "check-stopped"

    def broken(*args):
        raise SealError("x")

    monkeypatch.setattr(first_step, "seal_copy", broken)
    client = script(evidence)
    assert ending(client, FakeRun(MATCH)) == "check-stopped"
    assert "confirm" not in client.names()


def test_row_11(evidence):  # the 16 characters, stage compare, the pause bound is the time left
    client, run, clock = script(evidence), FakeRun(CANCEL), Clock()
    clock.slept.clear()
    ending(client, run, clock)
    pause_id, payload, timeout, view = run.pauses[0]
    assert (pause_id, payload, timeout) == (COMPARE_PAUSE_ID, {}, 600)
    assert view["stage"] == "compare"
    assert view["fingerprint"] == shown(CRED_ID, evidence[0].session)
    assert len(view["fingerprint"].replace(" ", "")) == 16


def test_row_12(evidence):  # the clock passes in the wait or at the pause: no ask after it
    client = script(evidence, credential=[REFUSED])
    assert ending(client, FakeRun()) == "session-ended"
    assert client.names()[-1] == "credential"
    assert ending(script(evidence), FakeRun(None)) == "session-ended"
    late = script(evidence)
    clock = Clock()

    def slow(*args):  # the evidence arrives when the 10 minutes are over
        clock.now += 600
        return evidence[1]

    late.credential = slow
    assert ending(late, FakeRun(), clock) == "session-ended"


def test_row_13(evidence):
    client = script(evidence)
    assert ending(client, FakeRun(CANCEL)) == "cancelled"
    assert client.names()[-1] == "credential"


def test_row_14(evidence):  # match seals and sends; a later timeout knows the confirmation went
    client = script(evidence, confirm=[LOST], result=["pending"])
    assert ending(client, FakeRun(MATCH, None)) == "ended-after-unknown"
    session, shown_text, version, copy = client.calls[client.names().index("confirm")][1]
    assert (session, shown_text, version) == (evidence[0].session, shown(CRED_ID, session), 0)
    assert isinstance(copy, str)


def test_row_15(evidence):
    assert ending(script(evidence), FakeRun(MATCH)) == "enrolled"


def test_row_16(evidence):
    client = script(evidence, confirm=[REFUSED])
    assert ending(client, FakeRun(MATCH)) == "confirm-refused-first"
    assert "result" not in client.names()


def test_row_17(evidence):
    assert ending(script(evidence, confirm=[NO]), FakeRun(MATCH)) == "record-ended"
    assert ending(script(evidence, confirm=[NOT_AUTH]), FakeRun(MATCH)) == "refused-before-confirm"


def pause_notices(run):
    return [p[3]["notice"] for p in run.pauses if p[3]]


def test_row_18(evidence):  # no final answer: one result question now, then the pause or the end
    client = script(evidence, confirm=[UNKNOWN], result=["done"])
    assert ending(client, FakeRun(MATCH)) == "enrolled"
    assert client.names().count("result") == 1
    pending = script(evidence, confirm=[UNKNOWN], result=["pending"])
    run = FakeRun(MATCH, CANCEL, None)
    assert ending(pending, run) == "ended-after-unknown"
    assert pause_notices(run)[-1] == "not-finished"
    lost = script(evidence, confirm=[LOST], result=[LOST])
    run = FakeRun(MATCH, CANCEL, None)
    assert ending(lost, run) == "ended-after-unknown"
    assert pause_notices(run)[-1] == "no-answer"
    assert ending(script(evidence, confirm=[UNKNOWN], result=[NO]), FakeRun(MATCH)) \
        == "ended-after-unknown"


def test_row_19(evidence):  # again: ask result; done or 404 ends, no answer pauses, else resend
    first = script(evidence, confirm=[UNKNOWN, DONE], result=["pending"])
    assert ending(first, FakeRun(MATCH, AGAIN)) == "enrolled"
    sent = [args for name, args in first.calls if name == "confirm"]
    assert len(sent) == 2
    assert sent[0] == sent[1]
    done = script(evidence, confirm=[UNKNOWN], result=["pending", "done"])
    assert ending(done, FakeRun(MATCH, AGAIN)) == "enrolled"
    gone = script(evidence, confirm=[UNKNOWN], result=["pending", NO])
    assert ending(gone, FakeRun(MATCH, AGAIN)) == "ended-after-unknown"
    quiet = script(evidence, confirm=[UNKNOWN], result=["pending", LOST])
    run = FakeRun(MATCH, AGAIN, CANCEL, None)
    assert ending(quiet, run) == "ended-after-unknown"
    assert pause_notices(run)[-1] == "no-answer-result"
    assert quiet.names().count("confirm") == 1


def test_row_20(evidence):
    client = script(evidence, confirm=[UNKNOWN, DONE], result=["pending"])
    assert ending(client, FakeRun(MATCH, AGAIN)) == "enrolled"


def test_row_21(evidence):  # the resend gives 202 or no answer: pause again, no second result ask
    for answer, notice in ((UNKNOWN, "not-finished"), (LOST, "no-answer")):
        client = script(evidence, confirm=[UNKNOWN, answer], result=["pending"])
        run = FakeRun(MATCH, AGAIN, CANCEL, None)
        assert ending(client, run) == "ended-after-unknown"
        assert pause_notices(run)[-1] == notice
        assert client.names().count("result") == 2


def test_row_22(evidence):  # a 404 at any ask, or the clock while the outcome is unknown
    assert ending(script(evidence, confirm=[LOST], result=[NO]), FakeRun(MATCH)) \
        == "ended-after-unknown"
    client = script(evidence, confirm=[UNKNOWN], result=["pending"])
    assert ending(client, FakeRun(MATCH, None)) == "ended-after-unknown"
    assert client.names().count("result") == 1


class LapseRun(FakeRun):
    """A run whose pause takes `lapse` seconds on the clock before it returns the answer."""

    def __init__(self, clock, lapse, *answers) -> None:
        super().__init__(*answers)
        self.clock, self.lapse = clock, lapse

    def pause(self, pause_id, title, payload, timeout=None):
        answer = super().pause(pause_id, title, payload, timeout)
        self.clock.now += self.lapse
        return answer


def slow_call(client, name, nth, seconds, clock):
    """Make the `nth` call to `name` (from 1) take `seconds` on the clock, then answer as before."""
    inner, count = getattr(client, name), [0]

    def call(*args):
        count[0] += 1
        late = count[0] == nth
        try:
            return inner(*args)
        finally:
            if late:
                clock.now += seconds

    setattr(client, name, call)


@pytest.mark.parametrize("lapse", [601, 600])  # past the deadline, and exactly at it
def test_row_12_a_match_after_the_deadline_sends_nothing(evidence, lapse):
    clock, client = Clock(), script(evidence)
    run = LapseRun(clock, lapse, MATCH)
    assert ending(client, run, clock) == "session-ended"
    assert "confirm" not in client.names()


def test_row_22_a_confirmation_that_returns_after_the_deadline_asks_nothing(evidence):
    clock, client = Clock(), script(evidence, confirm=[UNKNOWN], result=["done"])
    slow_call(client, "confirm", 1, 600, clock)
    assert ending(client, FakeRun(MATCH), clock) == "ended-after-unknown"
    assert "result" not in client.names()


def test_row_22_a_pending_answer_after_the_deadline_sends_no_second_confirmation(evidence):
    clock = Clock()
    client = script(evidence, confirm=[UNKNOWN], result=["pending"])
    slow_call(client, "result", 2, 600, clock)
    assert ending(client, FakeRun(MATCH, AGAIN), clock) == "ended-after-unknown"
    assert client.names().count("confirm") == 1


def test_row_22_a_refusal_after_the_deadline_asks_nothing_more(evidence):
    clock = Clock()
    client = script(evidence, confirm=[UNKNOWN, REFUSED], result=["pending"])
    slow_call(client, "confirm", 2, 600, clock)
    assert ending(client, FakeRun(MATCH, AGAIN), clock) == "ended-after-unknown"
    assert client.names().count("result") == 2


def test_row_23(evidence):  # the resend is refused: one more ask, never a third in the press
    for refusal in (REFUSED, NOT_AUTH):
        client = script(evidence, confirm=[UNKNOWN, refusal], result=["pending"])
        assert ending(client, FakeRun(MATCH, AGAIN)) == "confirm-refused-repeat"
        assert client.names().count("result") == 1 + 2  # one at the confirmation, two in the press
    done = script(evidence, confirm=[UNKNOWN, REFUSED], result=["pending", "done"])
    assert ending(done, FakeRun(MATCH, AGAIN)) == "enrolled"
    gone = script(evidence, confirm=[UNKNOWN, REFUSED], result=["pending", NO])
    assert ending(gone, FakeRun(MATCH, AGAIN)) == "ended-after-unknown"


def test_row_24(evidence):  # an unexpected exception: the word and the class name, no text
    def failing(call):
        client = script(evidence)
        setattr(client, call, lambda *a: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)))
        run = FakeRun(MATCH)
        with pytest.raises(TaskFailed) as raised:
            run_first_step(run, client, FIRST, Clock(), Clock().sleep)
        return raised.value
    before, after = failing("credential"), failing("confirm")
    assert (before.reason, before.exception) == ("check-stopped", "RuntimeError")
    assert (after.reason, after.exception) == ("ended-after-unknown", "RuntimeError")
    assert SECRET_TEXT not in repr((vars(before), vars(after), str(before), str(after)))


def run_in_engine(client, answers, **options):
    clock = Clock()
    run = BootstrapRun(run_id="r", steps=[TaskStep(
        "approval", lambda r: run_first_step(r, client, FIRST, clock, clock.sleep),
        (SERVICE_WAIT_PAUSE_ID, COMPARE_PAUSE_ID))], **options)
    worker = threading.Thread(target=run_worker, args=(run,), daemon=True)
    worker.start()
    for count, answer in enumerate(answers, 1):
        deadline = time.monotonic() + 5
        while sum(e["event"] == "pause" for e in list(run.events)) < count:
            assert time.monotonic() < deadline
            time.sleep(0.005)
        run.resume(COMPARE_PAUSE_ID, answer)
    worker.join(timeout=5)
    assert not worker.is_alive()
    return run


def test_row_25(evidence):  # a complete and an error ending: no record, no secrets left
    for answers, final in (([MATCH], "complete"), ([CANCEL], "error")):
        run = run_in_engine(script(evidence), answers)
        assert run.events[-1]["event"] == final
        assert run.task_data is None
        assert run.secrets == set()


def test_the_resume_cursor_after_a_failed_step_holds_the_fixed_fields_only(evidence, tmp_path):
    ctx = SimpleNamespace(data_root=tmp_path, env_id="e1")
    run = run_in_engine(script(evidence), [CANCEL], env_id="e1",
                        journal_fn=make_resume_journal_fn(ctx))
    text = _resume_cursor_path(tmp_path, "e1").read_text()
    assert set(json.loads(text)) == {"schema_version", "env_id", "run_id", "failed_step_id",
                                     "setup_request_gate", "final_status", "finished_at",
                                     "step_reasons"}
    assert json.loads(text)["failed_step_id"] == "approval"
    assert run.failed_step_id == "approval"
    for secret in (evidence[0].code, evidence[0].session):
        assert secret not in text


def test_a_full_run_against_the_service_shows_no_secret_in_any_event(tmp_path):
    h = Enroller(tmp_path, credential=None)
    token = tmp_path / "installer-token"
    token.write_text("installer\n")
    real = http_transport(f"http://127.0.0.1:{h.internal_port}", token)
    clock, started, seen = Clock(), [], []

    def transport(route, body):
        if route == "/v1/bootstrap":
            started.append(None)
        answer = real(route, body)
        if route == "/v1/bootstrap" and answer[0] == 200:
            seen.append(answer[1])
        return answer

    def sleep(seconds):
        clock.sleep(seconds)
        if len(clock.slept) == 2:
            h.bound(seen[0]["session"], code=seen[0]["code"])

    run = BootstrapRun(run_id="r", steps=[TaskStep(
        "approval", lambda r: run_first_step(r, BootstrapClient(transport), FIRST, clock, sleep),
        (SERVICE_WAIT_PAUSE_ID, COMPARE_PAUSE_ID))])
    worker = threading.Thread(target=run_worker, args=(run,), daemon=True)
    worker.start()
    deadline = time.monotonic() + 10
    while not any(e["event"] == "pause" for e in list(run.events)):
        assert time.monotonic() < deadline
        time.sleep(0.005)
    view = run.task_data.view()
    run.resume(COMPARE_PAUSE_ID, MATCH)
    worker.join(timeout=10)
    h.close()
    session, code = seen[0]["session"], seen[0]["code"]
    text = str(run.events)
    assert clock.slept == [5, 5]
    assert run.events[-1]["event"] == "complete"
    assert [e for e in run.events if e["event"] == "pause"] == [
        {"event": "pause", "pause_id": COMPARE_PAUSE_ID, "title": COMPARE_PAUSE_ID, "payload": {}}]
    assert [e["line"] for e in run.events if e["event"] == "log"] == [ENROLLED_LINE]
    assert view["fingerprint"] == shown(CRED_ID, session)
    for secret in (code, session, view["fingerprint"], view["fingerprint"].replace(" ", "")):
        assert secret not in text


def test_row_12_sealing_that_crosses_the_deadline_sends_nothing(evidence, monkeypatch):
    clock, client = Clock(), script(evidence)
    real_seal = first_step.seal_copy

    def slow_seal(*args):
        copy = real_seal(*args)
        clock.now += 600
        return copy

    monkeypatch.setattr(first_step, "seal_copy", slow_seal)
    assert ending(client, FakeRun(MATCH), clock) == "session-ended"
    assert "confirm" not in client.names()


def test_row_22_a_done_result_after_the_deadline_is_enrolled(evidence):
    clock, client = Clock(), script(evidence, confirm=[UNKNOWN], result=["done"])
    slow_call(client, "result", 1, 600, clock)
    assert ending(client, FakeRun(MATCH), clock) == "enrolled"


def test_row_22_a_done_confirmation_after_the_deadline_is_enrolled(evidence):
    clock, client = Clock(), script(evidence, confirm=[DONE])
    slow_call(client, "confirm", 1, 600, clock)
    assert ending(client, FakeRun(MATCH), clock) == "enrolled"


@pytest.mark.parametrize("error", [REFUSED, LOST])  # a 409, and the first lost answer
def test_row_12_a_credential_call_that_returns_after_the_deadline_starts_no_wait(evidence, error):
    clock, client = Clock(), script(evidence, credential=[error])
    slow_call(client, "credential", 1, 600, clock)
    assert ending(client, FakeRun(), clock) == "session-ended"
    assert clock.slept == []
    assert client.names().count("credential") == 1


def test_a_cancel_after_the_first_send_is_ignored_and_the_step_ends_at_the_deadline(evidence):
    client = script(evidence, confirm=[UNKNOWN], result=["pending"])
    run = FakeRun(MATCH, CANCEL, None)
    assert ending(client, run) == "ended-after-unknown"
    assert len(run.pauses) == 3  # the cancel only brought the pause back
    assert client.names().count("confirm") == 1
    assert client.names().count("result") == 1


def test_a_cancel_before_the_first_confirmation_still_ends_cancelled(evidence):  # pin: no send yet
    client = script(evidence)
    assert ending(client, FakeRun(CANCEL)) == "cancelled"
    assert "confirm" not in client.names()


def test_a_404_at_the_first_confirmation_before_the_deadline_ends_record_ended(evidence):
    client = script(evidence, confirm=[NO])
    assert ending(client, FakeRun(MATCH)) == "record-ended"
    assert "result" not in client.names()


@pytest.mark.parametrize("lapse, word", [(599, "record-ended"), (600, "session-ended"),
                                         (601, "session-ended")])
def test_a_404_at_the_first_confirmation_ends_by_the_clock_read_after_the_answer(
        evidence, lapse, word):
    clock, client = Clock(), script(evidence, confirm=[NO])
    slow_call(client, "confirm", 1, lapse, clock)  # deadline is 600 seconds after the start
    assert ending(client, FakeRun(MATCH), clock) == word


@pytest.mark.parametrize("lapse", [600, 601])  # exactly at the deadline, and past it
def test_a_404_at_a_read_of_the_evidence_at_or_after_the_deadline_ends_session_ended(
        evidence, lapse):
    clock, client = Clock(), script(evidence, credential=[NO])
    slow_call(client, "credential", 1, lapse, clock)
    assert ending(client, FakeRun(), clock) == "session-ended"


def test_a_404_at_a_read_of_the_evidence_before_the_deadline_still_ends_record_ended(evidence):
    clock, client = Clock(), script(evidence, credential=[NO])  # pin: one second before
    slow_call(client, "credential", 1, 599, clock)
    assert ending(client, FakeRun(), clock) == "record-ended"


def test_a_404_at_the_repeated_confirmation_still_ends_ended_after_unknown(evidence):  # pin
    client = script(evidence, confirm=[UNKNOWN, NO], result=["pending"])
    assert ending(client, FakeRun(MATCH, AGAIN)) == "ended-after-unknown"


def test_a_404_at_the_result_read_before_the_deadline_still_ends_ended_after_unknown(evidence):
    client = script(evidence, confirm=[UNKNOWN], result=[NO])  # pin: the clock has not moved
    assert ending(client, FakeRun(MATCH)) == "ended-after-unknown"


# ---- Row D11a: the step asks the service before it starts; each path to an ending writes one line

PENDING_LINE = "the service reports a change without an answer"
UNREADABLE_LINE = "the installer couldn't read the service's answer"


def log_lines(run):
    return [e["line"] for e in run.events if e["event"] == "log"]


@pytest.mark.parametrize("value, word, line", [
    ("enrolled", "enrolled", ENROLLED_LINE),
    ("pending", "change-pending", PENDING_LINE)])
def test_the_first_read_that_says_enrolled_or_pending_ends_the_step_with_no_start(
        evidence, value, word, line):
    client, run = script(evidence, capabilities=[caps(value)]), FakeRun()
    assert ending(client, run) == word
    assert client.names() == ["capabilities"]
    assert log_lines(run) == [line]


def test_the_first_read_that_says_none_goes_on_to_start(evidence):
    client = script(evidence, capabilities=[caps("none")])
    assert ending(client, FakeRun(MATCH)) == "enrolled"
    assert client.names()[:2] == ["capabilities", "start"]


@pytest.mark.parametrize("value", ["enrolled", "pending"])
def test_a_first_read_without_first_enrollment_pauses_whatever_the_field_says(evidence, value):
    client = script(evidence, capabilities=[caps(value, names=()), CAPS])
    run = FakeRun({}, MATCH)
    assert ending(client, run) == "enrolled"
    assert run.pauses[0][0] == SERVICE_WAIT_PAUSE_ID
    assert client.names()[:3] == ["capabilities", "capabilities", "start"]


def test_a_two_key_answer_keeps_the_service_wait_pause(evidence):
    full = (200, {"version": 1, "capabilities": ["first-enrollment"], "first_passkey": "none"})
    answers = [(200, {"version": 1, "capabilities": ["first-enrollment"]}), full, full]
    client = script(evidence)
    client.capabilities = BootstrapClient(lambda route, body: answers.pop(0)).capabilities
    run = FakeRun({}, MATCH)
    assert ending(client, run) == "enrolled"
    assert [p[0] for p in run.pauses][:1] == [SERVICE_WAIT_PAUSE_ID]
    assert client.names()[0] == "start"


def reads(site, *tail):
    """The service's answers at a site: the first confirmation also has the read before sealing."""
    return [CAPS, *([CAPS] if site == "first-confirmation" else []), *tail]


REREAD_SITES = {  # the call that is refused, the pause answers, the word of the refusal
    "start": ({"start": [REFUSED]}, (), "refused-before-confirm",
              "the service refused the start call"),
    "start-unauthorized": ({"start": [NOT_AUTH]}, (), "refused-before-confirm",
                           "the service refused the start call"),
    "first-confirmation": ({"confirm": [REFUSED]}, (MATCH,), "confirm-refused-first",
                           "the service refused the first confirmation")}


@pytest.mark.parametrize("site", REREAD_SITES)
@pytest.mark.parametrize("value, word, line", [
    ("enrolled", "enrolled", ENROLLED_LINE),
    ("pending", "change-pending", PENDING_LINE)])
def test_a_refused_start_or_first_confirmation_409_then_enrolled_or_pending_ends_with_that_word(
        evidence, site, value, word, line):
    answers, pauses, _, _ = REREAD_SITES[site]
    client = script(evidence, capabilities=reads(site, caps(value)), **answers)
    run = FakeRun(*pauses)
    assert ending(client, run) == word
    assert client.names().count("capabilities") == len(reads(site, 0))
    assert client.names()[-1] == "capabilities"
    assert log_lines(run) == [line]


@pytest.mark.parametrize("site", REREAD_SITES)
@pytest.mark.parametrize("reread", [caps("none"), LOST, REFUSED, NO, RuntimeError("x"),
                                    caps("none", names=())])
def test_a_refused_start_or_first_confirmation_409_then_none_or_a_failed_read_keeps_the_word(
        evidence, site, reread):
    answers, pauses, word, line = REREAD_SITES[site]
    client = script(evidence, capabilities=reads(site, reread), **answers)
    run = FakeRun(*pauses)
    assert ending(client, run) == word
    assert client.names().count("capabilities") == len(reads(site, 0))
    assert log_lines(run) == [line]


def test_the_read_after_a_409_on_the_first_confirmation_makes_no_clock_check(evidence):
    clock = Clock()
    client = script(evidence, capabilities=[CAPS, CAPS, caps("enrolled")], confirm=[REFUSED])
    slow_call(client, "confirm", 1, 600, clock)  # the refusal returns at the deadline
    assert ending(client, FakeRun(MATCH), clock) == "enrolled"
    assert client.names()[-1] == "capabilities"


def test_a_first_confirmation_refused_with_401_asks_nothing_more(evidence):
    client = script(evidence, capabilities=[CAPS, CAPS, caps("enrolled")], confirm=[NOT_AUTH])
    assert ending(client, FakeRun(MATCH)) == "refused-before-confirm"
    assert client.names().count("capabilities") == 2  # the start and the read before sealing


def late_confirm_refusal(evidence, error):
    clock = Clock()
    client = script(evidence, confirm=[error])
    slow_call(client, "confirm", 1, 600, clock)
    return client, FakeRun(MATCH), clock


def sent_then(evidence, **answers):
    return script(evidence, confirm=[UNKNOWN], result=["pending"], **answers), FakeRun(MATCH, None)


def lapse_before_send(evidence):
    clock = Clock()
    return script(evidence), LapseRun(clock, 601, MATCH), clock


def lapse_after_send(evidence):
    clock = Clock()
    client = script(evidence, confirm=[UNKNOWN], result=["done"])
    slow_call(client, "confirm", 1, 600, clock)
    return client, FakeRun(MATCH), clock


def broken_call(evidence, call, pauses):
    client = script(evidence)
    setattr(client, call, lambda *a: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)))
    return client, FakeRun(*pauses), None


LINE_CASES = {  # each path of the endings table: client, run, clock, word, line
    "capabilities refused": (
        lambda e: (script(e, capabilities=[REFUSED]), FakeRun(), None),
        "refused-before-confirm", "the service refused the capabilities call"),
    "capabilities not authorized": (
        lambda e: (script(e, capabilities=[NOT_AUTH]), FakeRun(), None),
        "refused-before-confirm", "the service refused the capabilities call"),
    "start refused": (
        lambda e: (script(e, start=[REFUSED]), FakeRun(), None),
        "refused-before-confirm", "the service refused the start call"),
    "credential not authorized": (
        lambda e: (script(e, credential=[NOT_AUTH]), FakeRun(), None),
        "refused-before-confirm", "the service refused the credential call"),
    "first confirmation not authorized": (
        lambda e: (script(e, confirm=[NOT_AUTH]), FakeRun(MATCH), None),
        "refused-before-confirm", "the service refused the confirm call"),
    "start no answer": (
        lambda e: (script(e, start=[LOST]), FakeRun(), None),
        "no-answer-before-confirm", "the service gave no usable answer to the start call"),
    "credential no answer": (
        lambda e: (script(e, credential=[LOST, LOST]), FakeRun(), None),
        "no-answer-before-confirm", "the service gave no usable answer to the credential call"),
    "copy check refused": (
        lambda e: (script(e, credential=[{**e[1], "pk": "A" * 43}]), FakeRun(), None),
        "check-stopped", "CHECK-LINE"),
    "evidence unreadable": (
        lambda e: (script(e, credential=[{**e[1], "registry_version": "x"}]), FakeRun(), None),
        "check-stopped", UNREADABLE_LINE),
    "unexpected error before the send": (
        lambda e: broken_call(e, "credential", (MATCH,)),
        "check-stopped", "the step stopped on an unexpected error of class RuntimeError"),
    "sealing fails": (
        lambda e: (script(e), FakeRun(MATCH), None),
        "check-stopped", "the step stopped on an unexpected error of class SealError"),
    "cancelled": (
        lambda e: (script(e), FakeRun(CANCEL), None),
        "cancelled", "the person canceled before the confirmation"),
    "evidence deadline": (
        lambda e: (script(e, credential=[REFUSED]), FakeRun(), None),
        "session-ended", "the 10 minutes of the session ended"),
    "deadline before the send": (
        lambda e: lapse_before_send(e),
        "session-ended", "the 10 minutes of the session ended"),
    "unknown session at the deadline": (
        lambda e: late_confirm_refusal(e, NO),
        "session-ended", "the 10 minutes of the session ended"),
    "pause timeout before the send": (
        lambda e: (script(e), FakeRun(None), None),
        "session-ended", "the 10 minutes of the session ended"),
    "unknown session before the deadline": (
        lambda e: (script(e, credential=[REFUSED, NO]), FakeRun(), None),
        "record-ended", "the service no longer knew the record"),
    "first confirmation refused": (
        lambda e: (script(e, confirm=[REFUSED]), FakeRun(MATCH), None),
        "confirm-refused-first", "the service refused the first confirmation"),
    "repeated confirmation refused": (
        lambda e: (script(e, confirm=[UNKNOWN, REFUSED], result=["pending"]),
                   FakeRun(MATCH, AGAIN), None),
        "confirm-refused-repeat", "the service refused a repeated confirmation"),
    "unexpected error after the send": (
        lambda e: broken_call(e, "confirm", (MATCH,)),
        "ended-after-unknown", "the installer didn't learn the result of the confirmation"),
    "deadline after the send": (
        lambda e: lapse_after_send(e),
        "ended-after-unknown", "the installer didn't learn the result of the confirmation"),
    "pause timeout after the send": (
        lambda e: sent_then(e) + (None,),
        "ended-after-unknown", "the installer didn't learn the result of the confirmation"),
    "resend unknown session": (
        lambda e: (script(e, confirm=[UNKNOWN, NO], result=["pending"]),
                   FakeRun(MATCH, AGAIN), None),
        "ended-after-unknown", "the installer didn't learn the result of the confirmation"),
    "result unknown session": (
        lambda e: (script(e, confirm=[UNKNOWN], result=[NO]), FakeRun(MATCH), None),
        "ended-after-unknown", "the installer didn't learn the result of the confirmation"),
    "done confirmation": (
        lambda e: (script(e), FakeRun(MATCH), None), "enrolled", ENROLLED_LINE),
    "done result after an unknown confirmation": (
        lambda e: (script(e, confirm=[UNKNOWN], result=["done"]), FakeRun(MATCH), None),
        "enrolled", ENROLLED_LINE)}


@pytest.mark.parametrize("case", LINE_CASES)
def test_each_path_of_an_ending_emits_its_one_fixed_line_before_the_ending(
        evidence, monkeypatch, case):
    build, word, line = LINE_CASES[case]
    if case == "sealing fails":
        def broken(*args):
            raise SealError("x")
        monkeypatch.setattr(first_step, "seal_copy", broken)
    client, run, clock = build(evidence)
    clock = clock or Clock()
    try:
        reason = run_first_step(run, client, FIRST, clock, clock.sleep).reason
    except TaskFailed as failed:
        reason = failed.reason
    events_at_ending = list(run.events)
    assert reason == word
    lines = [e for e in events_at_ending if e["event"] == "log"]
    assert len(lines) == 1
    assert lines[0] == {"event": "log", "step": "approval-first-passkey", "line": lines[0]["line"]}
    if line != "CHECK-LINE":
        assert lines[0]["line"] == line
    else:
        assert lines[0]["line"].startswith("check ") and "of the first credential failed" \
            in lines[0]["line"]
    assert SECRET_TEXT not in str(events_at_ending)


def test_the_log_line_of_a_run_is_emitted_before_the_step_returns_its_ending(evidence):
    order = []
    client, run = script(evidence, confirm=[REFUSED]), FakeRun(MATCH)
    run.emit = lambda event: order.append(("emit", event["line"]))
    try:
        run_first_step(run, client, FIRST, Clock(), Clock().sleep)
    except TaskFailed:
        order.append(("raised", None))
    assert [kind for kind, _ in order] == ["emit", "raised"]


def test_no_event_of_a_run_holds_its_code_session_or_fingerprint(evidence):
    code, session = evidence[0].code, evidence[0].session
    secrets = [code, session, shown(CRED_ID, session), shown(CRED_ID, session).replace(" ", "")]
    to_compare = FakeRun(CANCEL)
    ending(script(evidence), to_compare)
    after_send = FakeRun(MATCH, None)
    ending(script(evidence, confirm=[LOST], result=["pending"]), after_send)
    for run in (to_compare, after_send):
        assert log_lines(run)
        for secret in secrets:
            assert secret not in str(run.events)


def test_the_first_copy_holds_the_inner_package_and_not_test_bytes(evidence, monkeypatch):
    sealed, real = [], first_step.seal_copy
    monkeypatch.setattr(first_step, "seal_copy", lambda *a: sealed.append(a[2]) or real(*a))
    assert ending(script(evidence), FakeRun(MATCH)) == "enrolled"
    assert sealed == [INNER]


def test_no_inner_package_stops_the_step_before_the_first_confirmation(evidence):
    def refuse():
        raise InnerRefused(NO_SHARE)

    client, run, clock = script(evidence), FakeRun(MATCH), Clock()
    with pytest.raises(TaskFailed) as failed:
        run_first_step(run, client, FirstCopy(PAGE, refuse), clock, clock.sleep)
    assert failed.value.reason == "check-stopped"
    assert "confirm" not in client.names()


@pytest.mark.parametrize("field", ["pending", "enrolled"])
def test_a_pending_or_enrolled_copy_never_makes_an_inner_package(evidence, field):
    made = []
    first = FirstCopy(PAGE, lambda: made.append(1) or INNER)
    clock = Clock()
    with pytest.raises(TaskFailed) if field == "pending" else pytest.MonkeyPatch.context():
        run_first_step(FakeRun(), script(evidence, capabilities=[caps(field)]), first, clock,
                       clock.sleep)
    assert made == []


@pytest.mark.parametrize("answers, word", [
    ([CAPS, caps("pending")], "change-pending"), ([CAPS, caps("enrolled")], "enrolled"),
    ([CAPS, LOST], "no-answer-before-confirm")])
def test_the_service_is_asked_again_right_before_the_inner_package(evidence, answers, word):
    made = []
    clock, client = Clock(), script(evidence, capabilities=list(answers))
    first = FirstCopy(PAGE, lambda: made.append(1) or INNER)
    try:
        reason = run_first_step(FakeRun(MATCH), client, first, clock, clock.sleep).reason
    except TaskFailed as failed:
        reason = failed.reason
    assert reason == word
    assert made == [] and "confirm" not in client.names()


def test_a_state_read_that_fails_makes_no_new_key_when_a_record_exists_and_the_secret_is_gone(
        evidence, tmp_path):
    cluster = Cluster()
    record = tmp_path / unseal_key.UNSEAL_PUBLIC_KEY_FILE
    record.write_text(base64.b64encode(bytes(32)).decode())
    keys = tmp_path / "openbao-keys.json"
    keys.write_text(json.dumps({"unseal_keys_hex": [os.urandom(32).hex()]}))
    first = FirstCopy(PAGE, lambda: first_copy_inner(cluster, keys, record, True))
    clock, client = Clock(), script(evidence, capabilities=[CAPS, LOST])
    with pytest.raises(TaskFailed):
        run_first_step(FakeRun(MATCH), client, first, clock, clock.sleep)
    assert cluster.calls == [] and cluster.secret is None
    assert record.read_text() == base64.b64encode(bytes(32)).decode()
