"""A fake audit owner and helpers for the approval-state tests.

The fake implements G1's version rule itself, so a test can see a stale, skipped or malformed
version refused, and can hold, drop or fail answers.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path

from dmf_init.approval.state import ApprovalState
from dmf_init.audit.schema import AuditSchemaError, validate

REQUEST_ID = re.compile(r"v(0|[1-9][0-9]*)-[0-9a-f]{32}")
FIELDS_HIDDEN = {"seq", "time", "prev", "hash"}

# The copies hold characters that a serializer may write another way: non-ASCII ones, a line
# separator, a quote and a backslash. COPY_A and COPY_B are their UTF-8 JSON bytes, as literals.
A = {"id": "cred-a", "copy": 'caf\u00e9 \u2028 "q" \\ end', "attestation": {"x": 1, "y": [1, 2]}}
B = {"id": "cred-b", "copy": "b\u00f1"}
COPY_A = b'"caf\xc3\xa9 \xe2\x80\xa8 \\"q\\" \\\\ end"'
COPY_B = b'"b\xc3\xb1"'
C = {"id": "cred-c", "copy": "copy-c"}
WHO = {"actor": "admin", "role": "operator", "reason": "test"}


class Crash(BaseException):
    """Stops a process at a boundary. Not an Exception, so no handler in the module sees it."""


class FakeOwner:
    def __init__(self) -> None:
        self.entries: list[dict] = []
        self.mutex = threading.Lock()
        self.down = False  # raises ConnectionError, writes nothing
        self.broken = False  # raises ValueError, writes nothing
        self.drop_answers = 0  # write, then raise TimeoutError, this many times
        self.crash_after_write = False  # write, then stop the caller
        self.calls: list[dict] = []

    def __call__(self, entry: dict) -> dict:
        self.calls.append(entry)
        if self.down:
            raise ConnectionError("owner is not running")
        if self.broken:
            raise ValueError("the record doesn't verify")
        answer = self.append(entry)
        if self.crash_after_write:
            self.crash_after_write = False  # the process stops once
            raise Crash
        if self.drop_answers and answer["result"] == "written":
            self.drop_answers -= 1
            raise TimeoutError("answer lost")
        return answer

    def append(self, entry: dict) -> dict:
        with self.mutex:
            return self._decide(entry)

    def _decide(self, entry: dict) -> dict:
        try:
            validate(entry)
        except AuditSchemaError:
            return {"result": "refused"}
        match = REQUEST_ID.fullmatch(str(entry.get("request_id")))
        if not match:
            return {"result": "refused"}
        n = int(match.group(1))
        last = self.entries[-1] if self.entries else None
        if last is None:
            ok = n == 0
        else:
            last_n = int(last["request_id"].split("-")[0][1:])
            if last["request_id"] == entry["request_id"]:
                same = {k: v for k, v in last.items() if k not in FIELDS_HIDDEN} == entry
                return self._written(last) if same else {"result": "refused"}
            ok = n == last_n + 1
        if not ok:
            return {"result": "refused"}
        seq = len(self.entries) + 1
        body = {**entry, "seq": seq, "prev": last["hash"] if last else "0"}
        body["hash"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        self.entries.append(body)
        return self._written(body)

    @staticmethod
    def _written(stored: dict) -> dict:
        return {"result": "written", "seq": stored["seq"], "hash": stored["hash"]}


def open_state(directory: Path, owner: FakeOwner) -> ApprovalState:
    return ApprovalState(directory, owner)


def registry_file(directory: Path) -> bytes:
    return (directory / "registry.json").read_bytes()


def two_credentials(directory: Path, owner: FakeOwner) -> ApprovalState:
    """A state at version 2 holding A and B, as left by two enrollments."""
    state = open_state(directory, owner)
    state.enroll(0, A, WHO)
    state.enroll(1, B, WHO)
    return state


class Clock:
    """The injected clock: a callable that returns seconds."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now
