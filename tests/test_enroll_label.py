"""The label and date on a new passkey's registry entry (D7b, cases 52 to 54, decisions 113, 114
and 119). The label comes with the accepted `register` finish and the service stamps the date
when it builds the transaction.
"""

import json
import logging
import time

import pytest
from approval_service_support import NOW, REFUSAL, ok
from approval_state_support import WHO
from enroll_support import (
    APPROVER_DATE,
    APPROVER_LABEL,
    COPY,
    LABEL,
    SECOND_ID,
    Enroller,
    RaisingOwner,
    assertion_for,
    credential_record,
    registration_for,
    shown,
)
from test_enroll_transaction import together
from webauthn_support import APPROVER_ID, CRED_ID, b64url

from dmf_init.approval.approve_flow import FlowRefused
from dmf_init.approval.enrollment import check_label
from dmf_init.approval.state import PENDING

A, NEW = b64url(APPROVER_ID), b64url(CRED_ID)
BUILT = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW))
FINISH = "/v1/enroll/finish"
TIMEOUT = TimeoutError("no answer")


@pytest.fixture
def h(tmp_path):
    harness = Enroller(tmp_path)
    yield harness
    harness.close()


def enrolled(h, label=LABEL, raw_id=CRED_ID):
    """A later enrollment up to its second request. Returns the session and that request."""
    session = h.later()
    h.bound(session, raw_id, label=label)
    return session, h.second_request(session)


def stored(h, credential_id=NEW) -> dict:
    return next(c for c in h.registry()["credentials"] if c["id"] == credential_id)


def pending(h) -> dict:
    return json.loads((h.service.state._dir / PENDING).read_text())


# ---- the label rule ----

@pytest.mark.parametrize("good", ["iPad, Chrome", "Anna's iPad", "a", "A" * 40, "Desk-2 v1.0"])
def test_a_label_of_the_rule_is_accepted(good):  # case 54
    assert check_label(good) == good


@pytest.mark.parametrize("bad", [
    "", "A" * 41, " iPad", "-iPad", "'iPad", "é", "Zoë", "iPad\n", "a\tb", "<b>", "a_b", "a/b",
    'a"b', "a;b", "iPad’s", "日本", 7, None, ["iPad"], b"iPad"])
def test_a_label_outside_the_rule_is_refused_with_the_fixed_word(bad):  # case 53
    with pytest.raises(FlowRefused) as refused:
        check_label(bad)
    assert refused.value.code == "label"


@pytest.mark.parametrize("bad", ["A" * 41, "é", "iPad\n", "<b>", 7, None, "", " x"])
def test_a_refused_label_stores_nothing_and_the_session_stays_open(h, bad):  # case 53
    session = h.later()
    begun = h.offer(session, "register")
    sent = registration_for(begun)
    assert h.finish_raw(session, "register", sent, label=bad) == REFUSAL
    assert ok(h.finish_raw(session, "register", sent, label="Kept")) == {"result": "registered"}
    h.bind(session)
    assert ok(h.post(FINISH, h.second_request(session)))["result"] == "done"
    assert [c["label"] for c in h.registry()["credentials"]] == [APPROVER_LABEL, "Kept"]


def test_a_register_finish_without_a_label_is_refused(h):  # case 54
    session = h.later()
    begun = h.offer(session, "register")
    body = {"session": session, "step": "register", "response": registration_for(begun)}
    assert h.post(FINISH, body) == REFUSAL
    assert ok(h.register(session)) == {"result": "registered"}


# ---- what is stored ----

def test_the_label_as_proposed_and_as_changed_is_stored_as_sent(h):  # case 54
    for raw_id, label in ((CRED_ID, "Anna's iPad"), (SECOND_ID, "iPad, Chrome")):
        session, request = enrolled(h, label, raw_id)
        assert ok(h.post(FINISH, request))["result"] == "done"
        assert stored(h, b64url(raw_id))["label"] == label


def test_an_entry_holds_the_label_and_the_build_time(h):  # decision 114, decision 119
    session, request = enrolled(h)
    assert ok(h.post(FINISH, request))["result"] == "done"
    assert (stored(h)["label"], stored(h)["date"]) == (LABEL, BUILT)
    assert set(h.owner.calls[-1]) == {"event", "request_id", "credential_id", "reason"}


# decision 119, case 39
def test_the_date_is_the_build_time_when_the_commit_is_sent_again_later(tmp_path):
    h = Enroller(tmp_path, owner=RaisingOwner())
    session, request = enrolled(h)
    h.owner.fail = TIMEOUT
    assert ok(h.post(FINISH, request)) == {"result": "unknown"}
    h.clock.now = NOW + 300
    h.owner.fail = None
    assert ok(h.post(FINISH, request))["result"] == "done"
    assert (stored(h)["label"], stored(h)["date"]) == (LABEL, BUILT)
    h.close()


# decision 119, case 39
def test_a_transaction_not_yet_written_keeps_its_build_time_when_it_runs_later(tmp_path):
    h = Enroller(tmp_path, owner=RaisingOwner())
    first, one = enrolled(h)
    second, two = enrolled(h, "Second", SECOND_ID)
    h.owner.fail = TIMEOUT
    assert ok(h.post(FINISH, one)) == {"result": "unknown"}
    assert ok(h.post(FINISH, two)) == {"result": "unknown"}  # its own entry isn't sent yet
    answers = iter([{"result": "refused"}])
    real = h.owner.append
    h.owner.fail, h.owner.append = None, lambda entry: next(answers, None) or real(entry)
    h.clock.now = NOW + 300
    assert h.post(FINISH, one) == REFUSAL  # the pending entry is refused, so nothing is stored
    assert ok(h.post(FINISH, two))["result"] == "done"
    assert (stored(h, b64url(SECOND_ID))["label"], stored(h, b64url(SECOND_ID))["date"]) == (
        "Second", BUILT)
    assert NEW not in h.enrolled_ids()
    h.close()


def test_pending_json_holds_the_label_and_date_before_the_commit(tmp_path):  # decision 119
    h = Enroller(tmp_path, owner=RaisingOwner())
    session, request = enrolled(h)
    h.owner.fail = TIMEOUT
    assert ok(h.post(FINISH, request)) == {"result": "unknown"}
    held = pending(h)["registry"]["credentials"][-1]
    assert (held["label"], held["date"]) == (LABEL, BUILT)
    h.owner.fail = None
    h.clock.now = NOW + 60
    assert ok(h.post(FINISH, request))["result"] == "done"
    assert stored(h)["date"] == BUILT
    h.close()


# ---- who can set it ----

# cases 30 and 31
def test_the_first_accepted_registration_keeps_its_label_and_the_second_is_refused(h):
    session = h.later()
    first = h.offer(session, "register")
    assert h.offer(session, "register") == first
    assert ok(h.finish_raw(session, "register", registration_for(first), label="Device-A"))
    late = registration_for(first, SECOND_ID)
    assert h.finish_raw(session, "register", late, label="Device-B") == REFUSAL
    h.bind(session)
    assert ok(h.post(FINISH, h.second_request(session)))["result"] == "done"
    assert stored(h)["label"] == "Device-A"
    assert "Device-B" not in json.dumps(h.registry()) + json.dumps(h.owner.entries)


def test_a_refused_registration_leaves_no_label_for_the_next(h):  # case 30
    session = h.later()
    begun = h.offer(session, "register")
    assert h.finish_raw(session, "register", {}, label="Device-A") == REFUSAL
    assert ok(h.finish_raw(session, "register", registration_for(begun), label="Device-B"))
    h.bind(session)
    assert ok(h.post(FINISH, h.second_request(session)))["result"] == "done"
    assert stored(h)["label"] == "Device-B"
    assert "Device-A" not in json.dumps(h.registry())


def test_label_and_date_are_refused_in_every_other_request(h):  # case 18
    session = h.later()
    assert ok(h.register(session)) == {"result": "registered"}
    for extra in ({"label": "Other"}, {"date": "2020-01-01T00:00:00Z"}):
        assert h.post("/v1/enroll/begin", {"session": session, "step": "bind",
                                           "pk": b64url(bytes(65)), **extra}) == REFUSAL
        assert h.post("/v1/enroll/credential", {"session": session, **extra}) == REFUSAL
    h.bind(session)
    begun = h.offer(session, "enroll-approve")
    for extra in ({"label": "Other"}, {"date": "2020-01-01T00:00:00Z"}):
        assert h.post("/v1/enroll/begin", {"session": session, "step": "enroll-approve",
                                           **extra}) == REFUSAL
        assert h.release(session, begun, **extra) == REFUSAL
    released = ok(h.release(session, begun))
    version = begun["message"]["registry_version"]
    for extra in ({"label": "Other"}, {"date": "2020-01-01T00:00:00Z"}):
        assert h.copy_request(session, COPY, version, released["secret"],
                              **extra) == REFUSAL
    assert ok(h.copy_request(session, COPY, version, released["secret"]))
    assert (stored(h)["label"], stored(h)["date"]) == (LABEL, BUILT)


def test_a_second_register_finish_changes_nothing(h):  # case 30
    session = h.later()
    begun = h.offer(session, "register")
    sent = registration_for(begun)
    assert ok(h.finish_raw(session, "register", sent, label="First"))
    assert h.finish_raw(session, "register", sent, label="Second") == REFUSAL
    h.bind(session)
    assert ok(h.post(FINISH, h.second_request(session)))["result"] == "done"
    assert stored(h)["label"] == "First"


# decision 114, case 31
def test_a_confirmation_takes_no_label_and_the_new_devices_label_is_kept(tmp_path):
    h = Enroller(tmp_path, credential=None)
    record = h.bootstrap()
    session, code = record["session"], record["code"]
    h.bound(session, code=code, label="Studio laptop")
    right = shown(CRED_ID, session)
    assert h.confirm(session, right, label="Other")[0] == 400
    assert h.confirm(session, right, date="2020-01-01T00:00:00Z")[0] == 400
    assert h.confirm(session, right)[0] == 200
    assert (stored(h)["label"], stored(h)["date"]) == ("Studio laptop", BUILT)
    h.close()


# ---- two writers ----

def test_the_enrollment_that_loses_the_version_check_stores_no_label(tmp_path):  # case 24
    h = Enroller(tmp_path)
    h.service.state.enroll(1, credential_record(SECOND_ID) | {"label": "Old", "date": BUILT}, WHO)
    one, first = enrolled(h, "Label-1")
    two, second = enrolled(h, "Label-2", APPROVER_ID[::-1])
    before = json.dumps(h.registry()["credentials"][:2])
    answers = together(lambda: h.post(FINISH, first), lambda: h.post(FINISH, second))
    assert sorted(a == REFUSAL for a in answers) == [False, True]
    winner = "Label-1" if answers[0] != REFUSAL else "Label-2"
    after = h.registry()["credentials"]
    assert json.dumps(after[:2]) == before and len(after) == 3
    assert after[2]["label"] == winner and after[2]["date"] == BUILT
    other = "Label-2" if winner == "Label-1" else "Label-1"
    assert other not in json.dumps(h.registry()) + json.dumps(h.owner.entries)
    h.close()


# ---- the removal's list and the logs ----

def test_the_removal_list_shows_the_label_and_date_in_the_registry(tmp_path):  # decision 113
    h = Enroller(tmp_path)
    session, request = enrolled(h)
    assert ok(h.post(FINISH, request))["result"] == "done"
    listed = h.listed(h.later("remove"))["passkeys"]
    assert listed == [{"id": A, "label": APPROVER_LABEL, "date": APPROVER_DATE},
                      {"id": NEW, "label": LABEL, "date": BUILT}]
    h.close()


def test_no_log_holds_a_label_a_date_or_a_credential_id(tmp_path, caplog, capfd):  # case 52
    caplog.set_level(logging.DEBUG)
    label = "Zq-Marker-Label"
    h = Enroller(tmp_path)
    session, request = enrolled(h, label)
    assert ok(h.post(FINISH, request))["result"] == "done"
    assert h.finish_raw(h.later(), "register", {}, label=label) == REFUSAL
    removal = h.later("remove")
    begun = h.begin_removal(removal, NEW)
    assert ok(h.finish_raw(removal, "remove-approve", assertion_for(begun, APPROVER_ID)))
    audit = json.dumps(h.owner.entries)
    h.close()
    seen = capfd.readouterr()
    logged = seen.out + seen.err + caplog.text
    for secret in (label, BUILT, NEW, b64url(APPROVER_ID)):
        assert secret not in logged, secret[:6]
    assert label not in audit and BUILT not in audit and '"label"' not in audit


# ---- a retry at an unknown outcome ----

DATE = "2020-01-01T00:00:00Z"


def committing_enrollment(tmp_path):
    h = Enroller(tmp_path, owner=RaisingOwner())
    session, request = enrolled(h)
    h.owner.fail = TIMEOUT
    assert ok(h.post(FINISH, request)) == {"result": "unknown"}
    return h, session, request


def test_a_committing_enrollment_refuses_other_steps_and_extra_keys(tmp_path):  # case 54, case 18
    h, session, request = committing_enrollment(tmp_path)
    sent = len(h.owner.calls)
    wrong = {"session": session, "response": {}}
    for step in ("register", "bind", "remove-approve"):
        assert h.post(FINISH, {**wrong, "step": step, "label": "Other"}) == REFUSAL
        assert h.post(FINISH, {**wrong, "step": step}) == REFUSAL
    for extra in ({"label": "Other"}, {"date": DATE}):
        assert h.post(FINISH, {**request, **extra}) == REFUSAL
    assert len(h.owner.calls) == sent  # a refused request does not send the entry again
    h.owner.fail = None
    h.clock.now = NOW + 60
    assert ok(h.post(FINISH, request))["result"] == "done"
    assert (stored(h)["label"], stored(h)["date"]) == (LABEL, BUILT)
    h.close()


def test_a_committing_removal_refuses_other_steps_and_extra_keys(tmp_path):  # case 54, case 18
    h = Enroller(tmp_path, owner=RaisingOwner())
    h.service.state.enroll(1, credential_record(SECOND_ID), WHO)
    session = h.later("remove")
    begun = h.begin_removal(session, A)
    response = assertion_for(begun, SECOND_ID)
    h.owner.fail = TIMEOUT
    assert ok(h.finish_raw(session, "remove-approve", response)) == {"result": "unknown"}
    sent = len(h.owner.calls)
    for step in ("register", "bind", "enroll-approve"):
        assert h.finish_raw(session, step, response, label="Other") == REFUSAL
    for extra in ({"label": "Other"}, {"date": DATE}):
        assert h.finish_raw(session, "remove-approve", response, **extra) == REFUSAL
    assert len(h.owner.calls) == sent
    h.owner.fail = None
    assert ok(h.finish_raw(session, "remove-approve", response))["result"] == "done"
    assert h.enrolled_ids() == [b64url(SECOND_ID)]
    h.close()


def test_a_committing_first_enrollment_retries_only_through_confirm(tmp_path):  # case 54, case 18
    h = Enroller(tmp_path, credential=None, owner=RaisingOwner())
    record = h.bootstrap()
    session = record["session"]
    h.bound(session, code=record["code"])
    h.owner.fail = TIMEOUT
    right = shown(CRED_ID, session)
    assert h.confirm(session, right) == (202, {"result": "unknown"})
    sent = len(h.owner.calls)
    for step in ("register", "bind"):
        assert h.finish_raw(session, step, {}, label="Other") == REFUSAL
        assert h.finish_raw(session, step, {}) == REFUSAL
    assert h.confirm(session, right, label="Other")[0] == 400
    assert h.confirm(session, right, date=DATE)[0] == 400
    assert len(h.owner.calls) == sent
    h.owner.fail = None
    h.clock.now = NOW + 60
    assert h.confirm(session, right)[0] == 200
    assert (stored(h)["label"], stored(h)["date"]) == (LABEL, BUILT)
    h.close()
