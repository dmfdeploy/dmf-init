"""The install's first approval passkey step.

The step starts a first enrollment on the service, shows the link and the code through
`EnrollmentRecord`, waits for the device, checks the evidence, pauses for the person's comparison
of 16 characters and sends the confirmation. It reports each ending to the engine as a
`TaskOutcome` or a `TaskFailed` with a fixed reason word. It asks the service for the field
`first_passkey` before it starts, after a refused start and after a first confirmation that the
service refuses with 409. It emits one fixed log line for each path to an ending before it
reports the ending.
"""

from __future__ import annotations

import base64
import math
from collections.abc import Callable
from dataclasses import dataclass, field

from ..orchestrate import (
    COMPARE_PAUSE_ID,
    SERVICE_WAIT_PAUSE_ID,
    BootstrapRun,
    TaskFailed,
    TaskOutcome,
)
from .approve_flow import b64url
from .bootstrap_client import (
    BootstrapClient,
    BootstrapError,
    Capabilities,
    NotAuthorized,
    Refused,
    UnknownSession,
)
from .copy_checks import CopyCheckRefused, check_first_credential
from .copy_seal import SealError, seal_copy
from .fingerprint import fingerprint
from .first_link import first_link
from .node_transport import NodeTransport, Runner
from .unseal_key import InnerRefused

APPROVAL_STEP_ID = "approval-first-passkey"
NO_NOTICE = "none"
INTERVAL_SECONDS = 5
LIFETIME_SECONDS = 600
ENROLLED_LINE = "the service reports that an approval passkey is enrolled"
SESSION_ENDED_LINE = "the 10 minutes of the session ended"
UNKNOWN_RESULT_LINE = "the installer didn't learn the result of the confirmation"
PENDING_LINE = "the service reports a change without an answer"


@dataclass
class EnrollmentRecord:
    """What the route shows while the step runs. `repr` and `str` leave out the code and the
    16 characters."""

    link: str
    code: str = field(repr=False)
    deadline: float
    clock: Callable[[], float] = field(repr=False)
    stage: str = "waiting"
    fingerprint: str | None = field(default=None, repr=False)
    notice: str = NO_NOTICE

    def view(self) -> dict[str, str | int]:
        answer: dict[str, str | int] = {
            "stage": self.stage,
            "link": self.link,
            "code": self.code,
            "seconds_left": max(0, math.ceil(self.deadline - self.clock())),
            "notice": self.notice,
        }
        if self.stage == "compare" and self.fingerprint is not None:
            answer["fingerprint"] = self.fingerprint
        return answer


class _AlreadyEnrolled(Exception):
    """The service reports an enrolled passkey. `execute` turns it into the ending `enrolled`."""


def log_line(run: BootstrapRun, line: str) -> None:
    """Write one fixed line to the run's log. A line never holds a value from the service."""
    run.emit({"event": "log", "step": APPROVAL_STEP_ID, "line": line})


def unexpected_line(exc: Exception) -> str:
    return f"the step stopped on an unexpected error of class {type(exc).__name__}"


def node_client(run_remote: Runner) -> BootstrapClient:
    """A client that reaches the service through the install's node."""
    return BootstrapClient(NodeTransport(run_remote))


@dataclass(frozen=True)
class FirstCopy:
    """What the first copy needs: the page's name, and `inner`, which makes the package that the
    copy holds. `inner` runs once, after the person's comparison and before the first
    confirmation, and raises `InnerRefused` with a fixed line."""

    page_name: str
    inner: Callable[[], bytes]


def run_first_step(run: BootstrapRun, client: BootstrapClient, first: FirstCopy,
                   clock: Callable[[], float], sleep: Callable[[float], None]) -> TaskOutcome:
    return FirstEnrollment(run, client, first, clock, sleep).execute()


class FirstEnrollment:
    """One run of the step. `sent` records that the confirmation was handed to the client, and
    from then on its outcome may be unknown."""

    def __init__(self, run: BootstrapRun, client: BootstrapClient, first: FirstCopy,
                 clock: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self.run, self.client = run, client
        self.page_name, self.inner = first.page_name, first.inner
        self.clock, self.sleep = clock, sleep
        self.sent = False
        self.session = ""
        self.deadline = 0.0
        self.version = 0
        self.keys: tuple[bytes, bytes] = (b"", b"")
        self.shown = ""
        self.copy = ""
        self.record: EnrollmentRecord

    def execute(self) -> TaskOutcome:
        """Run the step. An exception that isn't a `TaskFailed` ends it with `ended-after-unknown`
        once the confirmation was sent and with `check-stopped` before, and reports its class."""
        try:
            self._wait_for_service()
            self._start()
            self._verify(self._evidence())
            return self._decide()
        except TaskFailed:
            raise
        except _AlreadyEnrolled:
            log_line(self.run, ENROLLED_LINE)
            return TaskOutcome("ok", "enrolled")
        except Exception as exc:
            word = "ended-after-unknown" if self.sent else "check-stopped"
            log_line(self.run, UNKNOWN_RESULT_LINE if self.sent else unexpected_line(exc))
            raise TaskFailed(word, type(exc).__name__) from None

    def _fail(self, word: str, line: str) -> TaskFailed:
        """Write `line`, then return the ending for the caller to raise."""
        log_line(self.run, line)
        return TaskFailed(word)

    def _refused(self, call: str) -> TaskFailed:
        return self._fail("refused-before-confirm", f"the service refused the {call} call")

    def _no_answer(self, call: str) -> TaskFailed:
        return self._fail("no-answer-before-confirm",
                          f"the service gave no usable answer to the {call} call")

    def _by_field(self, first_passkey: str) -> None:
        """End the step when the field says `enrolled` or `pending`. `none` returns."""
        if first_passkey == "enrolled":
            raise _AlreadyEnrolled
        if first_passkey == "pending":
            raise self._fail("change-pending", PENDING_LINE)

    def _refusal_ending(self, word: str, line: str) -> TaskFailed:
        """Ask the capability route once more before the step ends on a refused `start` or on a
        409 of the first confirmation. `enrolled` and `pending` end it in their own words. `none`
        and a read that fails keep `word`."""
        try:
            first_passkey = self.client.capabilities().first_passkey
        except Exception:
            return self._fail(word, line)
        self._by_field(first_passkey)
        return self._fail(word, line)

    def _wait_for_service(self) -> None:
        while True:
            answer: Capabilities | None = None
            try:
                answer = self.client.capabilities()
            except (NotAuthorized, Refused):
                raise self._refused("capabilities") from None
            except BootstrapError:
                pass
            if answer is not None and "first-enrollment" in answer.names:
                self._by_field(answer.first_passkey)
                return
            self.run.pause(SERVICE_WAIT_PAUSE_ID, SERVICE_WAIT_PAUSE_ID, {})

    def _start(self) -> None:
        try:
            started = self.client.start()
        except (NotAuthorized, Refused):
            raise self._refusal_ending("refused-before-confirm",
                                       "the service refused the start call") from None
        except BootstrapError:
            raise self._no_answer("start") from None
        self.run.add_secret(started.code)
        self.run.add_secret(started.session)
        self.session = started.session
        self.deadline = self.clock() + LIFETIME_SECONDS
        link = first_link(self.page_name, started.session)
        self.record = EnrollmentRecord(link, started.code, self.deadline, self.clock)
        self.run.task_data = self.record

    def _evidence(self) -> dict:
        lost = 0
        while self.clock() < self.deadline:
            try:
                return self.client.credential(self.session)
            except UnknownSession:
                raise self._unknown_session() from None
            except NotAuthorized:
                raise self._refused("credential") from None
            except Refused:
                lost = 0
            except BootstrapError:
                lost += 1
                if lost == 2:
                    raise self._no_answer("credential") from None
            self._check_time()  # the call can return after the deadline
            self.sleep(INTERVAL_SECONDS)
        raise self._fail("session-ended", SESSION_ENDED_LINE)

    def _verify(self, evidence: dict) -> None:
        try:
            self.version = evidence["registry_version"]
            if type(self.version) is not int:
                raise ValueError
            self.keys = check_first_credential(evidence, self.version)
            text = evidence["public_key"]
            point = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
            self.shown = fingerprint(self.keys[1], point, self.session)
        except CopyCheckRefused as exc:
            raise self._fail("check-stopped", str(exc)) from None
        except (ValueError, KeyError, TypeError):
            raise self._fail("check-stopped", "the installer couldn't read the service's answer"
                             ) from None
        self.record.fingerprint, self.record.stage = self.shown, "compare"

    def _ended(self) -> TaskFailed:
        if self.sent:
            return self._fail("ended-after-unknown", UNKNOWN_RESULT_LINE)
        return self._fail("session-ended", SESSION_ENDED_LINE)

    def _unknown_session(self) -> TaskFailed:
        """The ending for a 404 before any confirmation was applied. The clock is read after the
        answer, and the deadline itself counts as passed."""
        if self.clock() >= self.deadline:
            return self._fail("session-ended", SESSION_ENDED_LINE)
        return self._fail("record-ended", "the service no longer knew the record")

    def _check_time(self) -> None:
        """End the step when the clock is at the deadline or past it. The deadline itself counts
        as passed, here and in `_evidence`."""
        if self.clock() >= self.deadline:
            raise self._ended()

    def _pause(self) -> str:
        self._check_time()
        answer = self.run.pause(COMPARE_PAUSE_ID, COMPARE_PAUSE_ID, {},
                                timeout=self.deadline - self.clock())
        if answer is None:
            raise self._ended()
        return answer["action"]

    def _decide(self) -> TaskOutcome:
        while True:
            action = self._pause()
            if action == "cancel" and not self.sent:  # after a send the outcome may be unknown
                raise self._fail("cancelled", "the person canceled before the confirmation")
            self._check_time()  # an answer can arrive after the pause's own timeout
            if action != ("again" if self.sent else "match"):
                continue
            step = self._press() if self.sent else self._first_send()
            if step == "done":
                log_line(self.run, ENROLLED_LINE)
                return TaskOutcome("ok", "enrolled")
            self.record.notice = step

    def _first_send(self) -> str:
        self._confirm_no_copy()
        try:
            self.copy = b64url(seal_copy(*self.keys, self.inner()))
        except InnerRefused as exc:
            raise self._fail("check-stopped", str(exc)) from None
        except SealError as exc:
            raise self._fail("check-stopped", unexpected_line(exc)) from None
        self._check_time()  # sealing takes time, and no confirmation has gone out yet
        self.sent = True
        try:
            outcome = self.client.confirm(self.session, self.shown, self.version, self.copy)
        except UnknownSession:
            raise self._unknown_session() from None
        except NotAuthorized:
            raise self._refused("confirm") from None
        except Refused:
            raise self._refusal_ending("confirm-refused-first",
                                       "the service refused the first confirmation") from None
        except BootstrapError:
            return self._settle("no-answer")
        return "done" if outcome.result == "done" else self._settle("not-finished")

    def _confirm_no_copy(self) -> None:
        """Ask the service right now. The key may be made or reused only while no copy is pending
        or enrolled. An answer that doesn't come counts as a copy being there."""
        try:
            self._by_field(self.client.capabilities().first_passkey)
        except BootstrapError:
            raise self._no_answer("capabilities") from None

    def _settle(self, notice: str) -> str:
        """Ask the service once after a confirmation without a final answer. `notice` is the
        confirmation's, and it stays when the answer is `pending` or missing."""
        return "done" if self._result() == "done" else notice

    def _press(self) -> str:
        answer = self._result()
        if answer is None:
            return "no-answer-result"
        return "done" if answer == "done" else self._resend()

    def _resend(self) -> str:
        self._check_time()
        try:
            outcome = self.client.confirm(self.session, self.shown, self.version, self.copy)
        except UnknownSession:
            raise self._fail("ended-after-unknown", UNKNOWN_RESULT_LINE) from None
        except (NotAuthorized, Refused):
            if self._result() == "done":
                return "done"
            raise self._fail("confirm-refused-repeat",
                             "the service refused a repeated confirmation") from None
        except BootstrapError:
            return "no-answer"
        return "done" if outcome.result == "done" else "not-finished"

    def _result(self) -> str | None:
        """Ask the service once: `done`, `pending`, or None when no usable answer came. A call
        that comes after the deadline ends the step first."""
        self._check_time()
        try:
            return self.client.result(self.session)
        except UnknownSession:
            raise self._fail("ended-after-unknown", UNKNOWN_RESULT_LINE) from None
        except BootstrapError:
            return None
