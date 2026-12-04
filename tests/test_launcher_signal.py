"""The launcher signal's reader and argument (row D11, part 2b1)."""

import dataclasses
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_bootstrap_steps import _make_context

from dmf_init.manage_actions import build_action_argv
from dmf_init.repos import (
    LAUNCHER_SIGNAL_FILE,
    launcher_signal_args,
)

SIGNAL = ["-e", "dmf_launcher_signal=can-enroll"]
LINE = "dmf_launcher_signal=can-enroll"


def put(repos_root: Path, relative: Path, text: str) -> None:
    path = repos_root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# -- the signal's reader ------------------------------------------------------------------


def test_the_reader_gives_the_argument_for_the_exact_line_with_or_without_a_newline(tmp_path):
    for text in (LINE, LINE + "\n"):
        put(tmp_path, LAUNCHER_SIGNAL_FILE, text)
        assert launcher_signal_args(tmp_path) == SIGNAL


@pytest.mark.parametrize("text", [
    "", "\n", "dmf_launcher_signal=other\n", LINE + "\n" + LINE + "\n", LINE + "\n\n",
    LINE + " \n", " " + LINE, "-e " + LINE, "# " + LINE, LINE + "\nmore\n", LINE.upper()])
def test_the_reader_gives_nothing_for_another_file_content(tmp_path, text):
    put(tmp_path, LAUNCHER_SIGNAL_FILE, text)
    assert launcher_signal_args(tmp_path) == []


def test_the_reader_gives_nothing_for_a_missing_or_unreadable_file(tmp_path):
    assert launcher_signal_args(tmp_path) == []
    (tmp_path / LAUNCHER_SIGNAL_FILE).mkdir(parents=True)
    assert launcher_signal_args(tmp_path) == []


def test_the_reader_gives_nothing_for_a_file_that_is_not_text(tmp_path):
    path = tmp_path / LAUNCHER_SIGNAL_FILE
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe" + LINE.encode())
    assert launcher_signal_args(tmp_path) == []


# -- the commands -------------------------------------------------------------------------


def test_the_playbook_command_has_the_signal_after_the_playbook_and_before_skip_tags(tmp_path):
    ctx = dataclasses.replace(
        _make_context(tmp_path, node_ip="203.0.113.171", base_domain="dmf.test"),
        bootstrap_skip_tags=("a", "b"))
    without = ctx.run_playbook_argv("x.yml")
    put(ctx.repos_root, LAUNCHER_SIGNAL_FILE, LINE + "\n")
    with_signal = ctx.run_playbook_argv("x.yml")
    assert without[3:] == ["--skip-tags", "a,b"] and without[2].endswith("x.yml")
    assert with_signal == [*without[:3], *SIGNAL, "--skip-tags", "a,b"]


def test_the_playbook_command_without_skip_tags_ends_with_the_signal_only_with_the_file(tmp_path):
    ctx = _make_context(tmp_path, node_ip="203.0.113.171", base_domain="dmf.test")
    assert ctx.run_playbook_argv("x.yml")[-1].endswith("x.yml")
    put(ctx.repos_root, LAUNCHER_SIGNAL_FILE, LINE)
    assert ctx.run_playbook_argv("x.yml")[-2:] == SIGNAL


def test_the_manage_rerun_command_has_the_signal_after_the_playbook_only_with_the_file(tmp_path):
    repos = tmp_path / "repos"
    script = repos / "dmf-env" / "bin" / "run-playbook.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    put(repos, Path("dmf-infra/k3s-lab-bootstrap/example.yml"), "---\n")
    session = SimpleNamespace(env_id="env-a")
    params = {"playbook": "dmf-infra/k3s-lab-bootstrap/example.yml"}
    without = build_action_argv(session, tmp_path, "rerun-playbook", params)
    playbook = repos.resolve() / "dmf-infra" / "k3s-lab-bootstrap" / "example.yml"
    assert without == [str(script), "env-a", str(playbook)]
    put(repos, LAUNCHER_SIGNAL_FILE, LINE + "\n")
    assert build_action_argv(session, tmp_path, "rerun-playbook", params) == [*without, *SIGNAL]


@pytest.mark.parametrize("ending", [b"\r", b"\r\n", b"\n\r", b"\r\r"])
def test_the_reader_gives_nothing_for_an_ending_that_holds_a_carriage_return(tmp_path, ending):
    path = tmp_path / LAUNCHER_SIGNAL_FILE
    path.parent.mkdir(parents=True)
    path.write_bytes(LINE.encode() + ending)
    assert launcher_signal_args(tmp_path) == []
