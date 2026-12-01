"""The excluded list of a later enrollment (D7d, decision 134): the register `begin` of a live
`enroll` session names the registry's credential IDs and nothing else from the registry.

Expected values are the registry's own IDs, encoded and sorted here by hand.
"""

import logging

import pytest
from approval_service_support import REFUSAL, ok
from approval_state_support import WHO
from enroll_support import (
    DIGESTS,
    SECOND_ID,
    THIRD_ID,
    Enroller,
    assertion_for,
    credential_record,
    registration_for,
)
from webauthn_support import APPROVER_ID, CRED_ID, b64url


@pytest.fixture
def h(tmp_path):
    harness = Enroller(tmp_path)
    # Stored order is the order of enrollment, which differs from the sorted order.
    harness.service.state.enroll(1, credential_record(THIRD_ID, "copy-of-c"), WHO)
    harness.service.state.enroll(2, credential_record(SECOND_ID, "copy-of-b"), WHO)
    yield harness
    harness.close()


def sorted_ids(*raw_ids):
    return sorted(b64url(i) for i in raw_ids)


HELD = (APPROVER_ID, THIRD_ID, SECOND_ID)


def test_a_later_enrollment_begin_lists_the_sorted_ids_beside_the_message(h):  # case 73
    stored = h.enrolled_ids()  # stored in the order of enrollment, not sorted
    assert stored == [b64url(i) for i in HELD]
    assert stored != sorted(stored)
    begun = h.offer(h.later(), "register")
    assert set(begun) == {"message", "challenge", "exclude"}
    assert begun["exclude"] == sorted_ids(*HELD)


def test_the_list_holds_only_ids_no_label_date_key_or_count(h):  # case 73
    stored = {"label": "Zq-Marker-Label", "date": "2020-01-01T00:00:00Z"}
    h.service.state.enroll(3, credential_record(CRED_ID) | stored, WHO)
    begun = h.offer(h.later(), "register")
    assert begun["exclude"] == sorted_ids(*HELD, CRED_ID)
    assert all(isinstance(i, str) for i in begun["exclude"])
    assert set(begun) == {"message", "challenge", "exclude"}
    assert "Zq-Marker-Label" not in repr(begun) and "2020-01-01" not in repr(begun)
    assert "copy-of" not in repr(begun)


def test_the_repeat_begin_reads_the_registry_again(h):  # case 73
    session = h.later()
    first = h.offer(session, "register")
    assert first["exclude"] == sorted_ids(*HELD)
    h.service.state.enroll(3, credential_record(CRED_ID), WHO)  # another session's enrollment
    again = h.offer(session, "register")
    assert again["exclude"] == sorted_ids(*HELD, CRED_ID)
    assert (again["message"], again["challenge"]) == (first["message"], first["challenge"])


def test_a_removal_committed_between_two_begins_shrinks_the_list(h):  # case 73
    session = h.later()
    assert h.offer(session, "register")["exclude"] == sorted_ids(*HELD)
    removal = h.later("remove")
    begun = h.begin_removal(removal, b64url(SECOND_ID))
    assert ok(h.finish_raw(removal, "remove-approve", assertion_for(begun, APPROVER_ID)))
    assert h.offer(session, "register")["exclude"] == sorted_ids(APPROVER_ID, THIRD_ID)


def test_the_list_is_the_registrys_at_each_call_and_finish_ignores_it(h):  # case 73
    session = h.later()
    begun = h.offer(session, "register")
    assert begun["exclude"] == sorted_ids(*HELD)
    h.service.state.enroll(3, credential_record(CRED_ID), WHO)
    # A repeat `begin` that passes its checks lists the new set.
    assert h.offer(session, "register")["exclude"] == sorted_ids(*HELD, CRED_ID)
    # `finish` is unchanged by the list: a moved registry version refuses it, as before.
    answer = h.finish_raw(
        session, "register", registration_for(begun, bytes(range(1, 17))), label="x"
    )
    assert answer == REFUSAL


def test_a_first_enrollment_begin_answers_with_message_and_challenge_only(tmp_path):  # case 73
    h = Enroller(tmp_path, credential=None)
    record = h.bootstrap()
    begun = h.offer(record["session"], "register", code=record["code"])
    assert set(begun) == {"message", "challenge"}
    again = h.offer(record["session"], "register", code=record["code"])
    assert set(again) == {"message", "challenge"}
    h.close()


def test_a_call_that_fails_a_check_gets_the_uniform_refusal_and_no_list(h):  # case 73
    assert h.offer_raw(h.later("remove"), "register") == REFUSAL  # kind
    assert h.offer_raw("A" * 22, "register") == REFUSAL  # unknown session
    session = h.later()
    assert h.offer_raw(session, "register", extra="x") == REFUSAL  # unknown key
    assert h.offer_raw(session, "register", code="ABCDEFGH") == REFUSAL  # key not in the set
    assert ok(h.register(session)) == {"result": "registered"}
    assert h.offer_raw(session, "register") == REFUSAL  # stage `registered`


def test_the_message_and_challenge_are_unchanged_by_the_list(h):  # case 73
    begun = h.offer(h.later(), "register")
    assert "exclude" not in begun["message"]
    assert len(begun["message"]) == 12
    assert begun["message"]["registry_version"] == 3
    assert begun["message"]["request_digest"] == DIGESTS["register"]


def test_no_id_of_the_list_reaches_a_log(tmp_path, caplog, capfd):  # case 52
    caplog.set_level(logging.DEBUG)
    h = Enroller(tmp_path)
    h.service.state.enroll(1, credential_record(SECOND_ID), WHO)
    session = h.later()
    h.offer(session, "register")
    h.offer(session, "register")
    h.offer_raw(h.later("remove"), "register")
    h.close()
    seen = capfd.readouterr()
    logged = seen.out + seen.err + caplog.text
    for raw in (APPROVER_ID, SECOND_ID):
        for form in (b64url(raw), raw.hex(), raw.hex().upper(), repr(raw), str(list(raw))):
            assert form not in logged, form
