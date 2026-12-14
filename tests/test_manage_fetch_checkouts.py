"""Manage refuses to start while a checkout is missing, and a fetch holds the env.

The Fetch repos button fetches. Manage never fetches or removes a checkout itself.
"""

from __future__ import annotations

import shutil
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from install_capabilities import write_install_capabilities
from test_install_capabilities import (
    CAPABILITY,
    _git_checkouts,
)
from test_retry import _authenticate

from dmf_init.main import create_app
from dmf_init.manage import ManageError, ManageSession
from dmf_init.repos import REPO_NAMES, StaleRuntimeReposError
from dmf_init.settings import Settings

STOP = "stop after the gate"


def _app(tmp_path: Path, base_url: str, monkeypatch: pytest.MonkeyPatch):
    app = create_app(
        Settings(data_root=tmp_path / "data", tls_enabled=False, repo_base_url=base_url)
    )
    client = TestClient(app)
    _authenticate(client, app)
    app.state.manage_sessions["s1"] = ManageSession(
        session_id="s1", env_id="sandbox-alpha", manifest=None,
        restored_artifact_name="a", age_key_path=tmp_path / "age", answers_file_path=tmp_path,
        render_dir=tmp_path, passphrase=None, last_checkpoint=0, created_at=0.0,
    )

    def stop(*_args, **_kwargs):
        raise ManageError(STOP)

    monkeypatch.setattr("dmf_init.main.build_action_run", stop)
    monkeypatch.setattr("dmf_init.main.build_doctor_run", stop)
    return app, client


def _start(client: TestClient, action: str = "rerun-playbook"):
    return client.post(
        "/api/manage/action/start", json={"session_id": "s1", "action": action}
    )


def test_present_but_stale_checkouts_still_name_the_capability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git_checkouts(tmp_path / "data")
    _, client = _app(tmp_path, (tmp_path / "none").as_uri(), monkeypatch)
    response = _start(client)
    assert response.status_code == 409
    assert CAPABILITY in response.json()["detail"]


@pytest.mark.parametrize("path", ["/api/manage/action/start", "/api/manage/doctor"])
@pytest.mark.parametrize("without_git", [False, True])
def test_some_missing_checkouts_refuse_and_remove_nothing(
    tmp_path, monkeypatch, path, without_git
) -> None:
    repos = tmp_path / "data" / "repos"
    if without_git:
        for name in REPO_NAMES:
            (repos / name).mkdir(parents=True)
        missing = ", ".join(REPO_NAMES)
    else:
        _git_checkouts(tmp_path / "data")
        shutil.rmtree(repos / REPO_NAMES[1])
        missing = REPO_NAMES[1]
    kept = repos / REPO_NAMES[0] / "local.txt"
    kept.write_text("mine")
    app, client = _app(tmp_path, (tmp_path / "none").as_uri(), monkeypatch)
    response = client.post(path, json={"session_id": "s1", "action": "rerun-playbook"})
    expected = f"Missing checkouts: {missing}. Fetch the repos first."
    assert (response.status_code, response.json()["detail"]) == (409, expected)
    assert kept.read_text() == "mine"
    assert app.state.active_runs == {}


def _fetch_held_open(app, client, monkeypatch: pytest.MonkeyPatch):
    """Start a fetch whose clone waits on an event; return (release, thread)."""
    entered, release = threading.Event(), threading.Event()

    def slow_clone(*_args, **_kwargs):
        entered.set()
        release.wait(timeout=10)
        raise StaleRuntimeReposError("stub clone ended")

    monkeypatch.setattr("dmf_init.main.ensure_runtime_repos", slow_clone)
    thread = threading.Thread(target=lambda: client.post("/api/repos/fetch", json={}))
    thread.start()
    assert entered.wait(timeout=10)
    return release, thread


def test_a_fetch_in_progress_refuses_a_run_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git_checkouts(tmp_path / "data")
    write_install_capabilities(tmp_path / "data")
    app, client = _app(tmp_path, (tmp_path / "none").as_uri(), monkeypatch)
    release, thread = _fetch_held_open(app, client, monkeypatch)
    try:
        response = _start(client)
        assert response.status_code == 409
        assert "already in progress" in response.json()["detail"]
    finally:
        release.set()
        thread.join(timeout=10)
    assert app.state.active_runs == {}


def test_a_fetch_in_progress_refuses_a_second_fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client = _app(tmp_path, (tmp_path / "none").as_uri(), monkeypatch)
    release, thread = _fetch_held_open(app, client, monkeypatch)
    try:
        response = client.post("/api/repos/fetch", json={})
        assert response.status_code == 409
        assert "fetch is already in progress" in response.json()["detail"]
    finally:
        release.set()
        thread.join(timeout=10)
    assert app.state.active_runs == {}


@pytest.mark.parametrize("path", ["/api/manage/action/start", "/api/manage/doctor"])
def test_the_checkouts_are_checked_while_the_env_is_reserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    app, client = _app(tmp_path, (tmp_path / "none").as_uri(), monkeypatch)
    seen: list[str | None] = []

    def check(_repos_root):
        seen.append(app.state.active_runs.get("sandbox-alpha"))
        return []

    monkeypatch.setattr("dmf_init.main.missing_checkouts", check)
    monkeypatch.setattr("dmf_init.main.require_install_capabilities", lambda _root: None)
    body = {"session_id": "s1", "action": "rerun-playbook"}
    assert client.post(path, json=body).status_code in (400, 409)
    assert seen and set(seen) == {"__pending__"}
    assert app.state.active_runs == {}
