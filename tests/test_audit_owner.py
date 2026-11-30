"""The audit owner's append: G1's version rule, flush before `written`, and the crash table."""

import json
import os
import stat
import threading

import pytest
from audit_owner_support import (
    ENROLL,
    REMOVE,
    Crash,
    body,
    expected_record,
    make_owner,
    record_bytes,
    stored,
)

from dmf_init.audit import AuditLog, AuditWriteError, Retention, Status, verify
from dmf_init.audit import chain as chain_module
from dmf_init.audit.segment import segments


def written(entries: list[dict], index: int) -> dict:
    return {"result": "written", "seq": entries[index]["seq"], "hash": entries[index]["hash"]}


def test_first_append_writes_genesis_then_the_entry(tmp_path):
    owner = make_owner(tmp_path)
    expected = expected_record(body(0, reason="first"))
    assert owner.append(ENROLL, body(0, reason="first")) == written(expected, 1)
    assert stored(tmp_path) == expected


def test_delayed_append_writes_one_entry(tmp_path):
    # A try waits at the owner's mutex while the same bytes are written by another route to the
    # record's lock. When the held try goes on, it appends nothing and answers the same.
    owner = make_owner(tmp_path)
    held: list[dict] = []
    owner._mutex.acquire()
    thread = threading.Thread(target=lambda: held.append(owner.append(ENROLL, body(0))))
    thread.start()
    second = owner._log.write_once({**body(0), "event": "enroll", "actor": "approval-service"})
    owner._mutex.release()
    thread.join()
    expected = expected_record(body(0))
    assert held == [written(expected, 1)]
    assert (second["seq"], second["hash"]) == (2, expected[1]["hash"])
    assert stored(tmp_path) == expected


def test_delayed_append_after_retention_appends_nothing(tmp_path):
    policy = Retention(segment_bytes=600, max_bytes=2500)
    owner = make_owner(tmp_path, policy)
    for version in range(14):
        assert owner.append(ENROLL, body(version))["result"] == "written"
    assert verify(tmp_path).status is Status.TRIMMED
    assert stored(tmp_path)[0]["seq"] > 2  # the entry of version 0 is gone
    before = record_bytes(tmp_path)
    assert owner.append(ENROLL, body(0)) == {"result": "refused"}
    assert record_bytes(tmp_path) == before


def test_held_try_after_retention_appends_nothing(tmp_path):
    # The owner holds a first try, a second try of the same bytes is written, and later
    # transactions trim that entry. Only then does the held try go on. It appends nothing.
    policy = Retention(segment_bytes=600, max_bytes=2500)
    owner = make_owner(tmp_path, policy)
    held: list[dict] = []
    owner._mutex.acquire()
    thread = threading.Thread(target=lambda: held.append(owner.append(ENROLL, body(0))))
    thread.start()
    for version in range(14):
        fields = {**body(version), "event": "enroll", "actor": "approval-service"}
        assert owner._log.write_once(fields)["seq"] == version + 2
    assert verify(tmp_path).status is Status.TRIMMED
    assert stored(tmp_path)[0]["seq"] > 2  # the entry of version 0 is gone
    before = record_bytes(tmp_path)
    owner._mutex.release()
    thread.join()
    assert held == [{"result": "refused"}]
    assert record_bytes(tmp_path) == before


def test_lost_reply_then_the_same_try_answers_the_same(tmp_path):
    owner = make_owner(tmp_path)
    owner.append(ENROLL, body(0))  # the caller never saw this answer
    expected = expected_record(body(0))
    assert owner.append(ENROLL, body(0)) == written(expected, 1)
    assert stored(tmp_path) == expected


@pytest.fixture
def fsyncs(monkeypatch):
    """Record each fsync as `file` or `dir`. `crash` names the fsync that stops the owner once."""
    log, crash = [], []
    real = os.fsync

    def spy(fd):
        kind = "dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file"
        log.append(kind)
        if crash and crash[0] == kind:
            crash.clear()
            raise Crash
        real(fd)

    monkeypatch.setattr(chain_module.os, "fsync", spy)
    return log, crash


@pytest.mark.parametrize("crash_at", ["file", "dir"])
def test_unflushed_entry_is_flushed_before_written(tmp_path, fsyncs, crash_at):
    log, crash = fsyncs
    owner = make_owner(tmp_path)
    owner.append(ENROLL, body(0))
    crash.append(crash_at)
    with pytest.raises(Crash):
        owner.append(ENROLL, body(1))
    log.clear()
    expected = expected_record(body(0), body(1))
    assert owner.append(ENROLL, body(1)) == written(expected, 2)
    assert log == ["file", "dir"]  # the found entry was made durable before the answer
    assert stored(tmp_path) == expected


@pytest.mark.parametrize("crash_at", ["file", "dir"])
def test_unflushed_entry_lost_in_the_crash_is_written_once(tmp_path, fsyncs, crash_at):
    _, crash = fsyncs
    owner = make_owner(tmp_path)
    owner.append(ENROLL, body(0))
    flushed = record_bytes(tmp_path)
    crash.append(crash_at)
    with pytest.raises(Crash):
        owner.append(ENROLL, body(1))
    ((_, path),) = segments(tmp_path)
    path.write_bytes(flushed)  # the machine crash dropped the unflushed line
    expected = expected_record(body(0), body(1))
    assert owner.append(ENROLL, body(1)) == written(expected, 2)
    assert stored(tmp_path) == expected


def test_crash_before_the_write_leaves_nothing_and_the_next_try_writes(tmp_path, monkeypatch):
    owner = make_owner(tmp_path)
    monkeypatch.setattr(AuditLog, "_write", lambda *args, **kwargs: (_ for _ in ()).throw(Crash()))
    with pytest.raises(Crash):
        owner.append(ENROLL, body(0))
    monkeypatch.undo()
    assert segments(tmp_path) == []
    assert owner.append(ENROLL, body(0)) == written(expected_record(body(0)), 1)


def test_half_written_last_line_is_cut_off_before_the_chain_check(tmp_path):
    owner = make_owner(tmp_path)
    owner.append(ENROLL, body(0))
    ((_, path),) = segments(tmp_path)
    with path.open("ab") as handle:
        handle.write(b'{"seq":3,"time":"2026-11-30T12:00:00Z","pr')  # no final line feed
    expected = expected_record(body(0), body(1))
    assert owner.append(ENROLL, body(1)) == written(expected, 2)
    assert stored(tmp_path) == expected
    assert verify(tmp_path).status is Status.OK


def test_crash_between_genesis_and_the_first_entry(tmp_path):
    # The two lines are one write, so a crash can leave the first alone, or the first with half
    # of the second.
    genesis = json.dumps(expected_record()[0], sort_keys=True, separators=(",", ":")) + "\n"
    for tail in ("", '{"seq":2,"ti'):
        directory = tmp_path / f"tail-{len(tail)}"
        directory.mkdir()
        (directory / "segment-00000001.jsonl").write_text(genesis + tail)
        expected = expected_record(body(0))
        assert make_owner(directory).append(ENROLL, body(0)) == written(expected, 1)
        assert stored(directory) == expected


@pytest.mark.parametrize(
    ("other", "why"),
    [
        ({**body(1), "reason": "changed"}, "same ID, another payload"),
        (body(0, tag="b"), "stale version"),
        (body(3), "skipped version"),
    ],
)
def test_refused_tries_leave_the_record_unchanged(tmp_path, other, why):
    owner = make_owner(tmp_path)
    owner.append(ENROLL, body(0))
    owner.append(ENROLL, body(1))
    before = record_bytes(tmp_path)
    assert owner.append(ENROLL, other) == {"result": "refused"}, why
    assert record_bytes(tmp_path) == before


@pytest.mark.parametrize(
    "request_id",
    ["v1", "v01-" + "a" * 32, "v0-" + "A" * 32, "v0-" + "a" * 31, "v-0-" + "a" * 32, 7, None],
)
def test_malformed_request_id_is_refused(tmp_path, request_id):
    owner = make_owner(tmp_path)
    assert owner.append(ENROLL, {**body(0), "request_id": request_id}) == {"result": "refused"}
    assert segments(tmp_path) == []


def test_first_transaction_must_be_version_zero(tmp_path):
    assert make_owner(tmp_path).append(ENROLL, body(1)) == {"result": "refused"}
    assert segments(tmp_path) == []


@pytest.mark.parametrize("first", [0, 1])
def test_held_identical_try_after_a_schema_refusal_is_refused_again(tmp_path, first):
    owner = make_owner(tmp_path)
    for version in range(first):
        owner.append(ENROLL, body(version))
    before = record_bytes(tmp_path)
    bad = {**body(first), "reason": "a biometric reason"}  # the schema never allows this word
    assert owner.append(ENROLL, bad) == {"result": "refused"}
    assert owner.append(ENROLL, bad) == {"result": "refused"}
    assert record_bytes(tmp_path) == before


def test_remove_follows_enroll_in_the_same_series(tmp_path):
    owner = make_owner(tmp_path)
    owner.append(ENROLL, body(0))
    expected = expected_record(body(0), body(1), events=("enroll", "remove"))
    assert owner.append(REMOVE, body(1)) == written(expected, 2)
    assert stored(tmp_path) == expected


def test_broken_record_is_an_unknown_outcome_and_appends_nothing(tmp_path):
    owner = make_owner(tmp_path)
    owner.append(ENROLL, body(0))
    ((_, path),) = segments(tmp_path)
    path.write_bytes(path.read_bytes().replace(b"cred-0", b"cred-9"))
    before = record_bytes(tmp_path)
    with pytest.raises(AuditWriteError):  # never `refused`
        owner.append(ENROLL, body(0))
    with pytest.raises(AuditWriteError):
        owner.append(ENROLL, body(1))
    assert record_bytes(tmp_path) == before
