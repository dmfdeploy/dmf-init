"""The route that shows the first enrollment's link and code while the install step runs
(row D11, part 2b2)."""

import threading

import pytest
from fastapi.testclient import TestClient

from dmf_init.approval.first_step import EnrollmentRecord
from dmf_init.main import create_app
from dmf_init.orchestrate import BootstrapRun, TaskOutcome, TaskStep, run_worker
from dmf_init.settings import Settings

LINK = "https://approve.example.test/#AAAAAAAAAAAAAAAAAAAAAA.first"
CODE = "CODE-FAKE-1"
PRINT = "ABCD EFGH IJKL MNOP"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def parts(tmp_path):
    app = create_app(Settings(data_root=tmp_path / "data", tls_enabled=False))
    client = TestClient(app)
    token = app.state.launch_token_state.token
    assert client.get(f"/?token={token}", follow_redirects=False).status_code in {302, 307}
    return app, client


def add_run(app, record=None) -> BootstrapRun:
    run = BootstrapRun(run_id="r1", steps=[])
    run.task_data = record
    app.state.bootstrap_runs["r1"] = run
    return run


def record_with(clock, **fields) -> EnrollmentRecord:
    return EnrollmentRecord(LINK, CODE, deadline=clock.now + 600, clock=clock, **fields)


def test_a_call_without_a_session_gets_401(tmp_path):
    app = create_app(Settings(data_root=tmp_path / "data", tls_enabled=False))
    add_run(app, EnrollmentRecord(LINK, CODE, 1.0, Clock()))
    response = TestClient(app).get("/api/bootstrap/enrollment/r1")
    assert response.status_code == 401
    assert CODE not in response.text


def test_an_unknown_run_gets_404(parts):
    _, client = parts
    assert client.get("/api/bootstrap/enrollment/nope").status_code == 404


def test_a_run_whose_step_has_no_record_yet_gets_404(parts):
    app, client = parts
    add_run(app)
    assert client.get("/api/bootstrap/enrollment/r1").status_code == 404


def test_a_run_whose_step_has_ended_gets_404(parts, clock):
    app, client = parts

    def task(run):
        run.task_data = record_with(clock)
        return TaskOutcome("ok", "enrolled")

    run = BootstrapRun(run_id="r1", steps=[TaskStep("task", task)])
    app.state.bootstrap_runs["r1"] = run
    worker = threading.Thread(target=run_worker, args=(run,), daemon=True)
    worker.start()
    worker.join(timeout=5)
    assert run.terminal
    assert client.get("/api/bootstrap/enrollment/r1").status_code == 404


def test_the_waiting_stage_has_no_fingerprint(parts, clock):
    app, client = parts
    add_run(app, record_with(clock))
    body = client.get("/api/bootstrap/enrollment/r1").json()
    assert body == {"stage": "waiting", "link": LINK, "code": CODE, "seconds_left": 600,
                    "notice": "none"}


def test_the_compare_stage_has_the_fingerprint_and_the_notice(parts, clock):
    app, client = parts
    add_run(app, record_with(clock, stage="compare", fingerprint=PRINT, notice="not-finished"))
    body = client.get("/api/bootstrap/enrollment/r1").json()
    assert body == {"stage": "compare", "link": LINK, "code": CODE, "seconds_left": 600,
                    "notice": "not-finished", "fingerprint": PRINT}


def test_the_answers_carry_cache_control_no_store(parts, clock):
    app, client = parts
    add_run(app, record_with(clock))
    assert client.get("/api/bootstrap/enrollment/r1").headers["Cache-Control"] == "no-store"
    assert client.get("/api/bootstrap/enrollment/nope").headers["Cache-Control"] == "no-store"


def test_seconds_left_follows_the_injected_clock(parts, clock):
    app, client = parts
    add_run(app, record_with(clock))
    clock.now += 125.5
    assert client.get("/api/bootstrap/enrollment/r1").json()["seconds_left"] == 475
    clock.now += 10_000
    assert client.get("/api/bootstrap/enrollment/r1").json()["seconds_left"] == 0


def test_the_code_and_the_fingerprint_are_in_no_repr_or_str(clock):
    record = record_with(clock, stage="compare", fingerprint=PRINT)
    for text in (repr(record), str(record), f"{record}", f"{record!r}"):
        assert CODE not in text
        assert PRINT not in text
