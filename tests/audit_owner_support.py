"""Helpers for the audit owner tests: fixture bodies, a fixed clock and the record's hash rule."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from dmf_init.audit import AuditLog, Retention
from dmf_init.audit.owner import AuditOwner
from dmf_init.audit.segment import segments

NOW = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
STAMP = "2026-11-30T12:00:00Z"
ENROLL = "/v1/enroll"
REMOVE = "/v1/remove"


class Crash(BaseException):
    """Stops the owner at a boundary. Not an Exception, so no handler in the code sees it."""


def rid(version: int, tag: str = "a") -> str:
    return f"v{version}-{tag * 32}"


def body(version: int, tag: str = "a", **extra) -> dict:
    return {
        "request_id": rid(version, tag),
        "credential_id": f"cred-{version}",
        "reason": "t",
        **extra,
    }


def make_owner(directory: Path, policy: Retention | None = None) -> AuditOwner:
    return AuditOwner(directory, AuditLog(directory, policy, clock=lambda: NOW))


def restated_hash(entry: dict) -> str:
    """The record's documented rule: SHA-256 over the canonical JSON without `hash`."""
    rest = {key: value for key, value in entry.items() if key != "hash"}
    text = json.dumps(rest, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def expected_record(*bodies: dict, events: tuple[str, ...] = ()) -> list[dict]:
    """The record that these bodies leave: `genesis`, then one entry each, chained by hand.

    Each entry is an `enroll` unless `events` names the event of each body."""
    entries, prev = [], "0" * 64
    for seq, fields in enumerate([{"event": "genesis"}, *bodies], start=1):
        if seq > 1:
            event = events[seq - 2] if events else "enroll"
            fields = {**fields, "event": event, "actor": "approval-service"}
        entry = {"seq": seq, "time": STAMP, "prev": prev, **fields}
        entry["hash"] = prev = restated_hash(entry)
        entries.append(entry)
    return entries


def stored(directory: Path) -> list[dict]:
    return [
        json.loads(line)
        for _, path in segments(directory)
        for line in path.read_text().splitlines()
    ]


def record_bytes(directory: Path) -> bytes:
    return b"".join(path.read_bytes() for _, path in segments(directory))
