"""A first enrollment on the server (D7): decision 98, G9 and cases 29 to 33.

Expected values come from the build plan (the code's alphabet and length, ten wrong codes, 600
seconds, G3's copy) and from `hashlib` and `base64` applied by hand to the inputs of G9's
fingerprint rule.
"""

import json
import logging
import re

import pytest
from approval_service_support import ADMIN, NOW, REFUSAL, ok
from approval_state_support import WHO
from enroll_support import (
    COPY,
    ENROLL_BEGIN,
    INSTALLER,
    LABEL,
    PK_TEXT,
    SECOND_ID,
    Enroller,
    credential_record,
    registration_for,
    shown,
)
from webauthn_support import CRED_ID, POINT, b64url


@pytest.fixture
def h(tmp_path):
    harness = Enroller(tmp_path, credential=None)
    yield harness
    harness.close()


def started(h):
    record = h.bootstrap()
    return record["session"], record["code"]


def test_the_record_holds_a_session_id_an_8_character_code_and_ten_minutes(h):  # decision 98
    record = h.bootstrap()
    assert re.fullmatch(r"[A-Za-z0-9_-]{22}", record["session"])
    assert re.fullmatch(r"[A-Z2-7]{8}", record["code"])  # G9: the RFC 4648 base32 alphabet
    assert record["expires_at"] == NOW + 600
    assert set(record) == {"session", "code", "expires_at"}
    assert h.bootstrap()["code"] != record["code"]  # drawn afresh for each record


def test_a_first_enrollment_from_creation_to_done(h):  # decision 98
    session, code = started(h)
    h.bound(session, code=code)
    status, evidence = h.installer("/v1/bootstrap/credential", {"session": session})
    assert status == 200 and evidence == ok(h.credential_route(session))
    assert evidence["public_key"] == b64url(POINT) and evidence["session"] == session
    assert evidence["credential_id"] == b64url(CRED_ID) and evidence["pk"] == PK_TEXT
    assert h.registry() == {"version": 0, "credentials": []}  # nothing before the confirmation
    status, answer = h.confirm(session, shown(CRED_ID, session))
    assert (status, answer) == (200, {"result": "done", "registry_version": 1})
    credential = h.registry()["credentials"][0]
    assert credential["id"] == b64url(CRED_ID) and credential["copy"] == COPY
    entry = h.owner.calls[-1]
    assert set(entry) == {"event", "request_id", "credential_id", "reason"}
    assert entry["request_id"].startswith("v0-") and entry["credential_id"] == b64url(CRED_ID)
    assert h.table().named(session) is None  # the record is done
    assert h.offer_raw(session, "register", code=code) == REFUSAL


def test_the_code_appears_only_where_g9_allows(h, tmp_path, capfd, caplog):  # G9, item 6
    caplog.set_level(logging.DEBUG)
    session, code = started(h)
    answers = [h.offer_raw(session, "register", code="WRONGCOD"), h.offer_raw(session, "register")]
    h.bound(session, code=code)  # the code is in the body of this one begin call
    answers.append(h.offer_raw(session, "register", code=code))  # sent again: refused
    answers.append(h.credential_route(session))
    status, evidence = h.installer("/v1/bootstrap/credential", {"session": session})
    answers.append(json.dumps(evidence).encode())
    status, done = h.confirm(session, shown(CRED_ID, session))
    answers.append(json.dumps(done).encode())
    assert status == 200
    h.close()
    seen = capfd.readouterr()
    stored = b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    held = (seen.out + seen.err + caplog.text).encode() + stored
    held += json.dumps(h.owner.calls).encode() + b"".join(answers)
    assert code.encode() not in held
    assert b"WRONGCOD" not in held


def test_the_code_is_never_in_a_refusal_an_entry_or_the_counter(h, tmp_path):  # G9, case 29
    session, code = started(h)
    h.bound(session, code=code)
    h.confirm(session, shown(CRED_ID, session))
    counted = (tmp_path / "counter" / "attempts.jsonl")
    wrong = h.offer_raw(session, "register", code="NOTTHECO")
    assert wrong == REFUSAL
    assert not counted.exists() or "NOTTHECO" not in counted.read_text()
    assert code not in json.dumps(h.owner.entries)


def test_a_missing_wrong_or_used_code_is_refused_and_registers_nothing(h):  # case 29
    session, code = started(h)
    assert h.offer_raw(session, "register") == REFUSAL
    assert h.offer_raw(session, "register", code="AAAAAAAA") == REFUSAL
    assert h.offer_raw(session, "register", code=code.lower()) == REFUSAL
    assert h.offer_raw(session, "register", code=7) == REFUSAL
    h.bound(session, code=code)
    assert h.offer_raw(session, "register", code=code) == REFUSAL  # a used code
    assert h.finish_raw(session, "register", {}, code=code) == REFUSAL
    assert ok(h.credential_route(session))["credential_id"] == b64url(CRED_ID)
    assert h.registry()["credentials"] == []


@pytest.mark.parametrize("sources", [1, 10], ids=["one source", "ten sources"])
def test_ten_wrong_codes_burn_the_record(h, sources):  # case 29
    session, code = started(h)
    for number in range(9):
        assert h.offer_raw(session, "register", f"198.51.100.{number % sources}",
                           code="AAAAAAAA") == REFUSAL
    assert h.table().record(session).state == "open"  # nine leave it open
    assert h.table().record(session).wrong_codes == 9
    assert h.offer_raw(session, "register", "198.51.100.0", code="AAAAAAAA") == REFUSAL
    assert h.table().record(session) is None  # the tenth burns it
    assert h.offer_raw(session, "register", code=code) == REFUSAL  # the right code is too late


def test_a_code_that_cannot_be_encoded_still_counts_as_wrong(h):  # case 29
    session, code = started(h)
    sent = json.dumps({"session": session, "step": "register", "label": LABEL})[:-1]
    body = (sent + ', "code": "\\ud800"}').encode()  # a JSON escape for a lone surrogate
    assert h.call("POST", ENROLL_BEGIN, body) == REFUSAL
    assert h.table().record(session).wrong_codes == 1


def test_nine_wrong_codes_leave_the_right_one_working(h):  # case 29
    session, code = started(h)
    for _ in range(9):
        h.offer_raw(session, "register", code="AAAAAAAA")
    assert ok(h.offer_raw(session, "register", code=code))["message"]["purpose"] == "register"


def test_wrong_codes_never_change_the_pauses_and_still_count_in_a_pause(h):  # G9, G4
    session, code = started(h)
    limits = h.service.public.limits
    for _ in range(9):
        h.offer_raw(session, "register", code="AAAAAAAA")
    assert limits.tracked_sources() == [] and limits.pause_left(ADMIN) == 0
    assert limits.admitted(ADMIN, names_live_session=False)
    assert ok(h.offer_raw(session, "register", code=code))["challenge"]  # no added wait
    other, other_code = started(h)
    for _ in range(6):  # a flood of calls with unknown session IDs pauses the address
        h.post("/v1/enroll/begin", {"session": "A" * 22, "step": "register"})
    assert limits.pause_left(ADMIN) > 0
    for _ in range(10):  # a wrong code on the live record during the pause counts
        h.offer_raw(other, "register", code="AAAAAAAA")
    assert h.table().record(other) is None
    assert h.offer_raw(other, "register", code=other_code) == REFUSAL


def test_a_second_device_is_ignored_once_the_first_has_registered(h):  # case 30
    session, code = started(h)
    h.bound(session, code=code)
    before = ok(h.credential_route(session))
    assert h.offer_raw(session, "register", code=code) == REFUSAL
    assert h.offer_raw(session, "bind", pk=b64url(bytes(32))) == REFUSAL
    assert ok(h.credential_route(session)) == before


def test_when_two_devices_begin_together_the_first_valid_registration_wins(h):  # case 30
    session, code = started(h)
    first = h.offer(session, "register", code=code)
    second = h.offer(session, "register", code=code)  # the other device, with the same code
    assert second == first  # one message and one nonce
    assert ok(h.finish_raw(session, "register", registration_for(first, CRED_ID), label=LABEL))
    late = registration_for(second, SECOND_ID)
    assert h.finish_raw(session, "register", late, label=LABEL) == REFUSAL
    assert h.table().record(session).state == "pending-confirm"
    h.bind(session)
    assert ok(h.credential_route(session))["credential_id"] == b64url(CRED_ID)


def test_a_confirmation_with_another_fingerprint_is_refused(h):  # case 32
    session, code = started(h)
    h.bound(session, code=code)
    for wrong in (shown(SECOND_ID, session), shown(CRED_ID, "A" * 22), "", "P24O MYH5 FW4E RT4P",
                  shown(CRED_ID, session).replace(" ", ""), None, 7):
        assert h.confirm(session, wrong)[0] == 409, wrong
    assert h.registry()["credentials"] == [] and h.owner.entries == []
    assert h.table().record(session).state == "pending-confirm"
    assert h.confirm(session, shown(CRED_ID, session))[0] == 200


def test_another_device_that_registers_first_is_never_confirmed(h):  # case 31
    session, code = started(h)
    h.bound(session, SECOND_ID, code=code)  # another device holds the link and the code
    on_the_administrators_device = shown(CRED_ID, session)  # the device they hold shows this
    assert h.confirm(session, on_the_administrators_device)[0] == 409
    assert h.registry()["credentials"] == [] and h.owner.entries == []
    h.clock.now = NOW + 600  # the administrator cancels, and the record ends
    assert h.confirm(session, shown(SECOND_ID, session))[0] == 404
    assert h.registry()["credentials"] == []


def test_the_confirmation_checks_the_copy_the_version_and_the_state(h):  # G3, case 24
    session, code = started(h)
    right = shown(CRED_ID, session)
    assert h.confirm(session, right)[0] == 409  # nothing registered yet
    h.bound(session, code=code)
    assert h.confirm(session, right, copy=b64url(b"\x02" + bytes(60)))[0] == 409
    assert h.confirm(session, right, copy=b64url(b"\x01" + bytes(10)))[0] == 409
    assert h.confirm(session, right, version=1)[0] == 409
    assert h.confirm(session, right, group="not-a-group")[0] == 409
    assert h.registry()["credentials"] == [] and h.owner.entries == []
    assert h.confirm(session, right, group="new")[0] == 200
    assert h.registry()["credentials"][0]["claimed"]["group"]


def test_a_record_ends_at_600_seconds_and_not_before(h):  # case 33
    session, code = started(h)
    h.clock.now = NOW + 599
    assert ok(h.offer_raw(session, "register", code=code))["message"]["expires_at"] == NOW + 600
    h.clock.now = NOW + 600
    assert h.offer_raw(session, "register", code=code) == REFUSAL
    assert h.installer("/v1/bootstrap/credential", {"session": session})[0] == 404


def test_the_right_code_at_599_seconds_registers_and_at_600_does_not(h):  # G9
    session, code = started(h)
    begun = h.offer(session, "register", code=code)
    h.clock.now = NOW + 600
    assert h.finish_raw(session, "register", registration_for(begun), label=LABEL) == REFUSAL
    assert h.table().named(session) is None and h.registry()["credentials"] == []


def test_a_record_is_refused_when_the_registry_isnt_empty(h):  # case 33
    session, code = started(h)
    h.service.state.enroll(0, credential_record(SECOND_ID), WHO)
    assert h.offer_raw(session, "register", code=code) == REFUSAL
    assert h.installer("/v1/bootstrap", {})[0] == 409  # and none starts
    assert h.installer("/v1/bootstrap/confirm", {
        "session": session, "fingerprint": "x", "registry_version": 1, "copy": COPY})[0] == 409


def test_the_installer_routes_take_the_installers_identity_only(h):  # G5
    session, code = started(h)
    for path, body in (("/v1/bootstrap", {}), ("/v1/bootstrap/credential", {"session": session}),
                       ("/v1/bootstrap/confirm", {"session": session})):
        assert h.internal("POST", path, body, token="good")[0] == 401  # the console's token
        assert h.internal("POST", path, body, token=None)[0] == 401
    assert h.internal("POST", "/v1/sessions", {"entry": "enroll"}, token="installer")[0] == 401
    assert INSTALLER.endswith(":approval-installer")


def test_the_installer_routes_refuse_what_they_dont_take(h):
    session, _ = started(h)
    assert h.installer("/v1/bootstrap", {"extra": 1})[0] == 400
    assert h.installer("/v1/bootstrap/credential", {"session": session, "x": 1})[0] == 400
    assert h.installer("/v1/bootstrap/credential", {"session": "A" * 22})[0] == 404
    assert h.installer("/v1/bootstrap/credential", {"session": session})[0] == 409  # not bound
    assert h.installer("/v1/bootstrap/confirm", {"session": session, "extra": 1})[0] == 400
    assert h.installer("/v1/bootstrap/confirm", {"session": 7})[0] == 400


def test_the_console_cannot_start_a_later_enrollment_on_an_empty_registry(h):
    status, body = h.internal("POST", "/v1/sessions", {"entry": "enroll"})
    assert status == 409 and not h.table().anything_live()
