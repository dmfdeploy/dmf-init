from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from .redaction import redact_text

SETUP_REQUEST_PAUSE_ID = "setup-request"
SETUP_REQUEST_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SERVICE_WAIT_PAUSE_ID = "approval-service-wait"
COMPARE_PAUSE_ID = "approval-compare"
COMPARE_ACTIONS = frozenset({"match", "cancel", "again"})


@dataclass(frozen=True)
class CommandStep:
    id: str
    argv: list[str]
    cwd: Path | None = None
    env: dict[str, str] | None = None
    setup_request_pause_id: str | None = None


@dataclass(frozen=True)
class CheckpointStep:
    id: str
    n: int


@dataclass(frozen=True)
class PauseStep:
    id: str
    title: str
    payload_fn: Callable[[BootstrapRun], dict[str, Any]] | None = None


@dataclass(frozen=True)
class TaskOutcome:
    """How a task step ended without failing: status `ok` or `skipped`, and a fixed reason word."""

    status: str
    reason: str


class TaskFailed(Exception):
    """A task step's own ending with an error. `reason` is a fixed word. `exception` is the class
    name of an exception the step turned into this ending, and it is all the run reports of it."""

    def __init__(self, reason: str, exception: str | None = None) -> None:
        super().__init__(reason)
        self.reason, self.exception = reason, exception


@dataclass(frozen=True)
class TaskStep:
    """A step that runs a function in the worker. The function may pause the run on each id of
    `pause_ids` through `BootstrapRun.pause`, as often as it needs."""

    id: str
    run: Callable[[BootstrapRun], TaskOutcome]
    pause_ids: tuple[str, ...] = ()


Step = CommandStep | CheckpointStep | PauseStep | TaskStep


class CommandExecutor(Protocol):
    def run(self, step: CommandStep) -> Iterator[tuple[str, int | None]]: ...


class SubprocessExecutor:
    def run(self, step: CommandStep) -> Iterator[tuple[str, int | None]]:
        env = os.environ.copy()
        # Never inherit a caller-supplied receipt id. Only the in-memory
        # pause payload may add this value to the gated configure step.
        env.pop("DMF_SETUP_REQUEST_ID", None)
        if step.env:
            env.update(step.env)
        proc = subprocess.Popen(
            step.argv,
            cwd=step.cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            yield raw_line.rstrip("\n"), None
        yield "", proc.wait()


def _redact_value(value: Any, secrets: Iterable[str]) -> Any:
    if isinstance(value, str):
        return redact_text(value, secrets)
    if isinstance(value, dict):
        return {key: _redact_value(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_value(item, secrets) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item, secrets) for item in value)
    return value


@dataclass
class BootstrapRun:
    run_id: str
    steps: list[Step]
    env_id: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    cond: threading.Condition = field(default_factory=threading.Condition)
    secrets: set[str] = field(default_factory=set)
    pauses: dict[str, threading.Event] = field(init=False)
    pause_payloads: dict[str, dict[str, Any]] = field(default_factory=dict)
    # The pause the worker is blocked on right now, set before the pause event
    # is emitted. Lets the server refuse to resume a pause the run has not
    # reached yet.
    waiting_pause: str | None = None
    terminal: bool = False
    final_status: str | None = None
    passphrase: str | None = None
    executor: CommandExecutor = field(default_factory=SubprocessExecutor)
    checkpoint_fn: Callable[[BootstrapRun, int], dict[str, Any]] | None = None
    # Best-effort persistence hook invoked once the run reaches a terminal
    # state (complete or error). Lets the caller record the resume cursor
    # (failed step id) to disk so a GC'd / restarted run stays resumable.
    journal_fn: Callable[[BootstrapRun], None] | None = None
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    failed_step_id: str | None = None
    # The gate mode this run's step list was built with. The journal records it
    # because the graph order depends on it, so a retry in another mode could
    # slice past a step that never ran. None means unknown.
    setup_request_gate: bool | None = None
    # What a running task step shares with the server. The worker sets it to None when the step
    # ends, whatever the ending.
    task_data: Any = field(default=None, repr=False)
    repeatable_pauses: frozenset[str] = field(init=False)
    # Endings (step id to reason word) that an earlier run of the same env handed on.
    earlier: dict[str, str] = field(default_factory=dict)

    def step_reasons(self) -> dict[str, str]:
        """The handed-on endings joined with this run's own. An own ending wins."""
        with self.cond:
            own = [e for e in self.events if e.get("event") == "step_complete"]
        joined = dict(self.earlier)
        joined.update({e["step"]: e["reason"] for e in own if e.get("reason")})
        return joined

    def __post_init__(self) -> None:
        self.pauses = {
            step.id: threading.Event()
            for step in self.steps
            if isinstance(step, PauseStep)
        }
        task_pauses = [i for s in self.steps if isinstance(s, TaskStep) for i in s.pause_ids]
        self.pauses.update({pause_id: threading.Event() for pause_id in task_pauses})
        self.repeatable_pauses = frozenset(task_pauses)

    def __repr__(self) -> str:
        return (
            f"BootstrapRun(run_id={self.run_id!r}, terminal={self.terminal!r}, "
            f"final_status={self.final_status!r})"
        )

    __str__ = __repr__

    def add_secret(self, value: str | None) -> None:
        if not value:
            return
        with self.cond:
            self.secrets.add(value)

    def emit(self, event: dict[str, Any], *, terminal: bool = False) -> None:
        with self.cond:
            ev = _redact_value(dict(event), self.secrets)
            self.events.append(ev)
            if terminal:
                self.terminal = True
                self.final_status = ev["event"]
                self.finished_at = time.time()
            self.cond.notify_all()
        # Persist the resume cursor outside the lock — journaling is
        # best-effort and must never crash the worker or stall streaming.
        if terminal and self.journal_fn is not None:
            try:
                self.journal_fn(self)
            except Exception:  # pragma: no cover - defensive: disk hiccup
                pass

    def wipe_secrets(self) -> None:
        with self.cond:
            self.passphrase = None
            self.secrets.clear()
            self.task_data = None

    def is_waiting_on(self, pause_id: str) -> bool:
        with self.cond:
            return self.waiting_pause == pause_id and not self.pauses[pause_id].is_set()

    def resume(self, pause_id: str, payload: dict[str, Any] | None = None) -> None:
        with self.cond:
            if pause_id not in self.pauses:
                raise KeyError(pause_id)
            pause_event = self.pauses[pause_id]
            if pause_event.is_set():
                raise ValueError(f"pause already resumed: {pause_id}")
            _check_payload(pause_id, payload)
            if pause_id in self.repeatable_pauses and self.waiting_pause != pause_id:
                raise ValueError(f"the run is not waiting on '{pause_id}'")
            self.pause_payloads[pause_id] = payload or {}
            pause_event.set()
            self.cond.notify_all()

    def pause(
        self,
        pause_id: str,
        title: str,
        payload: dict[str, Any],
        timeout: float | None = None,
    ) -> dict[str, Any] | None:
        """Pause the run until a resume or the timeout. Return the resume's payload, or None at
        the timeout. A pause of a task step can repeat: its event is cleared after each wait."""
        with self.cond:
            self.waiting_pause = pause_id
        self.emit({"event": "pause", "pause_id": pause_id, "title": title, "payload": payload})
        event = self.pauses[pause_id]
        event.wait(timeout)
        with self.cond:
            self.waiting_pause = None
            answered = event.is_set()
            repeatable = pause_id in self.repeatable_pauses
            if repeatable:
                answer = self.pause_payloads.pop(pause_id, {}) if answered else None
                event.clear()
            else:
                answer = self.pause_payloads.get(pause_id, {}) if answered else None
        self.emit({"event": "resume", "pause_id": pause_id})
        return answer


def _check_payload(pause_id: str, payload: dict[str, Any] | None) -> None:
    if pause_id == SETUP_REQUEST_PAUSE_ID:
        if (
            not isinstance(payload, dict)
            or set(payload) != {"request_id"}
            or not isinstance(payload.get("request_id"), str)
            or not SETUP_REQUEST_ID_RE.fullmatch(payload["request_id"])
        ):
            raise ValueError("a valid setup request id is required")
    elif pause_id == SERVICE_WAIT_PAUSE_ID:
        if payload:
            raise ValueError("this pause takes no payload")
    elif pause_id == COMPARE_PAUSE_ID and (
        not isinstance(payload, dict)
        or set(payload) != {"action"}
        or not isinstance(payload["action"], str)
        or payload["action"] not in COMPARE_ACTIONS
    ):
        raise ValueError("this pause takes one action: match, cancel or again")


def _run_task(run: BootstrapRun, step: TaskStep) -> bool:
    """Run a task step and report its ending with fixed words. Return False when it ended the
    run with an error. An exception the step didn't turn into `TaskFailed` is reported by its
    class name alone."""
    status, reason, exception = "error", "task-stopped", None
    try:
        outcome = step.run(run)
        status, reason = outcome.status, outcome.reason
    except TaskFailed as failed:
        reason, exception = failed.reason, failed.exception
    except Exception as exc:
        exception = type(exc).__name__
    finally:
        with run.cond:
            run.task_data = None
    run.emit({"event": "step_complete", "step": step.id, "status": status, "reason": reason})
    if status != "error":
        return True
    run.failed_step_id = step.id
    failure = {"event": "error", "step": step.id, "error": reason}
    if exception:
        failure["exception"] = exception
    run.emit(failure, terminal=True)
    run.wipe_secrets()
    return False


def _emit_earlier(run: BootstrapRun) -> None:
    """Send the handed-on endings for steps this run does not hold, as one event."""
    ids = {step.id for step in run.steps}
    reasons = {k: v for k, v in run.earlier.items() if k not in ids}
    if reasons:
        run.emit({"event": "earlier", "reasons": reasons})


def run_worker(run: BootstrapRun) -> None:  # noqa: C901, PLR0912, PLR0915
    try:
        run.emit(
            {
                "event": "run_start",
                "run_id": run.run_id,
                "steps": [step.id for step in run.steps],
            }
        )
        _emit_earlier(run)
        for index, step in enumerate(run.steps):
            if isinstance(step, CommandStep):
                kind = "command"
            elif isinstance(step, CheckpointStep):
                kind = "checkpoint"
            elif isinstance(step, TaskStep):
                kind = "task"
            else:
                kind = "pause"
            run.emit(
                {
                    "event": "step_start",
                    "step": step.id,
                    "index": index,
                    "kind": kind,
                }
            )
            if isinstance(step, CommandStep):
                command_step = step
                if step.setup_request_pause_id:
                    payload = run.pause_payloads.pop(step.setup_request_pause_id, None)
                    request_id = payload.get("request_id") if payload else None
                    if not isinstance(request_id, str) or not SETUP_REQUEST_ID_RE.fullmatch(
                        request_id
                    ):
                        raise ValueError("a fresh setup request id is required before configure")
                    # The task can echo its environment, and configure output is
                    # streamed and kept in error hints, so redact the id first.
                    run.add_secret(request_id)
                    command_env = dict(step.env or {})
                    command_env["DMF_SETUP_REQUEST_ID"] = request_id
                    command_step = replace(step, env=command_env)
                log_tail: list[str] = []
                for line, code in run.executor.run(command_step):
                    if code is None:
                        if line:
                            run.emit({"event": "log", "step": step.id, "line": line})
                            log_tail.append(line)
                            if len(log_tail) > 5:
                                log_tail.pop(0)
                        continue
                    if code != 0:
                        run.failed_step_id = step.id
                        hint = "\n".join(log_tail)
                        run.emit({"event": "step_complete", "step": step.id, "status": "error"})
                        run.emit(
                            {
                                "event": "error",
                                "step": step.id,
                                "error": f"command exited {code}",
                                "hint": hint,
                            },
                            terminal=True,
                        )
                        run.wipe_secrets()
                        return
                    run.emit({"event": "step_complete", "step": step.id, "status": "ok"})
            elif isinstance(step, TaskStep):
                if not _run_task(run, step):
                    return
            elif isinstance(step, CheckpointStep):
                info = run.checkpoint_fn(run, step.n) if run.checkpoint_fn else {}
                run.emit({"event": "checkpoint", "n": step.n, **info})
                run.emit({"event": "step_complete", "step": step.id, "status": "ok"})
            else:
                run.pause(step.id, step.title, step.payload_fn(run) if step.payload_fn else {})
                run.emit({"event": "step_complete", "step": step.id, "status": "ok"})
        checkpoints = [step.n for step in run.steps if isinstance(step, CheckpointStep)]
        run.emit(
            {
                "event": "complete",
                "run_id": run.run_id,
                "checkpoints": checkpoints,
            },
            terminal=True,
        )
        run.wipe_secrets()
    except Exception as exc:  # pragma: no cover - defensive safety net
        run.emit({"event": "error", "error": str(exc)}, terminal=True)
        run.wipe_secrets()


def stream_events(run: BootstrapRun, start_index: int = 0) -> Iterator[str]:
    i = start_index
    while True:
        with run.cond:
            # bind i as a default arg so the predicate captures this iteration's
            # cursor value (it is evaluated synchronously here, but the bind keeps
            # it correct and silences B023).
            run.cond.wait_for(
                lambda i=i: len(run.events) > i or run.terminal, timeout=0.5
            )
            batch = run.events[i:]
            i = len(run.events)
            done = run.terminal
        for ev in batch:
            yield json.dumps(ev, separators=(",", ":")) + "\n"
            if ev["event"] in ("complete", "error"):
                return
        if done and not batch:
            return


def build_demo_steps() -> list[Step]:
    return [
        CommandStep(
            id="demo-start",
            argv=["/bin/sh", "-lc", "printf 'bootstrap demo start\\n'"],
        ),
        PauseStep(
            id="demo-pause",
            title="Acknowledge demo bootstrap",
            payload_fn=lambda run: {"run_id": run.run_id},
        ),
        CommandStep(
            id="demo-finish",
            argv=["/bin/sh", "-lc", "printf 'bootstrap demo complete\\n'"],
        ),
    ]
