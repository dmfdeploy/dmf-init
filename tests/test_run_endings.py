"""The step endings a run keeps and hands to a retry (part 2c3).

The approval step ends with a word, and the finish screen needs that word after a retry of a
later step. A run keeps the words in `step_reasons()`, writes them into the resume cursor and
hands them to the retry's new run, which sends them once as the `earlier` event.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_retry import _authenticate, _make_env_on_disk, _seed_current_download

from dmf_init.main import (
    _resume_cursor_path,
    create_app,
    make_resume_journal_fn,
)
from dmf_init.orchestrate import (
    BootstrapRun,
    CheckpointStep,
    CommandStep,
    PauseStep,
    Step,
    TaskFailed,
    TaskOutcome,
    TaskStep,
    run_worker,
)
from dmf_init.settings import Settings

APPROVAL = "approval-first-passkey"
ENV_ID = "sandbox-alpha"
PASSPHRASE = "correct horse battery staple"


class FakeExecutor:
    """Ends every command with code 0, except the steps named in `fail`."""

    def __init__(self, fail: set[str] = frozenset()) -> None:
        self.fail = fail

    def run(self, step: CommandStep) -> Iterator[tuple[str, int | None]]:
        yield ("", 1 if step.id in self.fail else 0)


def _task(word: str = "enrolled", status: str = "ok") -> Callable[[BootstrapRun], TaskOutcome]:
    def run(_run: BootstrapRun) -> TaskOutcome:
        return TaskOutcome(status, word)

    return run


def _graph(task: Callable[[BootstrapRun], TaskOutcome] | None = None) -> list[Step]:
    return [
        CommandStep(id="pre-seed", argv=["ignored"]),
        CheckpointStep(id="checkpoint-2", n=2),
        PauseStep(id="checkpoint-2-export-gate", title="Save recovery bundle"),
        CommandStep(id="unseal", argv=["ignored"]),
        CommandStep(id="post-seed", argv=["ignored"]),
        TaskStep(APPROVAL, task or _task()),
        PauseStep(id="passkey", title="Complete passkey enrollment"),
        CommandStep(id="verify", argv=["ignored"]),
        CheckpointStep(id="checkpoint-3", n=3),
    ]


def _run_to_end(run: BootstrapRun, fail: set[str]) -> BootstrapRun:
    run.executor = FakeExecutor(fail)
    worker = threading.Thread(target=run_worker, args=(run,), daemon=True)
    worker.start()
    worker.join(timeout=5)
    assert not worker.is_alive()
    return run


def _events(run: BootstrapRun, name: str) -> list[dict[str, Any]]:
    return [e for e in list(run.events) if e["event"] == name]


# ─── the run's own record ────────────────────────────────────────────────────


def test_step_reasons_holds_the_task_steps_word_after_its_ending() -> None:
    run = BootstrapRun(run_id="r", steps=[TaskStep(APPROVAL, _task("enrolled"))])
    _run_to_end(run, set())
    assert run.step_reasons() == {APPROVAL: "enrolled"}


def test_step_reasons_holds_the_word_of_a_task_step_that_stopped_the_run() -> None:
    def cancelled(_run: BootstrapRun) -> TaskOutcome:
        raise TaskFailed("cancelled")

    run = BootstrapRun(run_id="r", steps=[TaskStep(APPROVAL, cancelled)])
    _run_to_end(run, set())
    assert run.step_reasons() == {APPROVAL: "cancelled"}


def test_step_reasons_adds_nothing_for_a_command_step() -> None:
    run = BootstrapRun(run_id="r", steps=[CommandStep(id="verify", argv=["ignored"])])
    _run_to_end(run, set())
    assert [e["status"] for e in _events(run, "step_complete")] == ["ok"]
    assert run.step_reasons() == {}


def test_step_reasons_joins_the_handed_on_map_with_the_run_own_endings() -> None:
    run = BootstrapRun(
        run_id="r",
        steps=[TaskStep(APPROVAL, _task("enrolled"))],
        earlier={"other": "word"},
    )
    _run_to_end(run, set())
    assert run.step_reasons() == {"other": "word", APPROVAL: "enrolled"}


def test_step_reasons_lets_an_own_ending_override_a_handed_on_one() -> None:
    run = BootstrapRun(
        run_id="r",
        steps=[TaskStep(APPROVAL, _task("approval-page-missing", "skipped"))],
        earlier={APPROVAL: "cancelled"},
    )
    _run_to_end(run, set())
    assert run.step_reasons() == {APPROVAL: "approval-page-missing"}


def test_step_reasons_holds_only_non_empty_words() -> None:
    run = BootstrapRun(run_id="r", steps=[])
    run.emit({"event": "step_complete", "step": "a", "status": "ok", "reason": ""})
    run.emit({"event": "step_complete", "step": "b", "status": "ok", "reason": "word"})
    assert run.step_reasons() == {"b": "word"}


# ─── the cursor on disk ──────────────────────────────────────────────────────


def _journalled(tmp_path: Path, steps: list[Step], fail: set[str], **options: Any) -> BootstrapRun:
    ctx = SimpleNamespace(data_root=tmp_path, env_id=ENV_ID)
    run = BootstrapRun(
        run_id="r", steps=steps, env_id=ENV_ID, journal_fn=make_resume_journal_fn(ctx), **options
    )
    return _run_to_end(run, fail)


def test_the_cursor_holds_the_step_reasons_after_an_error(tmp_path: Path) -> None:
    steps = [TaskStep(APPROVAL, _task("enrolled")), CommandStep(id="verify", argv=["ignored"])]
    _journalled(tmp_path, steps, {"verify"})
    cursor = json.loads(_resume_cursor_path(tmp_path, ENV_ID).read_text())
    assert cursor["step_reasons"] == {APPROVAL: "enrolled"}
    assert cursor["failed_step_id"] == "verify"


def test_the_cursor_holds_the_word_of_the_task_step_that_stopped_the_run(tmp_path: Path) -> None:
    def cancelled(_run: BootstrapRun) -> TaskOutcome:
        raise TaskFailed("cancelled")

    _journalled(tmp_path, [TaskStep(APPROVAL, cancelled)], set())
    cursor = json.loads(_resume_cursor_path(tmp_path, ENV_ID).read_text())
    assert cursor["step_reasons"] == {APPROVAL: "cancelled"}
    assert cursor["failed_step_id"] == APPROVAL


def test_a_new_runs_cursor_holds_only_its_own_endings(tmp_path: Path) -> None:
    path = _resume_cursor_path(tmp_path, ENV_ID)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"final_status": "error", "step_reasons": {"old": "word"}}))
    steps = [TaskStep(APPROVAL, _task("approval-page-missing", "skipped")),
             CommandStep(id="verify", argv=["ignored"])]
    _journalled(tmp_path, steps, {"verify"})
    assert json.loads(path.read_text())["step_reasons"] == {APPROVAL: "approval-page-missing"}


# ─── the retry route ─────────────────────────────────────────────────────────


def _app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail: set[str] | None = None,
    task: Callable[[BootstrapRun], TaskOutcome] | None = None,
) -> tuple[Any, TestClient, Path]:
    """An app whose retry runs the real worker over a fake executor. `fail` names the commands
    that end with an error. With no `fail`, the worker doesn't run and the run is kept."""
    data_root = tmp_path / "data"
    env_dir, _ = _make_env_on_disk(data_root, ENV_ID)
    (env_dir / "openbao-keys.json").write_text("{}", encoding="utf-8")
    app = create_app(Settings(data_root=data_root, tls_enabled=False))
    client = TestClient(app)
    _authenticate(client, app)
    _seed_current_download(app, ENV_ID)
    monkeypatch.setattr("dmf_init.main.build_bootstrap_steps", lambda ctx, **_: _graph(task))
    monkeypatch.setattr("dmf_init.main.make_checkpoint_fn", lambda ctx: lambda run, n: {})

    def worker(run: BootstrapRun) -> None:
        if fail is not None:
            run.executor = FakeExecutor(fail)
            run_worker(run)

    monkeypatch.setattr("dmf_init.main.run_worker", worker)
    return app, client, data_root


def _write_cursor(data_root: Path, failed: str, **extra: Any) -> Path:
    path = data_root / "runs" / ENV_ID / "resume.json"
    path.write_text(json.dumps({
        "schema_version": 1, "env_id": ENV_ID, "run_id": "gone", "failed_step_id": failed,
        "setup_request_gate": False, "final_status": "error", "finished_at": 1.0, **extra,
    }), encoding="utf-8")
    return path


def _failed_run(app: Any, failed: str, endings: dict[str, str]) -> str:
    steps = _graph()
    run = BootstrapRun(run_id="failed-1", steps=steps, env_id=ENV_ID, setup_request_gate=False)
    run.emit({"event": "run_start", "run_id": "failed-1", "steps": [s.id for s in steps]})
    for step, word in endings.items():
        run.emit({"event": "step_complete", "step": step, "status": "ok", "reason": word})
    run.failed_step_id = failed
    run.emit({"event": "error", "step": failed, "error": "command exited 1"}, terminal=True)
    with app.state.bootstrap_lock:
        app.state.bootstrap_runs["failed-1"] = run
    return "failed-1"


def _retry(client: TestClient, **ref: str) -> Any:
    return client.post("/api/bootstrap/retry", json={**ref, "passphrase": PASSPHRASE})


def _wait_done(app: Any) -> None:
    deadline = time.monotonic() + 5
    while ENV_ID in app.state.active_runs:
        assert time.monotonic() < deadline
        time.sleep(0.005)


def _new_run(app: Any, response: Any) -> BootstrapRun:
    _wait_done(app)
    return app.state.bootstrap_runs[response.json()["run_id"]]


def _first_two(run: BootstrapRun) -> list[str]:
    return [e["event"] for e in list(run.events)[:2]]


def test_a_retry_from_memory_hands_the_endings_on_and_streams_them_after_run_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client, _ = _app(tmp_path, monkeypatch, fail={"verify"})
    run_id = _failed_run(app, "verify", {APPROVAL: "enrolled"})
    new = _new_run(app, _retry(client, run_id=run_id))
    assert new.earlier == {APPROVAL: "enrolled"}
    assert _first_two(new) == ["run_start", "earlier"]
    assert _events(new, "earlier") == [{"event": "earlier", "reasons": {APPROVAL: "enrolled"}}]


def test_a_retry_from_the_cursor_hands_the_endings_on_and_streams_them_after_run_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client, data_root = _app(tmp_path, monkeypatch, fail={"verify"})
    _write_cursor(data_root, "verify", step_reasons={APPROVAL: "enrolled"})
    new = _new_run(app, _retry(client, env_id=ENV_ID))
    assert new.earlier == {APPROVAL: "enrolled"}
    assert _first_two(new) == ["run_start", "earlier"]
    assert _events(new, "earlier") == [{"event": "earlier", "reasons": {APPROVAL: "enrolled"}}]


def test_a_retry_of_the_approval_step_itself_sends_no_earlier_event_and_its_new_word_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client, _ = _app(tmp_path, monkeypatch, fail={"verify"})
    run_id = _failed_run(app, APPROVAL, {APPROVAL: "cancelled"})
    new = app.state.bootstrap_runs[_retry(client, run_id=run_id).json()["run_id"]]
    deadline = time.monotonic() + 5
    while not _events(new, "pause"):  # the run then waits at the passkey pause
        assert time.monotonic() < deadline
        time.sleep(0.005)
    assert new.earlier == {APPROVAL: "cancelled"}
    assert _events(new, "earlier") == []
    assert new.step_reasons() == {APPROVAL: "enrolled"}


def test_the_retry_cursor_holds_the_handed_on_endings_so_a_second_retry_hands_them_on_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client, data_root = _app(tmp_path, monkeypatch, fail={"verify"})
    _write_cursor(data_root, "verify", step_reasons={APPROVAL: "enrolled"})
    _new_run(app, _retry(client, env_id=ENV_ID))
    cursor = json.loads(_resume_cursor_path(data_root, ENV_ID).read_text())
    assert cursor["step_reasons"] == {APPROVAL: "enrolled"}
    second = _new_run(app, _retry(client, env_id=ENV_ID))
    assert _first_two(second) == ["run_start", "earlier"]
    assert second.earlier == {APPROVAL: "enrolled"}


def test_a_second_retry_in_the_same_page_hands_the_union_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client, _ = _app(tmp_path, monkeypatch, fail={"verify"})
    run_id = _failed_run(app, "verify", {APPROVAL: "enrolled"})
    first = _new_run(app, _retry(client, run_id=run_id))
    second = _new_run(app, _retry(client, run_id=first.run_id))
    assert second.earlier == {APPROVAL: "enrolled"}
    assert _events(second, "earlier") == [{"event": "earlier", "reasons": {APPROVAL: "enrolled"}}]


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"step_reasons": ["enrolled"]},
        {"step_reasons": {APPROVAL: 7}},
        {"step_reasons": {APPROVAL: ""}},
        {"step_reasons": "enrolled"},
        {"step_reasons": None},
    ],
    ids=["no-key", "list", "number-value", "empty-value", "text", "null"],
)
def test_a_cursor_without_a_usable_map_gives_no_earlier_event_and_no_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: dict[str, Any]
) -> None:
    app, client, data_root = _app(tmp_path, monkeypatch, fail={"verify"})
    _write_cursor(data_root, "verify", **extra)
    response = _retry(client, env_id=ENV_ID)
    assert response.status_code == 200
    new = _new_run(app, response)
    assert new.earlier == {}
    assert _events(new, "earlier") == []


def test_a_retry_before_the_approval_step_sends_no_earlier_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client, data_root = _app(tmp_path, monkeypatch, fail={"post-seed"})
    _write_cursor(data_root, "post-seed", step_reasons={})
    new = _new_run(app, _retry(client, env_id=ENV_ID))
    assert _events(new, "earlier") == []


def test_a_refused_retry_starts_no_run_and_sends_no_earlier_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client, _ = _app(tmp_path, monkeypatch, fail={"verify"})
    run_id = _failed_run(app, "verify", {APPROVAL: "enrolled"})
    with app.state.bootstrap_lock:
        app.state.active_runs[ENV_ID] = "other"
    before = set(app.state.bootstrap_runs)
    response = _retry(client, run_id=run_id)
    assert response.status_code == 409
    assert set(app.state.bootstrap_runs) == before


@pytest.mark.parametrize("with_key", [False, True], ids=["without-key", "with-key"])
def test_a_retry_starts_at_the_same_step_with_and_without_the_map_in_the_cursor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_key: bool
) -> None:
    app, client, data_root = _app(tmp_path, monkeypatch)
    extra = {"step_reasons": {APPROVAL: "enrolled"}} if with_key else {}
    _write_cursor(data_root, "verify", **extra)
    response = _retry(client, env_id=ENV_ID)
    assert response.status_code == 200
    run = app.state.bootstrap_runs[response.json()["run_id"]]
    assert [s.id for s in run.steps] == ["bao-preflight", "verify", "checkpoint-3"]
