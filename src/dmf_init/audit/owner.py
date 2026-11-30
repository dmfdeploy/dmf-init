"""The audit owner: the one process that writes the approval record (G1 and G5).

The owner holds an exclusive lock on the record's directory for as long as it runs, and takes one
mutex around each append. The record's own file lock, taken inside `AuditLog`, stays.
"""

from __future__ import annotations

import fcntl
import os
import threading
from pathlib import Path

from .chain import AuditLog
from .once import AppendRefused
from .schema import AuditSchemaError

# Route to event, then the keys a body may add to the required ones. A body holds nothing else.
ROUTES: dict[str, tuple[str, tuple[str, ...]]] = {
    "/v1/enroll": ("enroll", ("claimed",)),
    "/v1/remove": ("remove", ()),
}
REQUIRED = ("request_id", "credential_id", "reason")
ACTOR = "approval-service"
LOCK_NAME = "owner.lock"  # not `.lock`: AuditLog takes that one for each append


class OwnerInUse(Exception):
    """Another owner process holds the lock on the record's directory."""


def entry_from(route: str, body: object) -> dict | None:
    """Build the entry for a route and body, or None if the body breaks the channel's rules.

    The route sets `event`, and the owner sets `actor`. A body that names either, or `role`, or
    any other key, is refused here, because the schema alone would accept them for these events.
    Every required key must be present, which is the stricter reading of G5.
    """
    event, optional = ROUTES[route]
    if not isinstance(body, dict):
        return None
    if not set(REQUIRED) <= set(body) <= {*REQUIRED, *optional}:
        return None
    return {**body, "event": event, "actor": ACTOR}


class AuditOwner:
    def __init__(self, directory: Path, log: AuditLog | None = None) -> None:
        """Take the directory's lock, or raise OwnerInUse."""
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._log = log or AuditLog(self.directory)
        self._mutex = threading.Lock()
        self._fd = os.open(self.directory / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(self._fd)
            raise OwnerInUse(f"another owner holds {self.directory}") from None

    def close(self) -> None:
        os.close(self._fd)  # closing releases the lock

    def append(self, route: str, body: object) -> dict:
        """Return `{"result": "refused"}` or `{"result": "written", "seq": ..., "hash": ...}`.

        A broken record or a failed write raises AuditWriteError: an unknown outcome, never a
        refusal, because it proves nothing about an earlier try.
        """
        entry = entry_from(route, body)
        if entry is None:
            return {"result": "refused"}
        try:
            with self._mutex:
                stored = self._log.write_once(entry)
        except (AppendRefused, AuditSchemaError):
            return {"result": "refused"}
        return {"result": "written", "seq": stored["seq"], "hash": stored["hash"]}
