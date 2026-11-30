"""Recovery at start, the volume lock and the order of the flushes."""

from __future__ import annotations

import json
import os
import pathlib
import stat
import subprocess
import sys

import pytest
from approval_state_support import WHO, A, Crash, FakeOwner, open_state

from dmf_init.approval.state import PENDING
from dmf_init.approval.state_io import StateCorrupt


def crash_on_replace(monkeypatch, name):
    real = os.replace

    def replace(src, dst):
        if os.path.basename(dst) == name:
            raise Crash
        return real(src, dst)

    monkeypatch.setattr(os, "replace", replace)


def crashed(call):
    with pytest.raises(Crash):
        call()


def restart(state, tmp_path, owner):
    """Stop the process (its lock goes with it) and start a new one on the same directory."""
    state.close()
    return open_state(tmp_path, owner)


def pending_file(tmp_path, start, credentials, entry=None):
    version = start + 1
    pending = {
        "request_id": f"v{start}-{'0' * 32}",
        "entry": entry
        or {
            "event": "enroll",
            "credential_id": "cred-c",
            "request_id": f"v{start}-{'0' * 32}",
            **WHO,
        },
        "start_version": start,
        "registry": {"version": version, "credentials": credentials},
    }
    (tmp_path / PENDING).write_text(json.dumps(pending))


def write_registry(tmp_path, version, credentials):
    (tmp_path / "registry.json").write_text(
        json.dumps({"version": version, "credentials": credentials})
    )


# Recovery's three version cases and the files it deletes.


@pytest.mark.parametrize(("registry_version", "start"), [(2, 4), (6, 4)])
def test_any_other_version_refuses_the_open_and_releases_the_lock(
    tmp_path, registry_version, start
):
    write_registry(tmp_path, registry_version, [A])
    pending_file(tmp_path, start, [A])
    owner = FakeOwner()
    with pytest.raises(StateCorrupt):
        open_state(tmp_path, owner)
    assert owner.calls == []
    (tmp_path / PENDING).unlink()
    open_state(tmp_path, owner).close()  # the failed open didn't keep the lock


def test_leftover_temporary_files_are_deleted_and_change_nothing(tmp_path):
    write_registry(tmp_path, 1, [A])
    (tmp_path / "registry.json.tmp").write_text("{half")
    (tmp_path / "pending.json.tmp").write_text("{half")
    state = open_state(tmp_path, FakeOwner())
    assert not (tmp_path / "registry.json.tmp").exists()
    assert not (tmp_path / "pending.json.tmp").exists()
    assert state.registry() == {"version": 1, "credentials": [A]}


# The volume lock.


def test_a_second_process_refuses(tmp_path):
    state = open_state(tmp_path, FakeOwner())
    code = (
        "import sys; from pathlib import Path\n"
        "from dmf_init.approval.state import ApprovalState\n"
        "from dmf_init.approval.state_io import VolumeInUse\n"
        "try:\n    ApprovalState(Path(sys.argv[1]), None)\n"
        "except VolumeInUse:\n    sys.exit(7)\n"
    )
    run = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True)
    assert run.returncode == 7, run.stderr
    state.close()
    run = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True)
    assert run.returncode == 0, run.stderr


# The order of the writes: file flush, rename, directory flush.


def test_each_file_is_flushed_then_renamed_then_the_directory_is_flushed(tmp_path, monkeypatch):
    events = []
    real_fsync, real_replace, real_unlink = os.fsync, os.replace, pathlib.Path.unlink

    def fsync(fd):
        events.append("fsync-dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "fsync-file")
        return real_fsync(fd)

    def replace(src, dst):
        events.append(f"rename-{os.path.basename(dst)}")
        return real_replace(src, dst)

    def unlink(self, missing_ok=False):
        events.append(f"delete-{self.name}")
        return real_unlink(self, missing_ok=missing_ok)

    state = open_state(tmp_path, FakeOwner())
    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(pathlib.Path, "unlink", unlink)
    state.enroll(0, A, WHO)
    assert events == [
        "fsync-file",
        "rename-pending.json",
        "fsync-dir",
        "fsync-file",
        "rename-registry.json",
        "fsync-dir",
        "delete-pending.json",
        "fsync-dir",
    ]


@pytest.mark.parametrize("name", ["registry.json", "pending.json"])
def test_a_file_holding_null_refuses_the_open_and_is_left_alone(tmp_path, name):
    (tmp_path / name).write_bytes(b"null")
    with pytest.raises(StateCorrupt):
        open_state(tmp_path, FakeOwner())
    assert (tmp_path / name).read_bytes() == b"null"
