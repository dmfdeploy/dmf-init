"""Files on the approval-state volume: the volume lock, atomic writes and the error kinds."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
from pathlib import Path

from ..audit.segment import fsync_dir


class Refused(Exception):
    """The transaction didn't start or the audit owner refused it. Nothing changed."""


class OutcomeUnknown(Exception):
    """The audit owner gave no answer. The transaction stays pending and nothing else starts."""


class RecoveryPending(Exception):
    """Recovery at start has no answer from the audit owner yet, so the state can't serve."""


class VolumeInUse(Exception):
    """Another process holds the lock on the state directory."""


class StateCorrupt(Exception):
    """The files on the volume are not ones that any order of writes leaves behind."""


class VolumeLock:
    """An exclusive, non-blocking lock on a file in the state directory, held until release."""

    def __init__(self, directory: Path) -> None:
        self._fd: int | None = os.open(directory / "volume.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.release()
            raise VolumeInUse(f"another process holds the state directory {directory}") from None
        except BaseException:
            self.release()
            raise

    @property
    def held(self) -> bool:
        return self._fd is not None

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


def read_json(directory: Path, name: str) -> object | None:
    """Return the parsed file, or None only if it doesn't exist. A file of `null` is corrupt."""
    try:
        data = json.loads((directory / name).read_bytes())
    except FileNotFoundError:
        return None
    except ValueError as exc:
        raise StateCorrupt(f"{name} is not valid JSON") from exc
    if data is None:
        raise StateCorrupt(f"{name} holds null")
    return data


def write_json(directory: Path, name: str, obj: object) -> None:
    """Write a temporary file, flush it, rename it over the old file, then flush the directory."""
    tmp = directory / (name + ".tmp")
    data = json.dumps(obj, ensure_ascii=False).encode()
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view) :]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, directory / name)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    fsync_dir(directory)


def remove_file(directory: Path, name: str) -> None:
    (directory / name).unlink(missing_ok=True)
    fsync_dir(directory)
