"""G1's version rule: each registry version is written at most once, in order.

The rule reads the newest `enroll` or `remove` entry, `L`, and the caller's entry. It runs
inside the record's lock, so no other append can change `L` between the read and the write.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .segment import read_lines, segments

REQUEST_ID = re.compile(r"v(0|[1-9][0-9]*)-[0-9a-f]{32}")
TRANSACTIONS = ("enroll", "remove")
STORED_ONLY = ("seq", "time", "prev", "hash")


class AppendRefused(ValueError):
    """The entry can never be written: its request ID is malformed, not the next version, or
    reuses `L`'s ID with other fields. The answer depends only on the entry and on `L`."""


def newest_transaction(directory: Path) -> tuple[dict, Path] | None:
    """Return the newest `enroll` or `remove` entry and the segment that holds it."""
    for _, path in reversed(segments(directory)):
        for line in reversed(read_lines(path)):
            entry = json.loads(line)  # the chain was verified, so every line parses
            if entry.get("event") in TRANSACTIONS:
                return entry, path
    return None


def version_of(request_id: object) -> int:
    match = REQUEST_ID.fullmatch(request_id) if isinstance(request_id, str) else None
    if match is None:
        raise AppendRefused("the request ID doesn't have the form v<n>-<32 hex characters>")
    return int(match.group(1))


def decide(directory: Path, entry: dict) -> tuple[dict, Path] | None:
    """Return the stored entry and its segment if the entry is already written, None if it may
    be appended, and raise AppendRefused otherwise."""
    version = version_of(entry.get("request_id"))
    newest = newest_transaction(directory)
    if newest is None:
        if version != 0:
            raise AppendRefused("the record holds no transaction, so only version 0 may start")
        return None
    stored, _ = newest
    if stored.get("request_id") == entry["request_id"]:
        if {k: v for k, v in stored.items() if k not in STORED_ONLY} != entry:
            raise AppendRefused("the request ID is already written with other fields")
        return newest
    if version != version_of(stored.get("request_id")) + 1:
        raise AppendRefused("the version isn't the one after the newest transaction")
    return None
