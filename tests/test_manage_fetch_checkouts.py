"""Manage fetches the component checkouts when none are present.

A launcher that has just started holds no checkouts. The first playbook rerun or
doctor run through Manage fetches them, as the create flow does, and says so when it
cannot.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from install_capabilities import write_install_capabilities
from test_install_capabilities import (
    CAPABILITY,
    MARKER_PATH,
    _git_checkouts,
    _remotes,
)
from test_retry import _authenticate

from dmf_init.main import create_app
from dmf_init.manage import ManageError, ManageSession
from dmf_init.repos import REPO_NAMES, missing_checkouts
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


@pytest.mark.parametrize("path", ["/api/manage/action/start", "/api/manage/doctor"])
def test_missing_checkouts_are_fetched_then_the_request_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    remotes = _remotes(tmp_path, {MARKER_PATH: f"{CAPABILITY}\n"})
    _, client = _app(tmp_path, remotes.as_uri(), monkeypatch)
    body = {"session_id": "s1", "action": "rerun-playbook"}
    response = client.post(path, json=body)
    assert response.json()["detail"] == STOP
    assert missing_checkouts(tmp_path / "data" / "repos") == []


def test_present_but_stale_checkouts_still_name_the_capability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git_checkouts(tmp_path / "data")
    _, client = _app(tmp_path, (tmp_path / "none").as_uri(), monkeypatch)
    response = _start(client)
    assert response.status_code == 409
    assert CAPABILITY in response.json()["detail"]


def test_present_current_checkouts_are_not_fetched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git_checkouts(tmp_path / "data")
    write_install_capabilities(tmp_path / "data")
    _, client = _app(tmp_path, (tmp_path / "none").as_uri(), monkeypatch)
    assert _start(client).json()["detail"] == STOP


def test_failed_fetch_says_the_fetch_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, client = _app(tmp_path, (tmp_path / "none").as_uri(), monkeypatch)
    response = _start(client)
    assert response.status_code == 409
    assert "checkouts are missing and the fetch failed" in response.json()["detail"]
    assert CAPABILITY not in response.json()["detail"]


def test_run_in_progress_blocks_the_fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remotes = _remotes(tmp_path, {MARKER_PATH: f"{CAPABILITY}\n"})
    app, client = _app(tmp_path, remotes.as_uri(), monkeypatch)
    app.state.active_runs["other-env"] = "run-1"
    response = _start(client)
    assert response.status_code == 409
    assert "a run is in progress" in response.json()["detail"]
    assert set(missing_checkouts(tmp_path / "data" / "repos")) == set(REPO_NAMES)
