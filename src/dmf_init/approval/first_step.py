"""The install's first approval passkey step (row D11, part 2b2).

The step starts a first enrollment on the service, shows the link and the code through
`EnrollmentRecord`, waits for the device, checks the evidence, pauses for the person's comparison
of 16 characters and sends the confirmation. It reports each ending to the engine as a
`TaskOutcome` or a `TaskFailed` with a fixed reason word, and it emits no log line.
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
    NotAuthorized,
    Refused,
    UnknownSession,
)
from .copy_checks import check_first_credential
from .copy_seal import SealError, seal_copy
from .fingerprint import fingerprint
from .first_link import first_link
from .node_transport import NodeTransport, Runner

NO_NOTICE = "none"
INTERVAL_SECONDS = 5
LIFETIME_SECONDS = 600
# Decision 152 item 3(a): the copy holds test bytes. The step never reads the install's key file.
TEST_PLAINTEXT = b"first passkey copy: test bytes"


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


def node_client(run_remote: Runner) -> BootstrapClient:
    """A client that reaches the service through the install's node."""
    return BootstrapClient(NodeTransport(run_remote))


def run_first_step(run: BootstrapRun, client: BootstrapClient, page_name: str,
                   clock: Callable[[], float], sleep: Callable[[float], None]) -> TaskOutcome:
    return FirstEnrollment(run, client, page_name, clock, sleep).execute()


class FirstEnrollment:
    """One run of the step. `sent` records that the confirmation was handed to the client, and
    from then on its outcome may be unknown."""

    def __init__(self, run: BootstrapRun, client: BootstrapClient, page_name: str,
                 clock: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self.run, self.client, self.page_name = run, client, page_name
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
        except Exception as exc:
            word = "ended-after-unknown" if self.sent else "check-stopped"
            raise TaskFailed(word, type(exc).__name__) from None

    def _wait_for_service(self) -> None:
        while True:
            try:
                if "first-enrollment" in self.client.capabilities():
                    return
            except (NotAuthorized, Refused):
                raise TaskFailed("refused-before-confirm") from None
            except BootstrapError:
                pass
            self.run.pause(SERVICE_WAIT_PAUSE_ID, SERVICE_WAIT_PAUSE_ID, {})

    def _start(self) -> None:
        try:
            started = self.client.start()
        except (NotAuthorized, Refused):
            raise TaskFailed("refused-before-confirm") from None
        except BootstrapError:
            raise TaskFailed("no-answer-before-confirm") from None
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
                raise TaskFailed("refused-before-confirm") from None
            except Refused:
                lost = 0
            except BootstrapError:
                lost += 1
                if lost == 2:
                    raise TaskFailed("no-answer-before-confirm") from None
            self._check_time()  # the call can return after the deadline
            self.sleep(INTERVAL_SECONDS)
        raise TaskFailed("session-ended")

    def _verify(self, evidence: dict) -> None:
        try:
            self.version = evidence["registry_version"]
            if type(self.version) is not int:
                raise ValueError
            self.keys = check_first_credential(evidence, self.version)
            text = evidence["public_key"]
            point = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
            self.shown = fingerprint(self.keys[1], point, self.session)
        except (ValueError, KeyError, TypeError):
            raise TaskFailed("check-stopped") from None
        self.record.fingerprint, self.record.stage = self.shown, "compare"

    def _ended(self) -> TaskFailed:
        return TaskFailed("ended-after-unknown" if self.sent else "session-ended")

    def _unknown_session(self) -> TaskFailed:
        """The ending for a 404 before any confirmation was applied. The clock is read after the
        answer, and the deadline itself counts as passed."""
        return TaskFailed("session-ended" if self.clock() >= self.deadline else "record-ended")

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
                raise TaskFailed("cancelled")
            self._check_time()  # an answer can arrive after the pause's own timeout
            if action != ("again" if self.sent else "match"):
                continue
            step = self._press() if self.sent else self._first_send()
            if step == "done":
                return TaskOutcome("ok", "enrolled")
            self.record.notice = step

    def _first_send(self) -> str:
        try:
            self.copy = b64url(seal_copy(*self.keys, TEST_PLAINTEXT))
        except SealError:
            raise TaskFailed("check-stopped") from None
        self._check_time()  # sealing takes time, and no confirmation has gone out yet
        self.sent = True
        try:
            outcome = self.client.confirm(self.session, self.shown, self.version, self.copy)
        except UnknownSession:
            raise self._unknown_session() from None
        except NotAuthorized:
            raise TaskFailed("refused-before-confirm") from None
        except Refused:
            raise TaskFailed("confirm-refused-first") from None
        except BootstrapError:
            return self._settle("no-answer")
        return "done" if outcome.result == "done" else self._settle("not-finished")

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
            raise TaskFailed("ended-after-unknown") from None
        except (NotAuthorized, Refused):
            if self._result() == "done":
                return "done"
            raise TaskFailed("confirm-refused-repeat") from None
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
            raise TaskFailed("ended-after-unknown") from None
        except BootstrapError:
            return None
