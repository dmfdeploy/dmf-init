"""The unseal flow through the real listeners: start, tap, submit, the record, the store.

Every share and key is made at run time. The store and the audit owner are fakes that record
the order of their calls.
"""

import json
import os
import threading

import pytest
from approval_service_support import CREDENTIAL, REFUSAL, Harness, finish_response, ok
from approval_state_support import Crash, FakeOwner
from webauthn_support import APPROVER_ID, b64url

from dmf_init.approval import unseal_flow
from dmf_init.approval.inner_seal import public_of, seal_inner
from dmf_init.approval.webauthn_purpose import key_digest

NOW = 1789999000
SUBMIT = "/v1/unseal/submit"


class Log(list):
    """The order of the owner's and the store's calls."""


class UnsealOwner(FakeOwner):
    def __init__(self, log: Log) -> None:
        super().__init__()
        self.log, self.records = log, []
        self.answer = None  # a fixed answer for an unseal entry, or an exception to raise
        self.gate = None  # an event that holds the first unseal entry
        self.crash = None  # "before" or "after" the write

    def __call__(self, entry: dict) -> dict:
        if entry["event"] != "unseal":
            return super().__call__(entry)
        self.log.append("record")
        if self.gate:
            self.gate.wait(5)
        if self.crash == "before":
            raise Crash
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is not None:
            return self.answer
        self.records.append(entry)
        if self.crash == "after":
            raise Crash
        return {"result": "written", "seq": 2, "hash": "h" * 64}


class Store:
    def __init__(self, log: Log) -> None:
        self.log, self.shares, self.result, self.crash = log, [], "unsealed", None

    def unseal(self, share_hex: str) -> str:
        self.log.append("store")
        if self.crash == "before":
            raise Crash
        self.shares.append(share_hex)
        if self.crash == "after":
            raise Crash
        return self.result


class Rig(Harness):
    def __init__(self, tmp_path, credential=CREDENTIAL) -> None:
        self.log = Log()
        self.store = Store(self.log)
        self.private = os.urandom(32)
        self.share = os.urandom(32).hex()
        self.key_file = tmp_path / "unseal-key"
        self.key_file.write_bytes(self.private)
        self.config_extra = {"unseal_key_file": self.key_file, "store": self.store}
        super().__init__(tmp_path / "svc", credential=credential)

    def make_owner(self):
        self.unseal_owner = UnsealOwner(self.log)
        return self.unseal_owner

    def package(self, share=None, private=None) -> str:
        public = public_of(private or self.private)
        return b64url(seal_inner(public, (share or self.share).encode()))

    def start(self, subject="alice"):
        status, raw = self.internal("POST", "/v1/sessions", {"entry": "unseal", "subject": subject})
        return status, raw

    def asserted(self, subject="alice") -> str:
        """Start, begin and finish a session as the console and the page. Returns its ID."""
        status, raw = self.start(subject)
        assert status == 200, raw
        session = json.loads(raw)["session"]
        begun = ok(self.post("/v1/unseal/begin", {"session": session}))
        self.begun = begun
        ok(self.post("/v1/unseal/finish", {"session": session,
                                           "response": finish_response(begun)}))
        return session

    def submit(self, session, package=None):
        return self.post(SUBMIT, {"session": session, "package": package or self.package()})


@pytest.fixture
def rig(tmp_path):
    rig = Rig(tmp_path)
    yield rig
    rig.close()


def test_a_tap_and_one_submit_writes_the_record_first_and_calls_the_store_once(rig):
    session = rig.asserted("alice")
    assert rig.begun["message"]["purpose"] == "unseal"
    assert rig.begun["message"]["recipient"] == key_digest(public_of(rig.private))
    assert ok(rig.submit(session)) == {"result": "unsealed"}
    assert rig.log == ["record", "store"]
    assert rig.store.shares == [rig.share]
    entry, = rig.unseal_owner.records
    assert entry["credential_id"] == b64url(APPROVER_ID)
    assert (entry["uv"], entry["asserted_at"]) == (True, NOW)
    assert entry["claimed"] == {"subject": "alice", "source": "console"}
    assert len(entry["correlation_id"]) == 32
    assert session not in str(entry) and rig.share not in str(entry)


def test_every_store_outcome_reaches_the_page_as_its_word(rig):
    for outcome in ("already-unsealed", "sealed", "refused", "unknown"):
        rig.store.result = outcome
        assert ok(rig.submit(rig.asserted())) == {"result": outcome}


def test_a_replay_is_refused_and_does_nothing(rig):
    session = rig.asserted()
    rig.submit(session)
    assert rig.submit(session) == REFUSAL
    assert rig.log == ["record", "store"]


def test_a_submit_before_the_tap_is_refused_and_the_session_stays_usable(rig):
    status, raw = rig.start()
    session = json.loads(raw)["session"]
    assert rig.submit(session) == REFUSAL  # new
    begun = ok(rig.post("/v1/unseal/begin", {"session": session}))
    assert rig.submit(session) == REFUSAL  # pending
    ok(rig.post("/v1/unseal/finish", {"session": session, "response": finish_response(begun)}))
    assert ok(rig.submit(session)) == {"result": "unsealed"}
    assert rig.log == ["record", "store"]


TEST_BYTES = b64url(b"first passkey copy: test bytes")  # the old first copy: too short to open


@pytest.mark.parametrize("package", [None, 5, "", "a" * 401, "not base64url!", "AAAA=", "x",
                                     TEST_BYTES])
def test_a_bad_package_uses_the_session_up_before_any_record(rig, package):
    session = rig.asserted()
    assert rig.post(SUBMIT, {"session": session, "package": package}) == REFUSAL
    assert rig.log == []
    assert rig.submit(session) == REFUSAL  # burned


@pytest.mark.parametrize("make", [
    lambda rig: rig.package(private=os.urandom(32)),  # sealed to another key
    lambda rig: b64url(os.urandom(112)),  # random bytes of the right size
    lambda rig: rig.package(share="not hex at all"),  # opens, but isn't a share
])
def test_a_package_that_does_not_open_leaves_a_record_and_no_store_call(rig, make):
    session = rig.asserted()
    assert rig.submit(session, make(rig)) == REFUSAL
    assert rig.log == ["record"]
    assert rig.submit(session) == REFUSAL


def test_an_unknown_or_unparseable_session_burns_nothing(rig):
    session = rig.asserted()
    for ident in ("nope", "", 7, None, [session]):
        assert rig.post(SUBMIT, {"session": ident, "package": rig.package()}) == REFUSAL
    assert rig.call("POST", SUBMIT, b"{not json") == REFUSAL
    assert ok(rig.submit(session)) == {"result": "unsealed"}


@pytest.mark.parametrize("answer", [
    {"result": "refused"}, ConnectionError("down"), TimeoutError("lost"), {"result": "maybe"},
    {}])
def test_any_owner_answer_but_written_stops_everything_with_no_retry(rig, answer):
    rig.unseal_owner.answer = answer
    session = rig.asserted()
    assert rig.submit(session) == REFUSAL
    assert rig.log == ["record"]  # one attempt, no open, no store
    assert rig.submit(session) == REFUSAL


def test_two_submits_at_once_make_one_record_and_one_store_call(rig):
    rig.unseal_owner.gate = threading.Event()
    session = rig.asserted()
    first = []
    thread = threading.Thread(target=lambda: first.append(rig.submit(session)))
    thread.start()
    while "record" not in rig.log:
        threading.Event().wait(0.01)
    assert rig.submit(session) == REFUSAL  # the first holds `used`
    rig.unseal_owner.gate.set()
    thread.join(5)
    assert ok(first[0]) == {"result": "unsealed"}
    assert rig.log == ["record", "store"]


@pytest.mark.parametrize("where, log, shares", [
    ("owner-before", ["record"], 0), ("owner-after", ["record"], 0), ("open", ["record"], 0),
    ("store-before", ["record", "store"], 0), ("store-after", ["record", "store"], 1)])
def test_a_crash_at_each_boundary_acts_at_most_once_and_the_session_does_not_return(
        rig, monkeypatch, where, log, shares):
    kind, _, when = where.partition("-")
    if kind == "owner":
        rig.unseal_owner.crash = when
    elif kind == "store":
        rig.store.crash = when
    else:
        def crash(*args):
            raise Crash

        monkeypatch.setattr(unseal_flow, "open_inner", crash)
    session = rig.asserted()
    with pytest.raises(Crash):
        rig.submit(session)
    assert (rig.log, len(rig.store.shares)) == (log, shares)
    rig.unseal_owner.crash = rig.store.crash = None
    assert rig.submit(session) == REFUSAL
    assert rig.log == log


def test_a_crash_after_used_and_before_the_record_leaves_no_action_after_a_restart(rig):
    rig.unseal_owner.crash = "before"
    session = rig.asserted()
    with pytest.raises(Crash):
        rig.submit(session)
    rig.close()
    (rig.key_file.parent / "again").mkdir()
    again = Rig(rig.key_file.parent / "again")
    try:
        assert again.submit(session) == REFUSAL  # sessions end with the process
        assert again.log == [] and rig.store.shares == []
    finally:
        again.close()


def test_the_key_must_be_the_one_the_assertion_named(rig):
    session = rig.asserted()
    rig.key_file.write_bytes(os.urandom(32))
    assert rig.submit(session) == REFUSAL
    assert rig.log == []


def test_an_unseal_session_is_not_an_approve_session_and_the_reverse(rig):
    session = rig.asserted()
    assert rig.post("/v1/approve/begin", {"session": session}) == REFUSAL
    approve = rig.create()["session"]
    ok(rig.post("/v1/approve/begin", {"session": approve}))
    assert rig.post("/v1/unseal/begin", {"session": approve}) == REFUSAL
    assert rig.submit(approve) == REFUSAL


@pytest.mark.parametrize("subject, accepted", [
    ("a" * 255, True), ("a" * 256, False), ("Renée 中文", True), ("a\x1fb", False),
    ("", False), (7, False), (None, False)])
def test_start_checks_the_subject(rig, subject, accepted):
    status, _ = rig.start(subject)
    assert (status == 200) is accepted


def test_start_takes_only_the_entry_and_the_subject_from_the_console(rig):
    for body in ({"entry": "unseal"}, {"entry": "unseal", "subject": "a", "params": {}}):
        assert rig.internal("POST", "/v1/sessions", body)[0] == 400
    rig.identity = {"username": "system:serviceaccount:dmf-approval:approval-installer",
                    "audiences": ["approval-service"]}
    assert rig.start()[0] == 401


def test_a_service_without_the_key_and_store_does_not_start_a_session(tmp_path):
    h = Harness(tmp_path)
    try:
        assert h.internal("POST", "/v1/sessions", {"entry": "unseal", "subject": "a"})[0] == 409
    finally:
        h.close()


def test_a_failed_unlock_puts_no_share_key_or_session_in_a_log_or_output(rig, caplog, capfd):
    caplog.set_level("DEBUG")
    seen = []
    for package in (rig.package(private=os.urandom(32)), TEST_BYTES, "not base64url!"):
        session = rig.asserted()
        seen.append(session)
        assert rig.submit(session, package) == REFUSAL
    rig.unseal_owner.answer = {"result": "refused"}
    seen.append(rig.asserted())
    assert rig.submit(seen[-1]) == REFUSAL
    out = capfd.readouterr()
    text = caplog.text + out.out + out.err
    for secret in (rig.share, rig.private.hex(), b64url(rig.private), *seen):
        assert secret not in text


def test_a_passkey_with_no_stored_copy_ends_the_session_at_the_tap(tmp_path):
    rig = Rig(tmp_path, credential={**CREDENTIAL, "copy": ""})
    try:
        session = json.loads(rig.start()[1])["session"]
        begun = ok(rig.post("/v1/unseal/begin", {"session": session}))
        response = {"session": session, "response": finish_response(begun)}
        assert rig.post("/v1/unseal/finish", response) == REFUSAL
        assert rig.post("/v1/unseal/finish", response) == REFUSAL  # the session ended
        assert rig.submit(session) == REFUSAL and rig.log == []
    finally:
        rig.close()


@pytest.mark.parametrize("change", ["extra field", "package is null", "package is missing"])
def test_a_submit_body_that_is_not_exactly_session_and_package_uses_the_session_up(rig, change):
    session = rig.asserted()
    fields = {"session": session, "package": rig.package()}
    if change == "extra field":
        fields["extra"] = 1
    elif change == "package is null":
        fields["package"] = None
    else:
        del fields["package"]
    assert rig.post(SUBMIT, fields) == REFUSAL
    assert rig.log == []  # no record, no store call
    assert rig.submit(session) == REFUSAL  # replay refused


def test_a_body_over_the_http_limit_is_refused_unread_and_burns_nothing(rig):
    session = rig.asserted()
    big = json.dumps({"session": session, "package": "A" * 20000}).encode()
    assert rig.call("POST", SUBMIT, big, refused_early=True) == REFUSAL
    assert rig.log == []
    assert ok(rig.submit(session)) == {"result": "unsealed"}  # the same session still works
