"""Sessions and bootstrap records with an injected clock."""

from __future__ import annotations

from approval_state_support import Clock

from dmf_init.approval.sessions import SessionTable


def test_a_session_is_live_until_600_seconds_and_a_use_ends_it():
    clock = Clock(1000.0)
    table = SessionTable(clock)
    session = table.create_session(7)
    assert session.expires_at == 1600.0
    assert session.registry_version == 7
    assert len(session.id) == 22
    clock.now = 1599
    assert table.session(session.id) == session
    for _ in range(100):  # failed calls look the session up and change nothing
        assert table.session(session.id) == session
    clock.now = 1600
    assert table.session(session.id) is None
    clock.now = 1599
    table.end_session(session.id)
    assert table.session(session.id) is None
    assert table.session("unknown-id") is None


def test_a_new_table_knows_no_session_of_an_earlier_start():
    clock = Clock()
    session = SessionTable(clock).create_session(1)
    assert SessionTable(clock).session(session.id) is None


def test_ten_wrong_codes_burn_the_record_and_it_expires_at_600_seconds():
    clock = Clock(1000.0)
    table = SessionTable(clock)
    record = table.create_record()
    for _ in range(9):
        assert table.wrong_code(record.id).state == "open"
    assert table.record(record.id).wrong_codes == 9
    assert table.wrong_code(record.id).state == "burned"
    assert table.record(record.id) is None  # the right code now finds an unknown ID
    assert table.move_record(record.id, "pending-confirm") is None
    fresh = table.create_record()
    clock.now = 1599
    assert table.record(fresh.id) is not None
    clock.now = 1600
    assert table.record(fresh.id) is None


def test_a_record_moves_open_pending_confirm_done_and_anything_live_follows():
    clock = Clock(1000.0)
    table = SessionTable(clock)
    assert not table.anything_live()
    record = table.create_record()
    assert table.anything_live()
    assert table.move_record(record.id, "done") is None  # not the next state
    assert table.move_record(record.id, "pending-confirm").state == "pending-confirm"
    assert table.move_record(record.id, "done").state == "done"
    assert table.record(record.id) is None
    assert not table.anything_live()
    table.create_session(0)
    assert table.anything_live()
    clock.now = 1600
    assert not table.anything_live()
