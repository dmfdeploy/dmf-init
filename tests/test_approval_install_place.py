"""The approval step's skip and its place in the install (row D11, part 2b3)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from install_capabilities import write_install_capabilities

from dmf_init import bootstrap_steps
from dmf_init.approval import first_step
from dmf_init.bootstrap_steps import (
    APPROVAL_STEP_ID,
    build_approval_step,
    build_bootstrap_steps,
    run_approval_step,
)
from dmf_init.orchestrate import (
    COMPARE_PAUSE_ID,
    SERVICE_WAIT_PAUSE_ID,
    TaskFailed,
    TaskOutcome,
)

PAGE_NAME = "approve.dmf.test"


def _ctx(tmp_path: Path, *, listed: bool, page_name: str | None = PAGE_NAME) -> Any:
    data_root = tmp_path / "data"
    capabilities = ("openbao-seed-in-install", "approval-page") if listed else ()
    write_install_capabilities(data_root, capabilities)
    group_vars = data_root / "envs" / "e" / "inventory" / "group_vars" / "all"
    group_vars.mkdir(parents=True)
    if page_name is not None:
        (group_vars / "main.yml").write_text(f"dmf_approval_page_name: {page_name}\n")
    return SimpleNamespace(
        env_id="e",
        env_dir=data_root / "envs" / "e",
        repos_root=data_root / "repos",
        command_env=lambda: {},
        run_playbook_argv=lambda name: ["ansible-playbook", name],
    )


@pytest.fixture
def no_ssh(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []

    def refuse(*args: Any, **kwargs: Any) -> None:
        calls.append((args, kwargs))
        raise AssertionError("an SSH call was made")

    monkeypatch.setattr(bootstrap_steps, "_run_openbao_ssh", refuse)
    return calls


@pytest.fixture
def stub_payloads(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("build_workstation_payload", "build_passkey_payload"):
        monkeypatch.setattr(bootstrap_steps, name, lambda ctx: {})


@pytest.mark.parametrize("gate", [True, False])
def test_the_step_sits_right_before_the_passkey_pause(
    tmp_path: Path, stub_payloads: None, gate: bool
) -> None:
    steps = build_bootstrap_steps(_ctx(tmp_path, listed=True), setup_request_gate=gate)
    ids = [s.id for s in steps]
    assert ids[ids.index("passkey") - 1] == APPROVAL_STEP_ID
    assert ids.count(APPROVAL_STEP_ID) == 1


def test_the_step_names_both_of_its_pauses(tmp_path: Path) -> None:
    step = build_approval_step(_ctx(tmp_path, listed=True))
    assert step.pause_ids == (SERVICE_WAIT_PAUSE_ID, COMPARE_PAUSE_ID)


def test_a_checkout_without_the_line_skips_with_no_ssh_call(
    tmp_path: Path, no_ssh: list[Any]
) -> None:
    outcome = run_approval_step(_ctx(tmp_path, listed=False, page_name=None), object())  # type: ignore[arg-type]
    assert outcome == TaskOutcome("skipped", "approval-page-missing")
    assert no_ssh == []


def test_a_checkout_without_the_capability_file_skips(tmp_path: Path, no_ssh: list[Any]) -> None:
    ctx = _ctx(tmp_path, listed=True)
    ctx.repos_root = tmp_path / "empty-repos"
    outcome = run_approval_step(ctx, object())  # type: ignore[arg-type]
    assert outcome == TaskOutcome("skipped", "approval-page-missing")
    assert no_ssh == []


def test_a_listed_line_runs_the_step_with_the_inventory_page_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_first_step(
        run: Any, client: Any, first: Any, clock: Any, sleep: Any
    ) -> TaskOutcome:
        seen.update(run=run, page_name=first.page_name, clock=clock, sleep=sleep)
        return TaskOutcome("ok", "enrolled")

    monkeypatch.setattr(bootstrap_steps, "run_first_step", fake_first_step)
    run = object()
    outcome = run_approval_step(_ctx(tmp_path, listed=True), run)  # type: ignore[arg-type]
    assert outcome == TaskOutcome("ok", "enrolled")
    assert seen["run"] is run
    assert seen["page_name"] == PAGE_NAME


def test_a_listed_line_without_a_page_name_skips_with_no_ssh_call(
    tmp_path: Path, no_ssh: list[Any]
) -> None:
    outcome = run_approval_step(
        _ctx(tmp_path, listed=True, page_name=None), object()  # type: ignore[arg-type]
    )
    assert outcome == TaskOutcome("skipped", "approval-page-missing")
    assert no_ssh == []


def test_a_capability_read_that_raises_ends_the_step_as_check_stopped_with_the_class_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(repos_root: Any, capability: str) -> bool:
        raise OSError("unreadable")

    monkeypatch.setattr(bootstrap_steps, "install_capability_listed", unreadable)
    events: list[dict[str, Any]] = []
    run = SimpleNamespace(emit=events.append)
    with pytest.raises(TaskFailed) as raised:
        run_approval_step(_ctx(tmp_path, listed=True), run)  # type: ignore[arg-type]
    assert (raised.value.reason, raised.value.exception) == ("check-stopped", "OSError")
    assert events == [{
        "event": "log",
        "step": "approval-first-passkey",
        "line": "the step stopped on an unexpected error of class OSError",
    }]


def test_the_step_id_of_the_wrapper_is_the_one_the_first_step_logs_under() -> None:
    assert APPROVAL_STEP_ID == first_step.APPROVAL_STEP_ID == "approval-first-passkey"


def test_a_task_failed_from_the_first_step_passes_through_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = TaskFailed("service-gone", "ValueError")

    def fails(*args: Any, **kwargs: Any) -> TaskOutcome:
        raise original

    monkeypatch.setattr(bootstrap_steps, "run_first_step", fails)
    with pytest.raises(TaskFailed) as raised:
        run_approval_step(_ctx(tmp_path, listed=True), object())  # type: ignore[arg-type]
    assert raised.value is original
