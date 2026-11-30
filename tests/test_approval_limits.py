"""The limits of G4 with an injected clock: pauses, floods, the table bound and the lock."""

from __future__ import annotations

import threading
import time

import pytest
from approval_state_support import Clock

from dmf_init.approval.limits import Limits
from dmf_init.approval.sessions import SessionTable
from dmf_init.audit.counter import FailedAttempts

ADMIN = "192.0.2.200"
KINDS = ("unknown-session", "wrong-method", "oversize")


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def counter(tmp_path):
    attempts = FailedAttempts(tmp_path / "counter")
    yield attempts
    attempts.close()


@pytest.fixture
def limits(counter, clock):
    return Limits(counter, clock)


def test_per_source_pause_doubles_to_thirty_and_calls_during_it_are_not_counted(
    limits, counter, clock
):
    for _ in range(4):
        assert limits.unnamed_failure("a", "unknown-session")
        assert limits.pause_left("a") == 0
    for expected in (1, 2, 4, 8, 16, 30, 30):
        assert limits.unnamed_failure("a", "unknown-session")
        assert limits.pause_left("a") == expected
        before = counter.total
        for kind in KINDS:
            assert limits.unnamed_failure("a", kind) is False
        assert counter.total == before
        clock.now += expected
        assert limits.pause_left("a") == 0
    assert counter.total == 11
    clock.now += 601  # every failure has aged past 10 minutes
    for _ in range(4):
        limits.unnamed_failure("a", "unknown-session")
        assert limits.pause_left("a") == 0
    limits.unnamed_failure("a", "unknown-session")
    assert limits.pause_left("a") == 1


def test_global_pause_starts_above_sixty_and_ends(limits, counter, clock):
    for i in range(60):
        assert limits.unnamed_failure(f"src-{i}", "unknown-session")
    assert all(limits.pause_left(f"src-{i}") == 0 for i in range(60))
    assert limits.unnamed_failure("src-60", "unknown-session")
    assert limits.pause_left("src-0") == 1
    assert limits.pause_left("never-seen") == 1
    before = counter.total
    for kind in KINDS:  # during the global pause nothing counts either
        assert limits.unnamed_failure("never-seen", kind) is False
    assert counter.total == before
    clock.now += 60
    assert limits.pause_left("src-0") == 0
    assert limits.unnamed_failure("src-0", "unknown-session")
    assert limits.pause_left("src-0") == 0


def test_a_flood_from_the_administrators_source_leaves_the_live_session_admitted(
    limits, counter, clock, tmp_path
):
    for _ in range(1000):  # each failure comes after the last pause
        clock.now += 31
        limits.unnamed_failure(ADMIN, "unknown-session")
    clock.now += 601  # the earlier pause is over and its failures have aged out
    sessions = SessionTable(clock)
    live = sessions.create_session(3)
    for _ in range(1000):
        limits.live_failure(ADMIN, "bad-assertion")
    assert limits.pause_left(ADMIN) == 0  # failures on a live session never start a pause
    for _ in range(5):  # now pause the source with failures that name no live session
        limits.unnamed_failure(ADMIN, "unknown-session")
    assert limits.pause_left(ADMIN) == 1
    assert limits.admitted(ADMIN, names_live_session=True)
    assert not limits.admitted(ADMIN, names_live_session=False)
    assert sessions.session(live.id) == live
    assert len(counter.recent()) == 1000
    names = {p.name for p in tmp_path.rglob("*")}
    assert not any(n.startswith("segment-") or n == "anchor.json" for n in names)


def test_a_flood_from_another_source_pauses_the_administrator_only_globally(limits, counter, clock):
    sessions = SessionTable(clock)
    live = sessions.create_session(3)
    for _ in range(1000):
        limits.unnamed_failure("198.51.100.7", "unknown-session")
        limits.live_failure("198.51.100.7", "bad-assertion")
    assert limits.pause_left(ADMIN) == 0
    assert limits.admitted(ADMIN, names_live_session=False)
    clock.now += 31
    for i in range(100):
        limits.unnamed_failure(f"192.0.2.{i}", "unknown-session")
    assert limits.pause_left(ADMIN) == 1  # the global pause, and nothing else
    assert limits.admitted(ADMIN, names_live_session=True)
    assert sessions.session(live.id) == live
    assert len(counter.recent()) == 1000


def test_a_source_with_no_counted_failure_for_ten_minutes_leaves_the_table(limits, clock):
    limits.unnamed_failure("a", "unknown-session")
    clock.now += 599
    assert limits.tracked_sources() == ["a"]
    clock.now += 1
    assert limits.tracked_sources() == []


def test_two_threads_at_the_fifth_failure_start_one_pause(counter, clock):
    class SlowCounter:
        total = property(lambda self: counter.total)

        def record(self, source, reason):
            time.sleep(0.05)
            return counter.record(source, reason)

    limits = Limits(SlowCounter(), clock)
    for _ in range(4):
        limits.unnamed_failure("a", "unknown-session")
    results = []
    barrier = threading.Barrier(2)

    def fifth():
        barrier.wait()
        results.append(limits.unnamed_failure("a", "unknown-session"))

    threads = [threading.Thread(target=fifth) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [False, True]
    assert counter.total == 5
    assert limits.pause_left("a") == 1
