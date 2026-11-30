"""D6 on the public listener: the uniform refusal, the limits it keeps and the approve flow.

Rows of the case table that name D6 are 1 to 3, 5 to 7, 13 to 16 and 19 here. The refusal
bytes are a literal in this file, never read from the service.
"""

import io
import json
import socket

import pytest
from approval_service_support import (
    BEGIN,
    CREDENTIAL,
    FINISH,
    REFUSAL,
    REQUEST,
    Harness,
    drip_headers,
    drip_request_line,
    drip_then_read,
    finish_response,
    ok,
    status_of,
)

from dmf_init.approval import public_http
from dmf_init.approval.public_http import MAX_BODY, PublicHandler, read_body

FORBIDDEN = {400, 401, 403, 405, 409, 413, 429, 500}
METHODS = ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS")
PATHS = ("/", "/index.html", "/healthz", "/v1/sessions", BEGIN, FINISH, "/v1/approve/submit",
         "/../x", "/%2e%2e/x", "/v1/enroll", "/nope")
INDEX = b"<!doctype html><title>approval page fixture</title>\n"


@pytest.fixture
def h(tmp_path):
    harness = Harness(tmp_path)
    yield harness
    harness.close()


def padded(obj: dict, size: int) -> bytes:
    body = json.dumps(obj).encode()
    return body + b" " * (size - len(body))


# ---- the uniform refusal (cases 3, 15, 16, 19) ----

def test_nothing_live_every_path_and_method_gets_the_literal_refusal(h):  # case 15
    for method in METHODS:
        for path in PATHS:
            assert h.call(method, path) == REFUSAL, (method, path)
    assert h.counter().total == 0  # step 1 counts nothing


def test_the_public_listener_has_no_create_route(h):  # case 16
    session = h.create()["session"]
    assert h.post("/v1/sessions", REQUEST) == REFUSAL
    assert h.post("/v1/sessions", {"session": session}) == REFUSAL
    assert list(h.table()._sessions) == [session]


def test_a_request_the_framework_cannot_parse_gets_the_refusal_too(h):
    h.create()
    assert h.public(b"NOT A REQUEST\r\n\r\n") == REFUSAL
    assert h.public(b"GET / HTTP/9.9\r\n\r\n") == REFUSAL
    assert h.public(b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\n\r\n") == REFUSAL


def test_every_refusal_reason_gets_the_same_bytes_with_a_session_live(h):  # case 3 and G4
    session, begun = h.started()
    answers = {
        "unknown": h.post(BEGIN, {"session": "A" * 22}),
        "not json": h.call("POST", BEGIN, b"not json"),
        "no session": h.post(BEGIN, {}),
        "wrong method": h.call("GET", BEGIN),
        "put": h.call("PUT", FINISH, b"{}"),
        "failed assertion": h.finish(session, finish_response(begun, flags=0x01)),
        "empty assertion": h.finish(session, {}),
        "no assertion": h.post(FINISH, {"session": session}),
        "begin twice": h.post(BEGIN, {"session": session}),
        "oversize": h.call("POST", BEGIN, b" " * (MAX_BODY + 1)),
        "static, not a file": h.call("GET", "/missing.html"),
        "static, wrong method": h.call("POST", "/index.html", b"{}"),
        "outside the page": h.call("GET", "/../approval_page_secret.txt"),
        "encoded outside": h.call("GET", "/%2e%2e/approval_page_secret.txt"),
        "unrouted": h.call("GET", "/v1/approve/submit"),
    }
    for reason, answer in answers.items():
        assert answer == REFUSAL, reason


def test_expired_used_and_earlier_start_sessions_get_the_same_bytes(h, tmp_path):  # case 3
    used, begun = h.started()
    assert ok(h.finish(used, finish_response(begun))) == {"copy": CREDENTIAL["copy"]}
    assert h.finish(used, finish_response(begun)) == REFUSAL
    assert h.post(BEGIN, {"session": used}) == REFUSAL
    expiring, late = h.started()
    earlier = h.create()["session"]
    h.clock.now += 600
    h.create()  # keeps the listener from answering at step 1
    assert h.post(BEGIN, {"session": expiring}) == REFUSAL
    assert h.finish(expiring, finish_response(late)) == REFUSAL
    h.close()
    restarted = Harness(tmp_path / "again", credential=None, catalogue=h.catalogue,
                        state_dir=tmp_path / "state")  # same state volume, a new table and epoch
    try:
        restarted.create()
        assert restarted.post(BEGIN, {"session": earlier}) == REFUSAL
    finally:
        restarted.close()


def test_a_session_is_live_599_seconds_after_its_creation_and_unknown_at_600(h):
    live = h.create()["session"]
    gone = h.create()["session"]
    h.clock.now += 599
    begun = h.begin(live)
    assert ok(h.finish(live, finish_response(begun)))["copy"]
    h.clock.now += 1
    h.create()
    assert h.post(BEGIN, {"session": gone}) == REFUSAL


# ---- the size rule (case 19) ----

def test_a_body_of_exactly_16_kib_reaches_the_checks(h):
    session = h.create()["session"]
    answer = h.call("POST", BEGIN, padded({"session": session}, MAX_BODY))
    assert ok(answer)["code"]


def test_a_body_of_16_kib_and_a_byte_is_refused_before_any_parse(h):
    session = h.create()["session"]  # the body is valid JSON that names this live session
    assert h.call("POST", BEGIN, padded({"session": session}, MAX_BODY + 1)) == REFUSAL
    assert h.flow_state(session) == "new"  # so the body was never read as a call
    assert ok(h.post(BEGIN, {"session": session}))["code"]


def test_a_chunked_body_is_refused_and_leaves_the_session_alone(h):
    session = h.create()["session"]
    body = json.dumps({"session": session}).encode()
    chunked = b"%x\r\n%s\r\n0\r\n\r\n" % (len(body), body)
    assert h.call("POST", BEGIN, chunked, Transfer_Encoding="chunked") == REFUSAL
    assert h.call("POST", BEGIN, body, Transfer_Encoding="chunked") == REFUSAL  # and a length
    assert h.call("POST", BEGIN, body, Content_Length="abc") == REFUSAL
    assert h.flow_state(session) == "new"


@pytest.mark.parametrize("length", ["5" * 5000, "100000"])
def test_a_very_long_content_length_is_an_oversize_body(h, length, capfd, caplog):
    session = h.create()["session"]
    before = h.counter().total
    assert h.call("POST", BEGIN, b"{}", Content_Length=length) == REFUSAL
    assert h.counter().total == before + 1
    assert h.counter().recent()[-1]["reason"] == "oversize"
    assert h.flow_state(session) == "new"
    assert ok(h.post(BEGIN, {"session": session}))["code"]
    seen = capfd.readouterr()
    assert seen.out == seen.err == "" and caplog.text == ""  # no traceback, no log line


def over_a_socket(h, request: bytes) -> bytes:
    """Send `request` to the listening socket, then wait for the answer. The body never comes."""
    with socket.create_connection(("127.0.0.1", h.public_port), timeout=10) as client:
        client.sendall(request)
        chunks = []
        while chunk := client.recv(65536):
            chunks.append(chunk)
    return b"".join(chunks)


@pytest.mark.parametrize("length, sent", [("1", b""), ("5000", b"{" * 100), ("16384", b"")])
def test_a_withheld_or_partial_body_gets_the_refusal_and_is_counted(h, monkeypatch, length, sent):
    monkeypatch.setattr(PublicHandler, "timeout", 0.3)  # test code only
    session = h.create()["session"]
    before = h.counter().total
    head = (f"POST {BEGIN} HTTP/1.1\r\nHost: x\r\nContent-Length: {length}\r\n\r\n").encode()
    assert over_a_socket(h, head + sent) == REFUSAL
    assert h.counter().total == before + 1
    assert h.counter().recent()[-1]["reason"] == "oversize"
    assert h.flow_state(session) == "new"


def test_a_body_sent_one_byte_at_a_time_is_cut_off_at_the_deadline(h, monkeypatch):
    monkeypatch.setattr(public_http, "BODY_DEADLINE", 1.0)  # test code only
    monkeypatch.setattr(PublicHandler, "timeout", 5)  # longer than the drip interval
    session = h.create()["session"]
    before = h.counter().total
    head = f"POST {BEGIN} HTTP/1.1\r\nHost: x\r\nContent-Length: 100\r\n\r\n".encode()
    reply, delay = drip_then_read(h.public_port, head, interval=0.4)
    assert reply == REFUSAL
    assert delay < 2.0  # the deadline of 1 s and a margin
    assert h.counter().total == before + 1
    assert h.counter().recent()[-1]["reason"] == "oversize"
    assert h.flow_state(session) == "new"


def test_a_request_line_sent_one_byte_at_a_time_is_cut_off_at_the_connection_deadline(
    h, monkeypatch
):
    monkeypatch.setattr(public_http, "CONNECTION_DEADLINE", 1.0)  # test code only
    monkeypatch.setattr(PublicHandler, "timeout", 5)  # longer than the drip interval
    assert not h.table().anything_live()  # no session: the refusal path is the one under test
    reply, delay = drip_request_line(h.public_port, interval=0.2)
    assert reply == b""  # the connection ended while the request was parsed: no answer
    assert delay < 2.0  # the deadline of 1 s and a margin


def test_headers_sent_one_byte_at_a_time_are_cut_off_at_the_connection_deadline(h, monkeypatch):
    monkeypatch.setattr(public_http, "CONNECTION_DEADLINE", 1.0)  # test code only
    monkeypatch.setattr(PublicHandler, "timeout", 5)  # longer than the drip interval
    h.create()  # a live session, so the handler reaches its header parse
    reply, delay = drip_headers(h.public_port, interval=0.2)
    assert reply == b""  # the connection ended while the headers were parsed: no answer
    assert delay < 2.0  # the deadline of 1 s and a margin


class Wire:
    """The socket's two timeout methods, for a stream that has no socket."""

    def gettimeout(self):
        return None

    def settimeout(self, value) -> None:
        pass


class Counting(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.taken = 0

    def read1(self, size=-1):
        data = super().read1(size)
        self.taken += len(data)
        return data


def test_the_service_reads_at_most_one_byte_past_16_kib():
    stream = Counting(b"x" * 20000)
    assert read_body(Wire(), stream, {"Content-Length": "20000"}) is None
    assert stream.taken == MAX_BODY + 1
    stream = Counting(b"x" * 100000)  # six digits: oversize without a read
    assert read_body(Wire(), stream, {"Content-Length": "100000"}) is None
    assert stream.taken == 0
    stream = Counting(b"y" * MAX_BODY)
    assert read_body(Wire(), stream, {"Content-Length": str(MAX_BODY)}) == b"y" * MAX_BODY


# ---- the three kinds of answer, and the static files ----

def test_static_files_answer_only_while_a_session_is_live(h):
    assert h.call("GET", "/index.html") == REFUSAL
    session = h.create()["session"]
    page = h.call("GET", "/index.html")
    assert page.startswith(b"HTTP/1.1 200 OK\r\nContent-Type: text/html")
    assert page.endswith(b"\r\n\r\n" + INDEX)
    assert h.call("GET", "/") == page
    assert h.call("GET", f"/?session={session}") == page  # the link alone shows the page
    assert b"javascript" in h.call("GET", "/app.js?v=2").split(b"\r\n\r\n")[0]
    h.clock.now += 600
    assert h.call("GET", "/index.html") == REFUSAL


def test_only_a_refusal_a_static_file_or_a_successful_call_leaves_the_listener(h):
    session = h.create()["session"]
    seen = []
    for method in METHODS:
        for path in PATHS:
            seen.append((method, path, h.call(method, path)))
    begun = h.begin(session)
    seen.append(("POST", FINISH, h.finish(session, {})))
    seen.append(("POST", FINISH, h.finish(session, finish_response(begun))))  # the success
    seen.append(("POST", FINISH, h.finish(session, finish_response(begun))))  # a replay
    seen.append(("POST", BEGIN, h.post(BEGIN, {"session": session})))
    for method, path, answer in seen:
        assert status_of(answer) not in FORBIDDEN, (method, path)
        assert kind(method, path, answer) in ("refusal", "static", "success"), (method, path)


def kind(method: str, path: str, answer: bytes) -> str:
    if answer == REFUSAL:
        return "refusal"
    head, _, body = answer.partition(b"\r\n\r\n")
    if status_of(answer) == 200 and method == "GET" and path in ("/", "/index.html"):
        return "static" if body == INDEX else "other"
    if status_of(answer) == 200 and b"application/json" in head and json.loads(body):
        return "success"
    return "other"
