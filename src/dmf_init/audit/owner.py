"""The audit owner: the one process that writes the approval record (G1 and G5).

The owner holds an exclusive lock on the record's directory for as long as it runs, and takes one
mutex around each append. The record's own file lock, taken inside `AuditLog`, stays.
"""

from __future__ import annotations

import fcntl
import os
import re
import threading
import unicodedata
from pathlib import Path

from .chain import AuditLog
from .once import AppendRefused
from .schema import AuditSchemaError

# Route to event, then the keys a body may add to the required ones. A body holds nothing else.
ROUTES: dict[str, tuple[str, tuple[str, ...]]] = {
    "/v1/enroll": ("enroll", ("claimed",)),
    "/v1/remove": ("remove", ()),
    "/v1/unseal": ("unseal", ()),
}
UNSEAL = "/v1/unseal"
UNSEAL_KEYS = {"correlation_id", "credential_id", "uv", "asserted_at", "claimed"}
MAX_SUBJECT_BYTES = 255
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


def valid_subject(value: object) -> bool:
    """A console identity as the record keeps it: 1 to 255 UTF-8 bytes, no control character."""
    if not isinstance(value, str) or any(unicodedata.category(c) == "Cc" for c in value):
        return False
    try:
        return 0 < len(value.encode("utf-8")) <= MAX_SUBJECT_BYTES
    except UnicodeEncodeError:  # a lone surrogate has no UTF-8 form
        return False


def unseal_entry(body: object) -> dict | None:
    """Build the `unseal` entry, or None if the body isn't exactly its five fields. The service
    sends `correlation_id`, and the record keeps it as `request_id`."""
    if not isinstance(body, dict) or set(body) != UNSEAL_KEYS:
        return None
    claimed = body["claimed"]
    ok = isinstance(body["correlation_id"], str) and isinstance(body["credential_id"], str)
    ok = ok and re.fullmatch(r"[0-9a-f]{32}", body["correlation_id"]) is not None
    ok = ok and re.fullmatch(r"[A-Za-z0-9_-]{1,1024}", body["credential_id"]) is not None
    ok = ok and type(body["uv"]) is bool and type(body["asserted_at"]) is int
    ok = ok and isinstance(claimed, dict) and set(claimed) == {"subject", "source"}
    ok = ok and claimed["source"] == "console" and valid_subject(claimed["subject"])
    if not ok:
        return None
    rest = {k: v for k, v in body.items() if k != "correlation_id"}
    return {**rest, "request_id": body["correlation_id"], "event": "unseal", "actor": ACTOR}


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
        entry = unseal_entry(body) if route == UNSEAL else entry_from(route, body)
        if entry is None:
            return {"result": "refused"}
        # An unseal is never deduplicated: each one is its own entry, and a failed write is
        # never retried here.
        write = self._log.require_written if route == UNSEAL else self._log.write_once
        try:
            with self._mutex:
                stored = write(entry)
        except (AppendRefused, AuditSchemaError):
            return {"result": "refused"}
        return {"result": "written", "seq": stored["seq"], "hash": stored["hash"]}
