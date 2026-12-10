"""The audit owner's `unseal` route: a strict body, the record written before the answer, and
no deduplication."""

import json

import pytest
from audit_owner_support import STAMP, body, make_owner, restated_hash, stored
from test_audit_owner_http import StandIn, call, owner_url  # noqa: F401

from dmf_init.approval.owner_client import AuditClient

UNSEAL = "/v1/unseal"
CORRELATION = "ab" * 16
CREDENTIAL = "Zm9vYmFy_-"


def unseal_body(**changes) -> dict:
    fields = {"correlation_id": CORRELATION, "credential_id": CREDENTIAL, "uv": True,
              "asserted_at": 1789999000, "claimed": {"subject": "alice", "source": "console"}}
    return {**fields, **changes}


def test_a_written_unseal_is_durable_and_has_the_approval_service_as_actor(tmp_path):
    owner = make_owner(tmp_path)
    answer = owner.append(UNSEAL, unseal_body())
    entries = stored(tmp_path)
    assert answer == {"result": "written", "seq": 2, "hash": entries[1]["hash"]}
    assert entries[1] == {
        "seq": 2, "time": STAMP, "prev": entries[0]["hash"], "event": "unseal",
        "actor": "approval-service", "request_id": CORRELATION, "credential_id": CREDENTIAL,
        "uv": True, "asserted_at": 1789999000,
        "claimed": {"subject": "alice", "source": "console"}, "hash": entries[1]["hash"]}
    assert entries[1]["hash"] == restated_hash(entries[1])
    owner.close()


def test_the_same_body_twice_writes_two_entries_and_leaves_the_version_rule_alone(tmp_path):
    owner = make_owner(tmp_path)
    assert owner.append("/v1/enroll", body(0))["result"] == "written"
    for _ in range(2):
        assert owner.append(UNSEAL, unseal_body())["result"] == "written"
    assert owner.append("/v1/enroll", body(1))["result"] == "written"  # the next version
    assert [e["event"] for e in stored(tmp_path)] == ["genesis", "enroll", "unseal", "unseal",
                                                      "enroll"]
    owner.close()


@pytest.mark.parametrize("bad", [
    {"extra": 1}, {"correlation_id": "AB" * 16}, {"credential_id": "a+b"},
    {"credential_id": "a" * 1025}, {"uv": 1}, {"asserted_at": True},
    {"claimed": {"subject": "alice", "source": "console", "x": 1}},
    {"claimed": {"subject": "alice", "source": "page"}},
])
def test_a_body_that_is_not_exactly_the_five_fields_is_refused_and_writes_nothing(tmp_path, bad):
    owner = make_owner(tmp_path)
    assert owner.append(UNSEAL, unseal_body(**bad)) == {"result": "refused"}
    assert stored(tmp_path) == []
    owner.close()


def test_every_field_is_required_and_the_body_is_an_object(tmp_path):
    owner = make_owner(tmp_path)
    for missing in unseal_body():
        fields = unseal_body()
        del fields[missing]
        assert owner.append(UNSEAL, fields) == {"result": "refused"}, missing
    for not_a_body in (None, [], "x"):
        assert owner.append(UNSEAL, not_a_body) == {"result": "refused"}
    owner.close()


@pytest.mark.parametrize("subject, accepted", [
    ("a" * 255, True), ("a" * 256, False), ("é" * 128, False), ("Renée 中文", True),
    ("", False), ("a\nb", False), ("a\udc80b", False),
])
def test_the_subject_is_one_to_255_bytes_with_no_control_character(tmp_path, subject, accepted):
    owner = make_owner(tmp_path)
    answer = owner.append(UNSEAL, unseal_body(claimed={"subject": subject, "source": "console"}))
    assert (answer["result"] == "written") is accepted
    if accepted:
        assert stored(tmp_path)[1]["claimed"]["subject"] == subject  # never normalized
    owner.close()


def test_the_services_client_reaches_the_route_over_the_channel(tmp_path, owner_url):  # noqa: F811
    url = owner_url(tmp_path, StandIn())
    token = tmp_path / "token"
    token.write_text("good\n")
    entry = {"event": "unseal", **unseal_body()}
    assert AuditClient(url, token)(entry)["result"] == "written"
    assert call(url, UNSEAL, unseal_body(), token=None)[0] == 401
    assert call(url, UNSEAL, unseal_body(), token="bad")[0] == 401
    assert [e["event"] for e in stored(tmp_path)] == ["genesis", "unseal"]
    assert json.dumps(stored(tmp_path)[1]).count("alice") == 1
