"""A label in use is refused at the register `begin` and again at the `finish` (decision 147,
cases 52, 53, 82 and 24).

The `begin` carries the label. A later enrollment whose label equals an enrolled label gets a
`200` with the one word `in-use`, before any message is built. The `finish` keeps its own check.
"""

import json
import logging

import pytest
from approval_service_support import REFUSAL, ok
from approval_state_support import WHO
from enroll_support import (
    APPROVER_LABEL,
    ENROLL_BEGIN,
    LABEL,
    SECOND_ID,
    Enroller,
    credential_record,
    registration_for,
)
from test_enroll_label import FINISH, enrolled
from test_enroll_transaction import together
from webauthn_support import APPROVER_ID, CRED_ID, b64url

IN_USE = {"label": "in-use"}
HELD = "Studio Laptop"


@pytest.fixture
def h(tmp_path):
    harness = Enroller(tmp_path)
    harness.service.state.enroll(1, credential_record(SECOND_ID) | {"label": HELD}, WHO)
    yield harness
    harness.close()


def body_of(raw: bytes) -> bytes:
    return raw.partition(b"\r\n\r\n")[2]


# ---- the compare rule ----

@pytest.mark.parametrize("sent", [
    HELD, "studio laptop", "STUDIO LAPTOP", "Studio  Laptop", "Studio Laptop ",
    "Studio   LAPTOP ", APPROVER_LABEL])
def test_a_label_equal_to_an_enrolled_one_under_the_rule_gets_in_use(h, sent):  # case 82
    session = h.later()
    assert h.offer(session, "register", label=sent) == IN_USE
    # The session stays as it was: a free name goes on from the same state.
    assert ok(h.register(session, label="Free name")) == {"result": "registered"}


@pytest.mark.parametrize("sent", [
    "Studio-Laptop", "Studio Laptop2", "Studio Lapto", "Studio, Laptop", "Studio Laptop.",
    "Studio Laptop'", "Approver 2"])
def test_a_label_that_differs_in_a_character_or_in_punctuation_passes(h, sent):  # case 82
    session = h.later()
    assert h.offer(session, "register", label=sent)["message"]["purpose"] == "register"


def test_the_in_use_answer_is_one_key_and_nothing_else(h):  # case 82
    raw = h.offer_raw(h.later(), "register", label=HELD.lower())
    assert json.loads(body_of(raw)) == IN_USE
    held = (b64url(APPROVER_ID), b64url(SECOND_ID))
    for text in ("challenge", "message", "exclude", "count", *held):
        assert text.encode() not in body_of(raw)


def test_the_in_use_answer_counts_as_no_failure(h):  # case 82
    session = h.later()
    before = h.counter().total
    for _ in range(12):
        assert h.offer(session, "register", label=HELD) == IN_USE
    assert h.counter().total == before
    assert h.offer(session, "register", label="Free name")["message"]["purpose"] == "register"


# ---- the checks before it ----

def test_a_request_that_fails_an_earlier_check_learns_nothing_about_names(h):  # case 82
    session = h.later()
    post = lambda **body: h.post(ENROLL_BEGIN, {"session": session, "step": "register", **body})  # noqa: E731
    assert post(label="Studio_Laptop") == REFUSAL  # outside the rule
    assert post(label=7) == REFUSAL
    assert post() == REFUSAL  # no label
    assert post(label=HELD, extra="x") == REFUSAL  # a key outside the set
    assert post(label=HELD, code="ABCDEFGH") == REFUSAL  # a code at a later enrollment
    removing = h.later("remove")
    assert h.offer_raw(removing, "register", label=HELD) == REFUSAL  # a removal session
    assert h.offer(session, "register", label=HELD) == IN_USE


def test_a_begin_after_the_register_step_is_refused_whatever_the_label(h):
    session = h.later()
    assert ok(h.register(session, label="Free name")) == {"result": "registered"}
    assert h.offer_raw(session, "register", label=HELD) == REFUSAL
    assert h.offer_raw(session, "register", label="Other name") == REFUSAL


def test_a_first_enrollment_never_gets_in_use(tmp_path):  # case 82
    h = Enroller(tmp_path, credential=None)
    record = h.bootstrap()
    begun = h.offer(record["session"], "register", code=record["code"], label=APPROVER_LABEL)
    assert begun["message"]["purpose"] == "register" and "label" not in begun
    h.close()


def test_a_later_enrollment_with_a_free_label_works_as_before(h):  # case 82
    session = h.later()
    begun = h.offer(session, "register", label=LABEL)
    assert begun["message"]["purpose"] == "register"
    assert begun["exclude"] == sorted([b64url(APPROVER_ID), b64url(SECOND_ID)])


# ---- the finish ----

@pytest.mark.parametrize("sent", [HELD, "studio laptop", "Studio  Laptop ", APPROVER_LABEL])
def test_a_register_finish_with_a_label_in_use_is_refused_and_stores_nothing(h, sent):  # case 82
    session = h.later()
    begun = h.offer(session, "register", label="Free name")
    response = registration_for(begun)
    before = json.dumps(h.registry())
    assert h.finish_raw(session, "register", response, label=sent) == REFUSAL
    assert json.dumps(h.registry()) == before
    # The same response with a free label is still accepted: the refusal was about the label.
    assert ok(h.finish_raw(session, "register", response, label="Free name")) == {
        "result": "registered"}


def unlabeled(raw_id: bytes) -> dict:
    """A registry entry that no path writes (decision 147): it has no `label`."""
    return {k: v for k, v in credential_record(raw_id).items() if k != "label"}


def test_a_registry_entry_without_a_label_gets_the_uniform_refusal_at_the_register_begin_and_finish(
        tmp_path):
    h = Enroller(tmp_path)
    try:
        # The finish: the session begins on a clean registry, then the entry appears.
        session = h.later()
        begun = h.offer(session, "register", label="Free name")
        h.service.state.enroll(1, unlabeled(SECOND_ID), WHO)
        before = json.dumps(h.registry())
        response = registration_for(begun)
        assert h.finish_raw(session, "register", response, label="Free name") == REFUSAL
        assert json.dumps(h.registry()) == before
        # The begin: a later session on the registry that now holds the entry.
        assert h.offer_raw(h.later(), "register", label="Free name") == REFUSAL
        assert json.dumps(h.registry()) == before
    finally:
        h.close()


# ---- two writers ----

def test_two_enrollments_from_one_version_with_one_label_commit_one(tmp_path):  # case 24, case 82
    h = Enroller(tmp_path)
    _, first = enrolled(h, "Same name", CRED_ID)
    _, second = enrolled(h, "Same name", APPROVER_ID[::-1])
    answers = together(lambda: h.post(FINISH, first), lambda: h.post(FINISH, second))
    assert sorted(a == REFUSAL for a in answers) == [False, True]
    assert [c["label"] for c in h.registry()["credentials"]] == [APPROVER_LABEL, "Same name"]
    h.close()


# ---- no log ----

def test_no_log_audit_entry_or_owner_call_holds_a_label_that_was_refused(
    tmp_path, caplog, capfd,
):  # cases 52 and 53
    caplog.set_level(logging.DEBUG)
    marker = "Zq-Marker-Label"
    h = Enroller(tmp_path)
    h.service.state.enroll(1, credential_record(SECOND_ID) | {"label": marker}, WHO)
    session = h.later()
    assert h.offer(session, "register", label=marker.upper()) == IN_USE
    begun = h.offer(session, "register", label="Free name")
    assert h.finish_raw(session, "register", registration_for(begun), label=marker) == REFUSAL
    audit = json.dumps(h.owner.entries)
    h.close()
    seen = capfd.readouterr()
    logged = seen.out + seen.err + caplog.text
    for text in (marker, marker.upper(), marker.lower()):
        assert text not in logged and text not in audit
