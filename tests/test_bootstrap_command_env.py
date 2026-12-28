"""Tests for the environment of the launcher's playbook commands."""

from __future__ import annotations

import json
from pathlib import Path

from dmf_init.bootstrap_steps import BootstrapContext


def _make_ctx(tmp_path: Path) -> BootstrapContext:
    data_root = tmp_path / "data"
    env_id = "sandbox-alpha"
    render_dir = data_root / "runs" / env_id
    (data_root / "envs" / env_id).mkdir(parents=True)
    (render_dir / "age").mkdir(parents=True)
    (render_dir / "age" / "keys.txt").write_text("AGE-SECRET-KEY-1TEST\n", encoding="utf-8")
    (render_dir / "answers.yaml").write_text("operator: test\n", encoding="utf-8")
    (render_dir / "render.json").write_text(
        json.dumps(
            {
                "env_id": env_id,
                "profile": "sandbox-single-node",
                "schema_version": 1,
                "render_dir": str(render_dir),
                "age_key_path": str(render_dir / "age" / "keys.txt"),
                "answers_file_path": str(render_dir / "answers.yaml"),
            }
        ),
        encoding="utf-8",
    )
    return BootstrapContext.from_data_root(data_root, env_id)


def test_playbook_runs_reuse_one_ssh_connection_and_keep_shared_options(
    tmp_path: Path,
) -> None:
    """Catches a launcher run that logs in again for every task, which gets
    the launcher's address penalized by a node with a short LoginGraceTime."""
    args = _make_ctx(tmp_path).command_env()["ANSIBLE_SSH_ARGS"].split()
    options = {a for a in args if a != "-o"}

    assert "ControlMaster=auto" in options
    assert any(o.startswith("ControlPersist=") for o in options)
    assert "ControlMaster=no" not in options
    # The options the shared ansible.cfg sets stay, so only the reuse changes.
    assert {
        "ConnectTimeout=10",
        "ConnectionAttempts=10",
        "ServerAliveInterval=30",
        "ServerAliveCountMax=3",
        "TCPKeepAlive=yes",
    } <= options
