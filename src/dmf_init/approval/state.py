"""The approval service's state: the registry and the one transaction that may change it.

A transaction writes `pending.json`, sends its audit entry to the owner and, once the owner
says `written`, renames the new `registry.json` into place. The audit entry is the commit
point. `ApprovalState` takes the volume lock when it is created and holds it until `close`.
"""

from __future__ import annotations

import copy
import secrets
import threading
from collections.abc import Callable
from pathlib import Path

from ..audit.schema import validate
from .state_io import (
    OutcomeUnknown,
    RecoveryPending,
    Refused,
    StateCorrupt,
    VolumeLock,
    read_json,
    remove_file,
    write_json,
)

REGISTRY = "registry.json"
PENDING = "pending.json"

# The owner takes one entry and answers {"result": "written", "seq": <int>, "hash": <str>} or
# {"result": "refused"}. An exception, a timeout or any other value is an unknown outcome.
Owner = Callable[[dict], dict]


def _load_registry(obj: object) -> dict:
    ok = isinstance(obj, dict) and set(obj) == {"version", "credentials"}
    ok = ok and type(obj["version"]) is int and obj["version"] >= 0
    ok = ok and isinstance(obj["credentials"], list)
    credentials = obj["credentials"] if ok else []
    ok = ok and all(isinstance(c, dict) and isinstance(c.get("id"), str) for c in credentials)
    if not ok or len({c["id"] for c in credentials}) != len(credentials):
        raise StateCorrupt(f"{REGISTRY} doesn't have the expected shape")
    return obj


def _load_pending(obj: object) -> dict:
    ok = isinstance(obj, dict) and set(obj) == {"request_id", "entry", "start_version", "registry"}
    ok = ok and isinstance(obj["request_id"], str) and isinstance(obj["entry"], dict)
    ok = ok and type(obj["start_version"]) is int
    if not ok or _load_registry(obj["registry"])["version"] != obj["start_version"] + 1:
        raise StateCorrupt(f"{PENDING} doesn't have the expected shape")
    return obj


def _ask(owner: Owner, entry: dict) -> dict | None:
    """Return the owner's answer if it is a valid one, otherwise None (an unknown outcome)."""
    try:
        answer = owner(copy.deepcopy(entry))
    except Exception:
        return None
    if answer == {"result": "refused"}:
        return answer
    if not isinstance(answer, dict) or set(answer) != {"result", "seq", "hash"}:
        return None
    if answer["result"] != "written" or type(answer["seq"]) is not int:
        return None
    return answer if isinstance(answer["hash"], str) and answer["hash"] else None


class ApprovalState:
    def __init__(self, directory: Path, owner: Owner) -> None:
        """Lock the directory and recover from a crash. Raises before the state can be used if
        another process holds the lock (VolumeInUse), the owner has no answer yet
        (RecoveryPending) or the files are not ones a crash can leave (StateCorrupt).
        """
        self._dir = Path(directory)
        self._owner = owner
        self._mutex = threading.Lock()
        self._lock = VolumeLock(self._dir)
        try:
            self._recover()
        except BaseException:
            self._lock.release()
            raise

    def _recover(self) -> None:
        for name in (REGISTRY, PENDING):
            (self._dir / (name + ".tmp")).unlink(missing_ok=True)
        stored = read_json(self._dir, REGISTRY)
        empty = {"version": 0, "credentials": []}
        self._registry = _load_registry(empty if stored is None else stored)
        stored = read_json(self._dir, PENDING)
        self._pending: dict | None = None if stored is None else _load_pending(stored)
        if self._pending is None:
            return
        start = self._pending["start_version"]
        if self._registry["version"] == start + 1:
            remove_file(self._dir, PENDING)  # the rename happened, so the entry was written
            self._pending = None
        elif self._registry["version"] == start:
            try:
                self._resolve()
            except OutcomeUnknown as exc:
                raise RecoveryPending("the audit owner has not answered the pending entry") from exc
            except Refused:
                pass
        else:
            raise StateCorrupt(
                f"{PENDING} starts at version {start}; the registry is at "
                f"{self._registry['version']}"
            )

    def registry(self) -> dict:
        """A copy of the registry."""
        return copy.deepcopy(self._registry)

    @property
    def pending(self) -> bool:
        """Whether an entry is still pending."""
        with self._mutex:
            return self._pending is not None

    def close(self) -> None:
        """Release the volume. A call in flight finishes first. A closed object changes nothing."""
        with self._mutex:
            self._pending = None
            self._lock.release()

    def retry(self) -> dict | None:
        """Send the pending entry again and act on the answer. None if nothing is pending."""
        with self._mutex:
            self._require_open()
            return None if self._pending is None else self._resolve()

    def enroll(self, expected_version: int, credential: dict, fields: dict) -> dict:
        """Add one credential and its copy. `fields` are the audit entry's other fields."""
        with self._mutex:
            self._start(expected_version)
            credentials = self._registry["credentials"]
            if not isinstance(credential.get("id"), str):
                raise ValueError("a credential needs a string `id`")
            if any(c["id"] == credential["id"] for c in credentials):
                raise Refused(f"credential {credential['id']!r} is already enrolled")
            return self._run("enroll", credential["id"], fields, [*credentials, credential])

    def remove(
        self, expected_version: int, credential_id: str, approver_id: str, fields: dict
    ) -> dict:
        """Remove one credential and its copy, approved by another credential."""
        with self._mutex:
            self._start(expected_version)
            if credential_id == approver_id:
                raise Refused("a credential can't approve its own removal")
            credentials = self._registry["credentials"]
            remaining = [c for c in credentials if c["id"] != credential_id]
            if len(remaining) == len(credentials):
                raise Refused(f"credential {credential_id!r} isn't enrolled")
            if not remaining:
                raise Refused("the last credential can't be removed")
            return self._run("remove", credential_id, fields, remaining)

    def _require_open(self) -> None:
        if not self._lock.held:
            raise RuntimeError("the state is closed")

    def _start(self, expected_version: int) -> None:
        self._require_open()
        if self._pending is not None:
            raise OutcomeUnknown("an earlier transaction has no answer yet")
        if expected_version != self._registry["version"]:
            raise Refused(f"registry version {expected_version} is not the current one")

    def _run(self, event: str, credential_id: str, fields: dict, credentials: list) -> dict:
        version = self._registry["version"]
        request_id = f"v{version}-{secrets.token_hex(16)}"
        entry = validate(
            {**fields, "event": event, "request_id": request_id, "credential_id": credential_id}
        )
        pending = {
            "request_id": request_id,
            "entry": dict(sorted(entry.items())),
            "start_version": version,
            "registry": {"version": version + 1, "credentials": copy.deepcopy(credentials)},
        }
        write_json(self._dir, PENDING, pending)
        self._pending = pending
        return self._resolve()

    def _resolve(self) -> dict:
        pending = self._pending
        answer = _ask(self._owner, pending["entry"])
        if answer is None:
            raise OutcomeUnknown("the audit owner gave no valid answer; the entry stays pending")
        if answer["result"] == "refused":
            remove_file(self._dir, PENDING)
            self._pending = None
            raise Refused("the audit owner refused the entry")
        write_json(self._dir, REGISTRY, pending["registry"])
        self._registry = pending["registry"]
        remove_file(self._dir, PENDING)
        self._pending = None
        return {"seq": answer["seq"], "hash": answer["hash"]}
