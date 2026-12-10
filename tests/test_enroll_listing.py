"""A removal's listing step on the server (D7b, decisions 113 and 42): cases 46 to 51.

The listing step is a removal session's first `begin`, with no `credential`. These tests run the
removal races and refusals of "Transaction protocol (G1)" through it. The expected values are the
plan's: one uniform refusal, an entry of three keys, and the registry's own bytes.
"""

import json
import secrets

import pytest
from approval_service_support import REFUSAL, ok
from approval_state_support import WHO
from enroll_support import (
    APPROVER_DATE,
    APPROVER_LABEL,
    SECOND_ID,
    THIRD_ID,
    Enroller,
    assertion_for,
    credential_record,
)
from test_enroll_transaction import together
from webauthn_support import APPROVER_ID, b64url

A, B, C = b64url(APPROVER_ID), b64url(SECOND_ID), b64url(THIRD_ID)


def registry_of(tmp_path, *more: bytes, **stored) -> Enroller:
    h = Enroller(tmp_path)
    for version, raw_id in enumerate(more, start=1):
        record = credential_record(raw_id, f"copy-of-{raw_id[0]:x}") | stored
        h.service.state.enroll(version, record, WHO)
    return h


@pytest.fixture
def two(tmp_path):
    h = registry_of(tmp_path, SECOND_ID)
    yield h
    h.close()


@pytest.fixture
def three(tmp_path):
    h = registry_of(tmp_path, SECOND_ID, THIRD_ID)
    yield h
    h.close()


def removes(h) -> int:
    return [e["event"] for e in h.owner.entries].count("remove")


def test_the_list_goes_only_to_a_live_removal_session(two, tmp_path):  # case 46
    listing = {"step": "remove-approve"}
    expired = two.later("remove")
    two.clock.now += 601
    enrolling, used = two.later("enroll"), two.later("remove")
    begun = two.begin_removal(used, A)
    assert ok(two.finish_raw(used, "remove-approve", assertion_for(begun, SECOND_ID)))
    unknown = b64url(secrets.token_bytes(32))
    for session in (enrolling, expired, used, unknown):
        assert two.post("/v1/enroll/begin", {"session": session, **listing}) == REFUSAL
    first = Enroller(tmp_path / "first", credential=None)
    try:
        record = first.bootstrap()["session"]
        assert first.post("/v1/enroll/begin", {"session": record, **listing}) == REFUSAL
    finally:
        first.close()


def test_a_registry_that_changes_after_the_list_refuses_the_second_begin(two):  # case 47
    session = two.later("remove")
    two.listed(session)
    two.service.state.enroll(2, credential_record(THIRD_ID), WHO)
    before = json.dumps(two.registry())
    assert two.offer_raw(session, "remove-approve", credential=A) == REFUSAL
    assert json.dumps(two.registry()) == before and removes(two) == 0


def test_a_registry_that_changes_after_the_second_begin_refuses_the_finish(two):  # case 47
    session = two.later("remove")
    begun = two.begin_removal(session, A)
    two.service.state.enroll(2, credential_record(THIRD_ID), WHO)
    assert two.finish_raw(session, "remove-approve", assertion_for(begun, SECOND_ID)) == REFUSAL
    assert two.enrolled_ids() == [A, B, C] and removes(two) == 0


def test_two_removals_from_the_same_list_of_two_commit_one(two):  # case 48
    one, other = two.later("remove"), two.later("remove")
    first, second = two.begin_removal(one, A), two.begin_removal(other, B)
    results = together(
        lambda: two.finish_raw(one, "remove-approve", assertion_for(first, SECOND_ID)),
        lambda: two.finish_raw(other, "remove-approve", assertion_for(second, APPROVER_ID)))
    assert sorted(r == REFUSAL for r in results) == [False, True]
    assert len(two.enrolled_ids()) == 1 and removes(two) == 1


def test_two_removals_from_a_list_of_three_commit_only_the_first(three):  # G1
    one, other = three.later("remove"), three.later("remove")
    first, second = three.begin_removal(one, A), three.begin_removal(other, B)
    assert ok(three.finish_raw(one, "remove-approve", assertion_for(first, THIRD_ID)))
    assert three.finish_raw(other, "remove-approve", assertion_for(second, THIRD_ID)) == REFUSAL
    assert three.enrolled_ids() == [B, C] and removes(three) == 1


def test_a_removal_that_names_a_passkey_removed_after_the_list_is_refused(three):  # case 49
    one, other = three.later("remove"), three.later("remove")
    three.listed(other)
    begun = three.begin_removal(one, C)
    assert ok(three.finish_raw(one, "remove-approve", assertion_for(begun, APPROVER_ID)))
    assert three.offer_raw(other, "remove-approve", credential=C) == REFUSAL
    assert three.enrolled_ids() == [A, B] and removes(three) == 1


def test_the_options_of_a_removal_hold_every_passkey_but_the_one_removed(two):
    session = two.later("remove")
    assert A in [entry["id"] for entry in two.listed(session)["passkeys"]]
    begun = two.offer(session, "remove-approve", credential=A)
    assert begun["options"] == [B]
    assert ok(two.finish_raw(session, "remove-approve", assertion_for(begun, SECOND_ID)))
    assert two.enrolled_ids() == [B] and removes(two) == 1


def test_a_removal_of_the_only_passkey_is_refused_and_sets_no_flow_field(tmp_path):
    h = registry_of(tmp_path)
    try:
        session = h.later("remove")
        assert [e["id"] for e in h.listed(session)["passkeys"]] == [A]
        assert h.offer_raw(session, "remove-approve", credential=A) == REFUSAL
        enr = h.service.public.enrollment._flows[session]
        assert (enr.removing, enr.options) == (None, frozenset())
        assert h.enrolled_ids() == [A] and removes(h) == 0
    finally:
        h.close()


def test_a_registry_that_changes_between_the_list_and_the_choice_is_still_refused(three):
    session = three.later("remove")
    three.listed(session)
    three.service.state.remove(three.registry()["version"], C, A, {})
    before = removes(three)
    assert three.offer_raw(session, "remove-approve", credential=B) == REFUSAL
    assert three.enrolled_ids() == [A, B] and removes(three) == before


def test_the_listing_step_answers_once_and_in_order(two):  # decision 113, G4
    again, skipped, late, twice = (two.later("remove") for _ in range(4))
    assert [e["id"] for e in two.listed(again)["passkeys"]] == [A, B]  # oldest first
    assert two.offer_raw(again, "remove-approve") == REFUSAL
    assert two.offer_raw(skipped, "remove-approve", credential=B) == REFUSAL
    two.begin_removal(late, B)
    assert two.offer_raw(late, "remove-approve") == REFUSAL
    two.begin_removal(twice, B)
    assert two.offer_raw(twice, "remove-approve", credential=B) == REFUSAL


def test_an_entry_holds_three_keys_and_nothing_a_copy_can_come_from(tmp_path):  # decision 42
    h = registry_of(tmp_path, SECOND_ID, claimed={"group": "g1"})
    try:
        raw = h.offer_raw(h.later("remove"), "remove-approve")
        entries = ok(raw)["passkeys"]
        assert all(set(entry) == {"id", "label", "date"} for entry in entries)
        stored = h.registry()["credentials"]
        assert stored[1]["claimed"] and stored[1]["copy"] and stored[1]["counter"] == 0
        for secret in ("copy-of-90", stored[0]["public_key"], "claimed", "counter", "g1"):
            assert secret.encode() not in raw
    finally:
        h.close()


def test_a_removal_session_lists_each_entry_with_its_label_and_date(two):
    entries = two.listed(two.later("remove"))["passkeys"]
    assert entries == [{"id": A, "label": APPROVER_LABEL, "date": APPROVER_DATE},
                       {"id": B, "label": "Passkey 90", "date": APPROVER_DATE}]
