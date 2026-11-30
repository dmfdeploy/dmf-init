"""D6's approve flow on the public listener, and the limits as the listener applies them.

Rows of the case table that name D6 are 1, 2, 5 to 7, 13 and 14 here.
"""

import pytest
from approval_catalogue_support import (
    GOOD_DIGEST,
    OTHER,
    POLICIES,
    base_doc,
    build_mount,
    dump,
    second_entry,
)
from approval_service_support import (
    ADMIN,
    BEGIN,
    CREDENTIAL,
    RECIPIENT,
    REFUSAL,
    Harness,
    finish_response,
    independent_challenge,
    ok,
)
from webauthn_support import APPROVER_ID, RP_ID, b64url

from dmf_init.approval.public_http import MAX_BODY


@pytest.fixture
def h(tmp_path):
    harness = Harness(tmp_path)
    yield harness
    harness.close()


# ---- the approve flow (cases 1, 2, 5, 6, 7) ----

def test_begin_returns_what_the_page_shows_and_signs(h):
    created = h.create()
    begun = h.begin(created["session"])
    message = begun["message"]
    assert sorted(message) == ["entry", "epoch", "expires_at", "nonce", "policy_sha256",
                               "purpose", "recipient", "registry_version", "request_digest",
                               "rp_id", "session", "v"]
    assert (message["v"], message["purpose"], message["entry"]) == (
        1, "approve", "ops-admin-password-rotation")
    assert message["policy_sha256"] == (
        "2e08fe196b5610e6cc585c171e375395478243551b2be2bdf393d92a86b0a5d7")
    assert message["request_digest"] == (  # the plan's vector for password_length 32
        "0c7646cd3862b7a8707a759db02dc3d5e003b5579de0ecaa092f8818197f7d3e")
    assert (message["rp_id"], message["registry_version"], message["recipient"]) == (
        RP_ID, 1, RECIPIENT)
    assert message["session"] == created["session"] and message["expires_at"] == 1789999600
    assert len(message["epoch"]) == len(message["nonce"]) == 22
    assert begun["challenge"] == b64url(independent_challenge(message))
    assert begun["options"] == [b64url(APPROVER_ID)]
    assert begun["consequence"].startswith("Changes only the password of the OpenBao user")
    assert begun["code"] == created["code"] and len(begun["code"]) == 7


def test_a_valid_approval_releases_the_copy_once_and_the_state_is_asserted(h):  # case 1
    session, begun = h.started()
    assert h.flow_state(session) == "pending"
    assert ok(h.finish(session, finish_response(begun))) == {"copy": "copy-of-the-approver"}
    assert h.flow_state(session) == "asserted"
    assert h.finish(session, finish_response(begun)) == REFUSAL  # the copy goes out once
    assert h.table().session(session) is not None  # the session is still live after `finish`


def test_a_replay_on_a_new_session_is_refused(h):  # case 2
    first, begun = h.started()
    second, _ = h.started()
    assert h.finish(second, finish_response(begun)) == REFUSAL  # first's challenge, second's ID
    assert h.flow_state(second) == "pending"
    assert ok(h.finish(first, finish_response(begun)))["copy"]


def test_an_assertion_for_one_entry_on_a_session_for_another_is_refused(tmp_path):  # case 5
    doc = base_doc()
    second_entry(doc)
    mount = build_mount(tmp_path, dump(doc), {**POLICIES, "other.hcl": OTHER})
    harness = Harness(tmp_path / "svc", catalogue=mount)
    try:
        x, begun_x = harness.started({"entry": "rotate", "params": {}})
        y, begun_y = harness.started({"entry": "other", "params": {}})
        assert begun_x["message"]["policy_sha256"] == GOOD_DIGEST
        assert harness.finish(y, finish_response(begun_x)) == REFUSAL
        assert harness.finish(x, finish_response(begun_y)) == REFUSAL
        assert ok(harness.finish(x, finish_response(begun_x)))["copy"]
    finally:
        harness.close()


def test_the_session_link_alone_or_an_empty_assertion_gives_no_copy(h):  # case 6
    session, _ = h.started()
    assert b"copy" not in h.call("GET", f"/?session={session}")
    empty = {"raw_id": "", "client_data_json": "", "authenticator_data": "", "signature": ""}
    for response in ({}, empty, None, "x"):
        assert h.finish(session, response) == REFUSAL
    assert h.flow_state(session) == "pending"


def test_a_registered_credential_with_no_copy_ends_the_session_as_failed(tmp_path):  # case 7
    bare = {k: v for k, v in CREDENTIAL.items() if k != "copy"}
    harness = Harness(tmp_path, credential=bare)
    try:
        session, begun = harness.started()
        assert harness.finish(session, finish_response(begun)) == REFUSAL
        assert harness.table().session(session) is None
        assert harness.post(BEGIN, {"session": session}) == REFUSAL
        assert harness.counter().recent()[-1]["reason"] == "no-copy"
    finally:
        harness.close()


def test_a_bad_assertion_never_fails_the_session(h):  # case 13, the unit of the flood
    session, begun = h.started()
    for _ in range(100):
        assert h.finish(session, finish_response(begun, flags=0x01)) == REFUSAL
    assert h.flow_state(session) == "pending"
    assert ok(h.finish(session, finish_response(begun)))["copy"]


# ---- the limits as the listener applies them (cases 13 and 14) ----

def test_a_flood_from_the_administrators_address_changes_no_answer(h):  # cases 13 and 14
    session, begun = h.started()
    for number in range(1000):
        assert h.post(BEGIN, {"session": f"unknown-{number}"}) == REFUSAL
    for _ in range(1000):
        assert h.finish(session, finish_response(begun, flags=0x01)) == REFUSAL
    assert h.flow_state(session) == "pending"
    assert h.service.public.limits.pause_left(ADMIN) > 0  # the unknown IDs paused this source
    assert ok(h.finish(session, finish_response(begun)))["copy"]  # and the valid call still passed
    assert len(h.owner.entries) == 1  # the record holds the one enrollment
    ring = h.counter().recent()
    assert len(ring) == 1000 and h.counter().total >= 1000
    assert {entry["source"] for entry in ring} == {ADMIN}


def test_a_flood_from_other_sources_pauses_no_one_but_the_global_pause(h):  # case 13
    session, begun = h.started()
    for number in range(50):
        assert h.post(BEGIN, {"session": "A" * 22}, source=f"203.0.113.{number}") == REFUSAL
    assert h.service.public.limits.pause_left(ADMIN) == 0  # 50 failures, none from this source
    before = h.counter().total
    assert h.post(BEGIN, {"session": "A" * 22}) == REFUSAL
    assert h.counter().total == before + 1  # still counted: no pause applies to it
    for number in range(100):
        h.post(BEGIN, {"session": "A" * 22}, source=f"192.0.2.{number}")
    assert h.service.public.limits.pause_left("203.0.113.250") > 0  # the global pause: every source
    assert ok(h.finish(session, finish_response(begun)))["copy"]


def test_a_paused_source_is_not_counted_but_its_valid_call_passes(h):
    session, begun = h.started()
    for _ in range(5):
        h.post(BEGIN, {"session": "A" * 22}, source="203.0.113.9")
    paused = h.counter().total
    assert h.post(BEGIN, {"session": "A" * 22}, source="203.0.113.9") == REFUSAL
    assert h.call("GET", BEGIN, source="203.0.113.9") == REFUSAL
    assert h.call("POST", BEGIN, b" " * (MAX_BODY + 1), source="203.0.113.9") == REFUSAL
    assert h.counter().total == paused  # none of those counted during the pause
    assert ok(h.finish(session, finish_response(begun), source="203.0.113.9"))["copy"]


def test_a_failure_on_a_live_session_goes_to_the_counter_and_never_the_record(h):  # case 14
    session, begun = h.started()
    before = (len(h.owner.entries), h.counter().total)
    h.finish(session, finish_response(begun, flags=0x01))
    assert (len(h.owner.entries), h.counter().total) == (before[0], before[1] + 1)
    assert h.counter().recent()[-1]["reason"] == "user-verified"
