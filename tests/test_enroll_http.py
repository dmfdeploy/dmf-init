"""The enrollment routes on both listeners (D7): the uniform refusal, the body reader and the
deadlines, and the rule that no operation can be approved.

Public answers are the literal refusal or a `200`. The internal listener keeps its own words:
`400` for a body it can't use, `401` before a read, `404` for an unknown session, `409` for a
refusal and `202` while the audit owner hasn't answered.
"""

import json
import logging
import socket

import pytest
from approval_service_support import ADMIN, REFUSAL, REQUEST, ok, status_of
from enroll_support import (
    COPY,
    ENROLL_BEGIN,
    ENROLL_CREDENTIAL,
    ENROLL_FINISH,
    LABEL,
    PK_TEXT,
    Enroller,
    RaisingOwner,
    assertion_for,
    shown,
)
from webauthn_support import APPROVER_ID, CRED_ID, b64url

from dmf_init.approval import public_http
from dmf_init.approval.internal_http import InternalHandler
from dmf_init.approval.public_http import PublicHandler

PUBLIC_ROUTES = (ENROLL_BEGIN, ENROLL_FINISH, ENROLL_CREDENTIAL)
INTERNAL_ROUTES = ("/v1/bootstrap", "/v1/bootstrap/credential", "/v1/bootstrap/confirm")
METHODS = ("GET", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS")


@pytest.fixture
def h(tmp_path):
    harness = Enroller(tmp_path)
    yield harness
    harness.close()


def exchange(port: int, data: bytes, close_write: bool = False) -> bytes:
    """Send raw bytes to a real socket and return everything that comes back."""
    reply = b""
    with socket.create_connection(("127.0.0.1", port), timeout=10) as client:
        client.sendall(data)
        if close_write:
            client.shutdown(socket.SHUT_WR)
        try:
            while chunk := client.recv(65536):
                reply += chunk
        except ConnectionResetError:
            pass
    return reply


def public_head(path: str, length: int) -> bytes:
    return f"POST {path} HTTP/1.1\r\nHost: x\r\nContent-Length: {length}\r\n\r\n".encode()


def internal_head(path: str, length: int, token: str = "installer") -> bytes:
    return (f"POST {path} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {token}\r\n"
            f"Content-Length: {length}\r\n\r\n").encode()


# ---- the public listener: one refusal ----

def test_with_nothing_live_the_enrollment_routes_get_the_literal_refusal(h):
    h.table()._sessions.clear()
    for path in PUBLIC_ROUTES:
        for method in ("POST", *METHODS):
            assert h.call(method, path, b"{}") == REFUSAL, (method, path)


def test_every_failed_enrollment_call_gets_the_literal_refusal_and_a_good_one_a_200(h):
    session = h.later()
    ended = h.later()
    h.table().end_session(ended)
    wrong_method = [h.call(m, path) for m in METHODS for path in PUBLIC_ROUTES]
    bad_bodies = [h.call("POST", path, body) for path in PUBLIC_ROUTES for body in (
        b"", b"{", b"[]", b"null", b'{"session": 7}', b'{"session": "' + b"A" * 22 + b'"}',
        json.dumps({"session": ended, "step": "register"}).encode(),
        json.dumps({"session": session, "step": "register", "x": 1}).encode(),
        json.dumps({"session": session, "step": "approve"}).encode(),
        json.dumps({"session": session, "step": 7}).encode())]
    assert set(wrong_method + bad_bodies) == {REFUSAL}
    good = h.offer_raw(session, "register")
    assert good.startswith(b"HTTP/1.1 200 OK") and status_of(good) == 200


def test_an_expired_session_is_the_same_refusal(h):
    session = h.later()
    h.clock.now += 600
    assert h.offer_raw(session, "register") == REFUSAL
    assert h.credential_route(session) == REFUSAL


def test_a_body_over_16_kib_is_refused_before_any_parse_and_exactly_16_kib_is_not(h):
    session = h.later()
    before = h.counter().total
    body = json.dumps({"session": session, "step": "register", "label": LABEL}).encode()
    exact = body + b" " * (16 * 1024 - len(body))
    assert ok(h.call("POST", ENROLL_BEGIN, exact))["message"]["purpose"] == "register"
    over = exact + b" "
    assert h.call("POST", ENROLL_BEGIN, over, refused_early=True) == REFUSAL
    assert h.call("POST", ENROLL_BEGIN, b"{not json" + b" " * (16 * 1024),
                  refused_early=True) == REFUSAL
    assert h.counter().total == before + 2
    assert h.counter().recent()[-1]["reason"] == "oversize"
    chunked = h.call("POST", ENROLL_BEGIN, b"0\r\n\r\n", Transfer_Encoding="chunked",
                     Content_Length="5", refused_early=True)
    assert chunked == REFUSAL


@pytest.mark.parametrize("path", PUBLIC_ROUTES)
def test_a_slow_withheld_or_short_public_body_is_cut_off(h, monkeypatch, path):
    from approval_service_support import drip_then_read

    monkeypatch.setattr(public_http, "BODY_DEADLINE", 1.0)  # test code only
    monkeypatch.setattr(PublicHandler, "timeout", 5)  # longer than the drip interval
    session = h.later()
    before = h.counter().total
    reply, delay = drip_then_read(h.public_port, public_head(path, 100), interval=0.4)
    assert reply == REFUSAL and delay < 2.0  # one byte at a time: the deadline of 1 s
    assert exchange(h.public_port, public_head(path, 100)) == REFUSAL  # withheld
    complete = json.dumps({"session": session, "step": "register"}).encode()
    short = public_head(path, len(complete) + 50) + complete  # a whole call, fewer bytes than said
    assert exchange(h.public_port, short, True) == REFUSAL
    assert h.counter().total == before + 3
    assert h.table().named(session) is not None
    assert h.registry()["version"] == 1


def test_the_headers_alone_are_cut_off_at_the_connection_deadline(h, monkeypatch):
    from approval_service_support import drip_headers

    monkeypatch.setattr(public_http, "CONNECTION_DEADLINE", 1.0)  # test code only
    monkeypatch.setattr(PublicHandler, "timeout", 5)
    h.later()
    reply, delay = drip_headers(h.public_port, interval=0.2)
    assert reply == b"" and delay < 2.0


# ---- the internal listener ----

@pytest.mark.parametrize("path", INTERNAL_ROUTES)
def test_a_slow_withheld_or_short_internal_body_gets_400_and_changes_nothing(
    h, monkeypatch, path
):
    from approval_service_support import drip_then_read

    monkeypatch.setattr(public_http, "BODY_DEADLINE", 1.0)  # test code only
    monkeypatch.setattr(InternalHandler, "timeout", 5)
    reply, delay = drip_then_read(h.internal_port, internal_head(path, 100), interval=0.4)
    assert reply.split(b" ", 2)[1] == b"400" and delay < 2.0
    assert exchange(h.internal_port, internal_head(path, 100)).split(b" ", 2)[1] == b"400"
    short = exchange(h.internal_port, internal_head(path, 50) + b"{}", True)
    assert short.split(b" ", 2)[1] == b"400"
    assert not h.table().anything_live() and h.registry()["version"] == 1


@pytest.mark.parametrize("path", INTERNAL_ROUTES)
def test_an_oversize_internal_body_gets_413_unread_and_no_token_gets_401_first(h, path):
    over = internal_head(path, 16 * 1024 + 1)
    assert exchange(h.internal_port, over).split(b" ", 2)[1] == b"413"
    no_token = internal_head(path, 100, token="bad")
    assert exchange(h.internal_port, no_token.replace(b"Bearer bad", b"Basic x")
                    ).split(b" ", 2)[1] == b"401"  # before the body is read


def test_the_enrollment_start_takes_an_entry_name_and_nothing_else(h):
    status, body = h.internal("POST", "/v1/sessions", {"entry": "enroll"})
    assert status == 200 and set(json.loads(body)) == {"session", "code", "expires_at"}
    assert h.internal("POST", "/v1/sessions", {"entry": "enroll", "params": {}})[0] == 400
    assert h.internal("POST", "/v1/sessions", {"entry": "remove", "x": 1})[0] == 400
    assert h.internal("POST", "/v1/sessions", {"entry": "remove"})[0] == 200


def test_an_unknown_outcome_at_the_confirmation_is_202_and_it_completes_on_retry(tmp_path):
    h = Enroller(tmp_path, credential=None, owner=RaisingOwner())
    record = h.bootstrap()
    session = record["session"]
    h.bound(session, code=record["code"])
    h.owner.fail = ConnectionError("the owner isn't running")
    status, answer = h.confirm(session, shown(CRED_ID, session))
    assert (status, answer) == (202, {"result": "unknown"})
    assert h.registry()["credentials"] == [] and h.table().named(session) is not None
    h.owner.fail = None
    assert h.confirm(session, shown(CRED_ID, session))[0] == 200
    assert h.registry()["version"] == 1 and len(h.enroll_entries()) == 1
    h.close()


# ---- no operation can be approved ----

def test_a_running_service_still_answers_409_on_every_operation_session(tmp_path):
    h = Enroller(tmp_path, executor_for=None)
    assert h.internal("POST", "/v1/sessions", REQUEST)[0] == 409
    session = h.later()
    assert h.offer_raw(session, "approve") == REFUSAL  # no route turns an enrollment into one
    begun = h.offer(session, "register")
    assert begun["message"]["purpose"] == "register"
    assert h.internal("POST", "/v1/sessions", REQUEST)[0] == 409
    h.close()


def test_the_approve_routes_take_no_enrollment_session_and_the_reverse(h):
    session = h.later()
    assert h.post("/v1/approve/begin", {"session": session}) == REFUSAL
    approval, _ = h.started()
    assert h.offer_raw(approval, "register") == REFUSAL


# ---- logs (case 37, for D7's routes) ----

def test_no_enrollment_call_leaves_a_secret_in_a_log(h, tmp_path, capfd, caplog):
    caplog.set_level(logging.DEBUG)
    session = h.later()
    h.bound(session)
    begun = h.offer(session, "enroll-approve")
    response = assertion_for(begun, APPROVER_ID)
    refused = h.finish_raw(session, "enroll-approve", assertion_for(begun, CRED_ID))
    assert refused == REFUSAL
    prf = "prf-output-0f1e2d3c4b5a69788796a5b4c3d2e1f0"
    h.post(ENROLL_FINISH, {"session": session, "step": "enroll-approve", "prf": prf})
    one_time = ok(h.finish_raw(session, "enroll-approve", response))["secret"]
    done = h.copy_request(session, COPY, 1, one_time)
    assert ok(done)["result"] == "done"
    h.close()
    seen = capfd.readouterr()
    logged = seen.out + seen.err + caplog.text
    counted = (tmp_path / "counter" / "attempts.jsonl").read_text()
    for secret in (session, COPY, PK_TEXT, prf, one_time, *response.values(), b64url(CRED_ID)):
        assert secret not in logged, secret[:8]
        assert secret not in counted, secret[:8]
    assert counted and ADMIN in counted
