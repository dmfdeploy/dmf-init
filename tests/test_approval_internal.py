"""D6 on the internal listener: token review before the body, `409`, `400`, and no switch.

Rows of the case table: 12, 17, 18 and 19, and the paragraph after the table. The console's
name is a literal here. The review is a stand-in that returns what the API server would.
"""

import dataclasses
import json
import re
from pathlib import Path

import pytest
from approval_service_support import (
    CONSOLE,
    REQUEST,
    Harness,
    drip_headers,
    drip_request_line,
    drip_then_read,
    executor,
)

from dmf_init.approval import public_http
from dmf_init.approval.public_http import MAX_BODY
from dmf_init.approval.service import ServiceConfig

SOURCE = Path(__file__).resolve().parent.parent / "src" / "dmf_init" / "approval"
CREATE = "/v1/sessions"
INSTALLER = "system:serviceaccount:dmf-approval:approval-installer"


@pytest.fixture
def h(tmp_path):
    harness = Harness(tmp_path)
    yield harness
    harness.close()


def nothing_created(h) -> bool:
    return not h.table().anything_live()


def padded(obj: dict, size: int) -> bytes:
    body = json.dumps(obj).encode()
    return body + b" " * (size - len(body))


def test_healthz_is_a_fixed_200_with_no_token(h):  # case 17
    assert h.internal("GET", "/healthz", token=None) == (200, b'{"status": "ok"}')
    assert h.internal("GET", "/healthz", token="not-a-token") == (200, b'{"status": "ok"}')
    assert h.reviews == []  # healthz asks for no review


@pytest.mark.parametrize("token, identity", [
    (None, None),
    ("good", {"username": INSTALLER, "audiences": ["approval-service"]}),
    ("good", {"username": "system:serviceaccount:dmf-approval:approval-service",
              "audiences": ["approval-service"]}),
    ("good", {"username": CONSOLE + "x", "audiences": ["approval-service"]}),
    ("good", {"username": CONSOLE[:-1], "audiences": ["approval-service"]}),
    ("good", {"username": "approval-console", "audiences": ["approval-service"]}),
    ("good", {"username": CONSOLE, "audiences": ["approval-audit-owner"]}),
    ("good", {"username": CONSOLE, "audiences": []}),
    ("good", {"username": CONSOLE, "audiences": "approval-service"}),
])
def test_another_identity_gets_401_before_the_body_is_parsed(h, token, identity):  # case 17
    h.identity = identity or h.identity
    answer = h.internal("POST", CREATE, raw=b"{not json at all", token=token)
    assert answer[0] == 401, answer  # a parse would have given 400
    assert h.internal("POST", CREATE, REQUEST, token=token)[0] == 401
    assert nothing_created(h)


def test_a_bad_scheme_and_an_unauthenticated_token_get_401(h):
    connection = h.internal
    assert connection("POST", CREATE, REQUEST, token=None)[0] == 401
    h.review = lambda token, audience: {"authenticated": False, "user": {"username": CONSOLE},
                                        "audiences": ["approval-service"]}
    h.service.internal.review = h.review
    assert connection("POST", CREATE, REQUEST)[0] == 401
    assert nothing_created(h)


def test_a_review_that_does_not_answer_is_503_and_nothing_is_created(h):  # case 17
    h.identity = None
    assert h.internal("POST", CREATE, REQUEST)[0] == 503
    assert nothing_created(h)


def test_the_review_gets_the_callers_token_and_the_service_audience_each_time(h):
    h.create()
    h.create()
    assert h.reviews == [("good", "approval-service")] * 2  # no cache


def test_a_denied_call_is_refused_before_any_body_is_read(h):
    # The headers promise 10 MB and send none. A server that read first would wait for the
    # body until the client timed out. A review-first server answers at once.
    import http.client

    connection = http.client.HTTPConnection("127.0.0.1", h.internal_port, timeout=5)
    connection.putrequest("POST", CREATE)
    connection.putheader("Content-Length", str(10_000_000))
    connection.endheaders()
    assert connection.getresponse().status == 401
    connection.close()


def test_the_console_gets_a_session_with_a_short_code(h):
    answer = h.create()
    assert re.fullmatch(r"[A-Z2-7]{3}-[A-Z2-7]{3}", answer["code"])
    assert len(answer["session"]) == 22 and answer["expires_at"] == 1789999600
    assert set(answer) == {"session", "code", "expires_at"}


def test_a_running_service_answers_409_on_every_operation_session(tmp_path):  # the switch
    harness = Harness(tmp_path, executor_for=None)
    try:
        for request in (REQUEST, {"entry": "ops-admin-password-rotation"}):
            status, body = harness.internal("POST", CREATE, request)
            assert (status, json.loads(body)) == (409, {"error": "executor_unavailable"})
        assert nothing_created(harness)
        assert harness.call("GET", "/index.html").endswith(b"not found\n")  # and nothing live
    finally:
        harness.close()


def test_an_approve_with_an_empty_recipient_gets_409(tmp_path):  # case 12
    harness = Harness(tmp_path, executor_for=lambda session: "")
    try:
        status, body = harness.internal("POST", CREATE, REQUEST)
        assert (status, json.loads(body)) == (409, {"error": "executor_unavailable"})
        assert nothing_created(harness)
    finally:
        harness.close()


@pytest.mark.parametrize("body", [
    {"entry": "ops-admin-password-rotation", "params": {"password_length": "32"}},  # text
    {"entry": "ops-admin-password-rotation", "params": {"password_length": 19}},
    {"entry": "ops-admin-password-rotation", "params": {"password_length": 65}},
    {"entry": "ops-admin-password-rotation", "params": {"password_length": 32.5}},
    {"entry": "ops-admin-password-rotation", "params": {"password_length": True}},
    {"entry": "ops-admin-password-rotation", "params": {"user": 1}},  # an unknown parameter
    {"entry": "ops-admin-password-rotation", "params": ["password_length"]},
    {"entry": "ops-admin-password-rotation", "actor": "root"},  # an unknown field
    {"entry": "ops-admin-password-rotation", "params": {}, "role": "operator"},
    {"entry": "an entry that is free text", "params": {}},
    {"entry": "not-in-the-catalogue"},
    {"entry": 7},
    {"params": {}},
    [],
    "text",
])
@pytest.mark.parametrize("running", [True, False])
def test_a_request_with_free_text_or_an_unknown_field_gets_400(tmp_path, body, running):  # 18
    harness = Harness(tmp_path, executor_for=executor if running else None)
    try:
        status, answer = harness.internal("POST", CREATE, body)
        assert (status, json.loads(answer)) == (400, {"error": "bad request"})
        assert nothing_created(harness)
    finally:
        harness.close()


def test_a_malformed_body_gets_400_and_an_oversize_one_is_refused_unread(h):  # case 19
    assert h.internal("POST", CREATE, raw=b"{not json")[0] == 400
    assert h.internal("POST", CREATE, raw=b"")[0] == 400
    assert h.internal("POST", CREATE, raw=b"[" * 100000)[0] == 413
    assert h.internal("POST", CREATE, raw=padded(REQUEST, MAX_BODY + 1))[0] == 413  # valid JSON
    assert nothing_created(h)
    assert h.internal("POST", CREATE, raw=padded(REQUEST, MAX_BODY))[0] == 200  # the limit


def test_every_other_route_and_method_is_404(h):
    for method, path in (("GET", CREATE), ("PUT", CREATE), ("DELETE", CREATE),
                         ("POST", "/healthz"), ("GET", "/"), ("POST", "/v1/enroll"),
                         ("POST", "/v1/approve/begin"), ("PATCH", "/v1/sessions/x")):
        assert h.internal(method, path, REQUEST)[0] == 404, (method, path)
    assert nothing_created(h)


def test_the_consoles_name_is_required_and_has_no_default():
    field = {f.name: f for f in dataclasses.fields(ServiceConfig)}["console_username"]
    assert field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING


def test_no_setting_turns_the_409_off():
    """No flag, environment variable or option of the service reaches the executor."""
    names = {f.name for f in dataclasses.fields(ServiceConfig)}
    assert not {n for n in names if "executor" in n or "operation" in n}
    for module in ("service", "internal_http", "public_http", "approve_flow"):
        text = (SOURCE / f"{module}.py").read_text()
        assert not re.search(r"os\.environ|getenv|argparse|sys\.argv", text), module


@pytest.mark.parametrize("length", ["5" * 5000, "100000"])
def test_a_very_long_content_length_gets_413_after_the_review(h, length, capfd, caplog):
    import http.client

    connection = http.client.HTTPConnection("127.0.0.1", h.internal_port, timeout=5)
    connection.putrequest("POST", CREATE)
    connection.putheader("Authorization", "Bearer good")
    connection.putheader("Content-Length", length)
    connection.endheaders()
    assert connection.getresponse().status == 413
    connection.close()
    assert h.reviews == [("good", "approval-service")]
    assert nothing_created(h)
    seen = capfd.readouterr()
    assert seen.out == seen.err == "" and caplog.text == ""


def test_a_withheld_body_gets_400_and_creates_nothing(h, monkeypatch):
    import socket

    from dmf_init.approval.internal_http import InternalHandler

    monkeypatch.setattr(InternalHandler, "timeout", 0.3)  # test code only
    head = f"POST {CREATE} HTTP/1.1\r\nAuthorization: Bearer good\r\nContent-Length: 40\r\n\r\n"
    with socket.create_connection(("127.0.0.1", h.internal_port), timeout=10) as client:
        client.sendall(head.encode() + b'{"entry"')
        reply = b""
        while chunk := client.recv(65536):
            reply += chunk
    assert reply.startswith(b"HTTP/1.0 400") or reply.startswith(b"HTTP/1.1 400")
    assert nothing_created(h)


def test_a_body_sent_one_byte_at_a_time_gets_400_at_the_deadline(h, monkeypatch):
    from dmf_init.approval.internal_http import InternalHandler

    monkeypatch.setattr(public_http, "BODY_DEADLINE", 1.0)  # test code only
    monkeypatch.setattr(InternalHandler, "timeout", 5)  # longer than the drip interval
    head = f"POST {CREATE} HTTP/1.1\r\nAuthorization: Bearer good\r\nContent-Length: 100\r\n\r\n"
    reply, delay = drip_then_read(h.internal_port, head.encode(), interval=0.4)
    assert reply.startswith(b"HTTP/1.0 400") or reply.startswith(b"HTTP/1.1 400")
    assert delay < 2.0  # the deadline of 1 s and a margin
    assert nothing_created(h)


def test_a_request_line_sent_one_byte_at_a_time_is_cut_off_at_the_connection_deadline(
    h, monkeypatch
):
    from dmf_init.approval.internal_http import InternalHandler

    monkeypatch.setattr(public_http, "CONNECTION_DEADLINE", 1.0)  # test code only
    monkeypatch.setattr(InternalHandler, "timeout", 5)  # longer than the drip interval
    reply, delay = drip_request_line(h.internal_port, interval=0.2)
    assert reply == b""  # the connection ended while the request was parsed: no answer
    assert delay < 2.0  # the deadline of 1 s and a margin
    assert nothing_created(h)


def test_headers_sent_one_byte_at_a_time_are_cut_off_at_the_connection_deadline(h, monkeypatch):
    from dmf_init.approval.internal_http import InternalHandler

    monkeypatch.setattr(public_http, "CONNECTION_DEADLINE", 1.0)  # test code only
    monkeypatch.setattr(InternalHandler, "timeout", 5)  # longer than the drip interval
    reply, delay = drip_headers(h.internal_port, interval=0.2)
    assert reply == b""  # the connection ended while the headers were parsed: no answer
    assert delay < 2.0  # the deadline of 1 s and a margin
    assert nothing_created(h)


def test_the_internal_handler_default_timeout_is_ten_seconds():
    from dmf_init.approval.internal_http import InternalHandler

    assert InternalHandler.timeout == 10  # a literal: no monkeypatch hides the default


def test_a_short_body_after_the_client_closes_gets_400_and_creates_nothing(h):
    import socket

    body = json.dumps(REQUEST).encode()  # a whole request, so a parse would create a session
    head = (f"POST {CREATE} HTTP/1.1\r\nAuthorization: Bearer good\r\n"
            f"Content-Length: {len(body) + 20}\r\n\r\n")
    with socket.create_connection(("127.0.0.1", h.internal_port), timeout=10) as client:
        client.sendall(head.encode() + body)
        client.shutdown(socket.SHUT_WR)
        reply = b""
        while chunk := client.recv(65536):
            reply += chunk
    assert reply.startswith(b"HTTP/1.0 400") or reply.startswith(b"HTTP/1.1 400")
    assert nothing_created(h)
