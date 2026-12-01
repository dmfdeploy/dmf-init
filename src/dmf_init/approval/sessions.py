"""Sessions and bootstrap records, in memory only. A new table knows none of an earlier start.

An ended, expired or unknown ID looks the same to a caller: `None`. The code check for a
bootstrap record belongs to the caller. This table holds the record's state and the count of
wrong codes.

A completed enrollment leaves a retained entry (decision 135): the session ID, the credential ID
that it enrolled and the session's own `expires_at`. Nothing extends it. `retained` finds it
before that time and never at or after it. A retained entry is not a live session, so `named`,
`record`, `session` and `anything_live` never see it, and the result call (decision 124) is the
only caller that reads it. A removal and an ended session of any other kind leave none.
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace

LIFETIME_SECONDS = 600
WRONG_CODES_TO_BURN = 10
LIVE_STATES = ("open", "pending-confirm")
NEXT_STATE = {"open": ("pending-confirm", "burned"), "pending-confirm": ("done", "burned")}


@dataclass(frozen=True)
class Session:
    id: str
    expires_at: float
    registry_version: int  # the version step 1 of a transaction compares


@dataclass(frozen=True)
class Retained:
    credential_id: bytes
    expires_at: float  # the original expiry of the session or record


@dataclass(frozen=True)
class BootstrapRecord:
    id: str
    expires_at: float
    state: str  # open, pending-confirm, done or burned
    wrong_codes: int = 0


class SessionTable:
    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions: dict[str, Session] = {}
        self._records: dict[str, BootstrapRecord] = {}
        self._retained: dict[str, Retained] = {}

    def now(self) -> float:
        """The table's clock, for a step that stamps a time (decision 119)."""
        return self._clock()

    def create_session(self, registry_version: int) -> Session:
        with self._lock:
            self._drop_dead()
            session = Session(
                secrets.token_urlsafe(16), self._clock() + LIFETIME_SECONDS, registry_version
            )
            self._sessions[session.id] = session
            return session

    def session(self, session_id: str) -> Session | None:
        """The live session, or None. A lookup changes nothing, so a failed call never ends it."""
        with self._lock:
            return self._live_session(session_id)

    def _live_session(self, session_id: str) -> Session | None:
        found = self._sessions.get(session_id)
        return found if found and self._clock() < found.expires_at else None

    def _drop_dead(self) -> None:
        """Forget expired sessions and records that are no longer live; they read as unknown."""
        self._sessions = {i: s for i, s in self._sessions.items() if self._live_session(i)}
        self._records = {i: r for i, r in self._records.items() if self._live_record(i)}
        self._retained = {i: r for i, r in self._retained.items() if self._live_retained(i)}

    def end_session(self, session_id: str) -> None:
        """End a session on use."""
        with self._lock:
            self._sessions.pop(session_id, None)

    def create_record(self) -> BootstrapRecord:
        with self._lock:
            self._drop_dead()
            record = BootstrapRecord(
                secrets.token_urlsafe(16), self._clock() + LIFETIME_SECONDS, "open"
            )
            self._records[record.id] = record
            return record

    def record(self, record_id: str) -> BootstrapRecord | None:
        """The record while it is open or pending-confirm and unexpired, otherwise None."""
        with self._lock:
            return self._live_record(record_id)

    def _live_record(self, record_id: str) -> BootstrapRecord | None:
        found = self._records.get(record_id)
        live = found and found.state in LIVE_STATES and self._clock() < found.expires_at
        return found if live else None

    def move_record(self, record_id: str, state: str) -> BootstrapRecord | None:
        """Move a live record to its next state (or `burned`). None if not live or not allowed."""
        with self._lock:
            found = self._live_record(record_id)
            if found is None or state not in NEXT_STATE[found.state]:
                return None
            self._records[record_id] = replace(found, state=state)
            return self._records[record_id]

    def wrong_code(self, record_id: str) -> BootstrapRecord | None:
        """Count one wrong code from any source. The tenth burns the record."""
        with self._lock:
            found = self._live_record(record_id)
            if found is None:
                return None
            count = found.wrong_codes + 1
            state = "burned" if count >= WRONG_CODES_TO_BURN else found.state
            self._records[record_id] = replace(found, wrong_codes=count, state=state)
            return self._records[record_id]

    def named(self, session_id: str) -> Session | BootstrapRecord | None:
        """The live session or the live bootstrap record that `session_id` names, or None."""
        with self._lock:
            return self._live_session(session_id) or self._live_record(session_id)

    def anything_live(self) -> bool:
        with self._lock:
            return any(self._live_session(i) for i in self._sessions) or any(
                self._live_record(i) for i in self._records
            )

    def retain(self, session_id: str, credential_id: bytes, expires_at: float) -> None:
        """Keep a completed enrollment's credential ID until `expires_at`, and no longer."""
        with self._lock:
            self._drop_dead()
            self._retained[session_id] = Retained(credential_id, expires_at)

    def retained(self, session_id: str) -> Retained | None:
        """The retained entry of a completed enrollment before its expiry, otherwise None."""
        with self._lock:
            return self._live_retained(session_id)

    def _live_retained(self, session_id: str) -> Retained | None:
        found = self._retained.get(session_id)
        return found if found and self._clock() < found.expires_at else None

    def anything_retained(self) -> bool:
        with self._lock:
            return any(self._live_retained(i) for i in self._retained)
