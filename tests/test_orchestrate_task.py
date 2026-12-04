"""The engine's task step: how it ends, what it keeps and how it pauses (row D11, part 2b2)."""

import threading
import time

import pytest

from dmf_init.orchestrate import (
    COMPARE_PAUSE_ID,
    SERVICE_WAIT_PAUSE_ID,
    BootstrapRun,
    PauseStep,
    TaskFailed,
    TaskOutcome,
    TaskStep,
    run_worker,
)

SESSION = "SESSION-FAKE-0123456789"
CODE = "CODE-FAKE-1"


def wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("timed out waiting for condition")


def start(task, pause_ids=(), extra_steps=()):
    run = BootstrapRun(run_id="run-t", steps=[TaskStep("task", task, tuple(pause_ids)),
                                              *extra_steps])
    worker = threading.Thread(target=run_worker, args=(run,), daemon=True)
    worker.start()
    return run, worker


def finish(run, worker):
    worker.join(timeout=5)
    assert not worker.is_alive()
    return run.events


def pauses(run):
    return [e for e in list(run.events) if e["event"] == "pause"]


def resume_when_waiting(run, pause_id, payload, count):
    wait_for(lambda: len([e for e in list(run.events) if e["event"] == "pause"]) >= count)
    run.resume(pause_id, payload)


def ok(run):
    run.task_data = "held"
    return TaskOutcome("ok", "enrolled")


def skipped(run):
    run.task_data = "held"
    return TaskOutcome("skipped", "approval-page-missing")


def failed(run):
    run.task_data = "held"
    raise TaskFailed("cancelled")


def unexpected(run):
    run.task_data = "held"
    raise ValueError(f"{SESSION} {CODE}")


ENDINGS = [
    (ok, "ok", "enrolled"),
    (skipped, "skipped", "approval-page-missing"),
    (failed, "error", "cancelled"),
    (unexpected, "error", "task-stopped"),
]


@pytest.mark.parametrize(("task", "status", "reason"), ENDINGS)
def test_a_task_ends_with_a_status_and_a_reason_word(task, status, reason):
    run, worker = start(task)
    events = finish(run, worker)
    assert events[1] == {"event": "step_start", "step": "task", "index": 0, "kind": "task"}
    assert events[2] == {"event": "step_complete", "step": "task", "status": status,
                         "reason": reason}
    assert (run.failed_step_id == "task") is (status == "error")
    assert events[-1]["event"] == ("error" if status == "error" else "complete")
    assert run.terminal


@pytest.mark.parametrize(("task", "status", "reason"), ENDINGS[2:])
def test_a_failed_task_ends_the_run_with_the_reason_word(task, status, reason):
    run, worker = start(task)
    final = finish(run, worker)[-1]
    assert final["event"] == "error"
    assert (final["step"], final["error"]) == ("task", reason)
    assert run.final_status == "error"


@pytest.mark.parametrize(("task", "status", "reason"), ENDINGS)
def test_task_data_is_none_after_each_ending(task, status, reason):
    run, worker = start(task)
    finish(run, worker)
    assert run.task_data is None


def test_a_task_failure_that_names_an_exception_class_reports_the_class_only():
    def task(run):
        raise TaskFailed("check-stopped", "KeyError")

    run, worker = start(task)
    assert finish(run, worker)[-1] == {"event": "error", "step": "task", "error": "check-stopped",
                                       "exception": "KeyError"}


def test_wipe_secrets_clears_task_data():
    run = BootstrapRun(run_id="run-w", steps=[])
    run.task_data = "held"
    run.wipe_secrets()
    assert run.task_data is None


def test_an_unexpected_exception_puts_its_text_in_no_event():
    run, worker = start(unexpected)
    events = finish(run, worker)
    assert events[-1] == {"event": "error", "step": "task", "error": "task-stopped",
                          "exception": "ValueError"}
    assert SESSION not in str(events)
    assert CODE not in str(events)


def test_a_task_pauses_twice_on_one_id_and_each_resume_works():
    answers = []

    def task(run):
        answers.append(run.pause(COMPARE_PAUSE_ID, "Compare", {}))
        answers.append(run.pause(COMPARE_PAUSE_ID, "Compare", {}))
        return TaskOutcome("ok", "enrolled")

    run, worker = start(task, [COMPARE_PAUSE_ID])
    resume_when_waiting(run, COMPARE_PAUSE_ID, {"action": "again"}, 1)
    resume_when_waiting(run, COMPARE_PAUSE_ID, {"action": "match"}, 2)
    events = finish(run, worker)
    assert answers == [{"action": "again"}, {"action": "match"}]
    assert events[-1]["event"] == "complete"
    assert [e["event"] for e in events].count("pause") == 2


def test_a_pause_with_a_timeout_returns_none_at_the_bound():
    answers = []

    def task(run):
        answers.append(run.pause(COMPARE_PAUSE_ID, "Compare", {}, timeout=0.01))
        return TaskOutcome("ok", "enrolled")

    run, worker = start(task, [COMPARE_PAUSE_ID])
    finish(run, worker)
    assert answers == [None]
    assert run.waiting_pause is None


@pytest.mark.parametrize("payload", [{}, None, {"action": "yes"}, {"action": "match", "x": 1},
                                     {"action": ["match"]}, {"other": "match"}])
def test_the_compare_pause_refuses_a_payload_that_is_not_one_action(payload):
    def task(run):
        run.pause(COMPARE_PAUSE_ID, "Compare", {})
        return TaskOutcome("ok", "enrolled")

    run, worker = start(task, [COMPARE_PAUSE_ID])
    wait_for(lambda: pauses(run))
    with pytest.raises(ValueError, match="one action"):
        run.resume(COMPARE_PAUSE_ID, payload)
    assert run.is_waiting_on(COMPARE_PAUSE_ID)
    run.resume(COMPARE_PAUSE_ID, {"action": "match"})
    finish(run, worker)


@pytest.mark.parametrize("action", ["match", "cancel", "again"])
def test_the_compare_pause_takes_each_of_its_three_actions(action):
    answers = []

    def task(run):
        answers.append(run.pause(COMPARE_PAUSE_ID, "Compare", {}))
        return TaskOutcome("ok", "enrolled")

    run, worker = start(task, [COMPARE_PAUSE_ID])
    resume_when_waiting(run, COMPARE_PAUSE_ID, {"action": action}, 1)
    finish(run, worker)
    assert answers == [{"action": action}]


def test_the_wait_pause_takes_an_empty_payload_and_refuses_a_field():
    def task(run):
        run.pause(SERVICE_WAIT_PAUSE_ID, "Wait", {})
        return TaskOutcome("ok", "enrolled")

    run, worker = start(task, [SERVICE_WAIT_PAUSE_ID])
    wait_for(lambda: pauses(run))
    with pytest.raises(ValueError, match="no payload"):
        run.resume(SERVICE_WAIT_PAUSE_ID, {"action": "match"})
    run.resume(SERVICE_WAIT_PAUSE_ID, None)
    finish(run, worker)


def test_a_task_pause_refuses_a_resume_while_the_run_is_not_waiting_on_it():
    release = threading.Event()

    def task(run):
        release.wait(timeout=5)
        run.pause(SERVICE_WAIT_PAUSE_ID, "Wait", {})
        return TaskOutcome("ok", "enrolled")

    run, worker = start(task, [SERVICE_WAIT_PAUSE_ID])
    with pytest.raises(ValueError, match="not waiting"):
        run.resume(SERVICE_WAIT_PAUSE_ID, {})
    release.set()
    resume_when_waiting(run, SERVICE_WAIT_PAUSE_ID, {}, 1)
    finish(run, worker)


def test_a_resume_that_arrives_before_a_pause_step_is_reached_is_kept():
    gate = threading.Event()

    def task(run):
        gate.wait(timeout=5)
        return TaskOutcome("ok", "enrolled")

    run, worker = start(task, extra_steps=[PauseStep(id="later", title="Later")])
    run.resume("later")
    gate.set()
    assert finish(run, worker)[-1]["event"] == "complete"
