"""Limits on the public session calls that name no live session (G4 steps 3 and 4).

The limit lock covers the whole decision: does the failure count, record it, update the
per-source and global pauses. A call on a live session never takes it.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from ..audit.counter import FailedAttempts

SOURCE_WINDOW = 600  # seconds
SOURCE_FAILURES = 5
MAX_PAUSE = 30
GLOBAL_WINDOW = 60
GLOBAL_FAILURES = 60  # a pause starts above this many in the window
GLOBAL_PAUSE = 1


@dataclass
class _Source:
    times: deque = field(default_factory=deque)  # counted failures in the last 10 minutes
    paused_until: float = 0.0
    pause: float = 0.0  # the last pause, which the next counted failure doubles


def _drop_older(times: deque, cutoff: float) -> None:
    while times and times[0] <= cutoff:
        times.popleft()


class Limits:
    def __init__(self, counter: FailedAttempts, clock: Callable[[], float]) -> None:
        self._counter = counter
        self._clock = clock
        self._lock = threading.Lock()  # the limit state
        self._counter_lock = threading.Lock()  # the counter's file, shared with live failures
        self._sources: dict[str, _Source] = {}
        self._recent: deque = deque()  # counted failures of every source, last minute
        self._global_until = 0.0

    def pause_left(self, source: str) -> float:
        """Seconds until a call from `source` that names no live session is counted again."""
        with self._lock:
            return self._left(source, self._clock())

    def admitted(self, source: str, names_live_session: bool) -> bool:
        """A call on a live session is always admitted, and takes no limit lock to say so."""
        return names_live_session or self.pause_left(source) == 0

    def live_failure(self, source: str, reason: str) -> None:
        """A failure on a live session goes to the counter only. No pause changes."""
        with self._counter_lock:
            self._counter.record(source, reason)

    def unnamed_failure(self, source: str, kind: str) -> bool:
        """A wrong method, an oversize body or an unknown session. True if it counted.

        `kind` goes to the counter as the reason. A call during any pause isn't counted.
        """
        with self._lock:
            now = self._clock()
            if self._left(source, now) > 0:
                return False
            self._drop_idle_sources(now)
            with self._counter_lock:
                self._counter.record(source, kind)
            self._update_pauses(source, now)
            return True

    def tracked_sources(self) -> list[str]:
        with self._lock:
            self._drop_idle_sources(self._clock())
            return sorted(self._sources)

    def _left(self, source: str, now: float) -> float:
        entry = self._sources.get(source)
        until = max(self._global_until, entry.paused_until if entry else 0.0)
        return max(0.0, until - now)

    def _drop_idle_sources(self, now: float) -> None:
        for name, entry in list(self._sources.items()):
            _drop_older(entry.times, now - SOURCE_WINDOW)
            if not entry.times:
                del self._sources[name]

    def _update_pauses(self, source: str, now: float) -> None:
        entry = self._sources.setdefault(source, _Source())
        before = len(entry.times)
        entry.times.append(now)
        if len(entry.times) >= SOURCE_FAILURES:
            restart = before < SOURCE_FAILURES  # fewer than 5 were left: start again at 1 s
            entry.pause = 1 if restart else min(MAX_PAUSE, entry.pause * 2)
            entry.paused_until = now + entry.pause
        _drop_older(self._recent, now - GLOBAL_WINDOW)
        self._recent.append(now)
        if len(self._recent) > GLOBAL_FAILURES:
            self._global_until = now + GLOBAL_PAUSE
