"""The audit owner's channel (G5): token review, routes, the client, rotation and one writer."""

import json
import re
import socket
import subprocess
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from approval_service_support import drip_headers, drip_then_read
from approval_state_support import WHO, A
from audit_owner_support import (
    ENROLL,
    REMOVE,
    body,
    expected_record,
    make_owner,
    restated_hash,
    stored,
)

from dmf_init import deadline
from dmf_init.approval.owner_client import AuditClient
from dmf_init.approval.state import ApprovalState
from dmf_init.audit.owner import OwnerInUse
from dmf_init.audit.owner_http import AUDIENCE, USERNAME, OwnerConfig, make_server
from dmf_init.audit.segment import segments

SERVICE = "system:serviceaccount:dmf-approval:approval-service"
LITERAL_AUDIENCE = "approval-audit-owner"


def status(username=SERVICE, audiences=(LITERAL_AUDIENCE,), authenticated=True) -> dict:
    return {
        "authenticated": authenticated,
        "audiences": list(audiences),
        "user": {"username": username},
    }


class StandIn:
    """A token review: the token decides the answer. A token of `boom` gets no answer."""

    def __init__(self, **by_token) -> None:
        self.by_token = {"good": status(), **by_token}
        self.calls: list[tuple[str, str]] = []
        self.delay = 0.0

    def __call__(self, token: str, audience: str) -> dict:
        self.calls.append((token, audience))
        time.sleep(self.delay)
        if token == "boom":
            raise ConnectionError("the API server doesn't answer")
        return self.by_token.get(token, status(authenticated=False))


@pytest.fixture
def owner_url(tmp_path):
    """Start the owner on a free port. Returns a function that starts one on a directory."""
    servers = []

    def start(directory: Path, review: StandIn) -> str:
        server = make_server(OwnerConfig(directory, "127.0.0.1", 0), review, make_owner(directory))
        servers.append(server)
        threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()
        server.owner.close()


def call(url: str, path: str, data=None, token: str | None = "good", method="POST"):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    request = urllib.request.Request(url + path, data=raw, method=method)
    if token is not None:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_defaults_are_g5s_literals():
    assert (USERNAME, AUDIENCE) == (SERVICE, LITERAL_AUDIENCE)


def test_authorized_call_appends_an_enroll_entry_for_the_approval_service(tmp_path, owner_url):
    review = StandIn()
    url = owner_url(tmp_path, review)
    expected = expected_record(body(0, claimed={"k": "v"}))
    code, answer = call(url, ENROLL, body(0, claimed={"k": "v"}))
    assert (code, answer) == (200, {"result": "written", "seq": 2, "hash": expected[1]["hash"]})
    assert stored(tmp_path) == expected
    assert "role" not in stored(tmp_path)[1]
    assert review.calls == [("good", LITERAL_AUDIENCE)]


def test_remove_route_writes_a_remove_entry(tmp_path, owner_url):
    url = owner_url(tmp_path, StandIn())
    call(url, ENROLL, body(0))
    expected = expected_record(body(0), body(1), events=("enroll", "remove"))
    assert call(url, REMOVE, body(1))[1]["hash"] == expected[2]["hash"]
    assert stored(tmp_path) == expected


@pytest.mark.parametrize(
    ("token", "review", "code"),
    [
        (None, {}, 401),
        ("revoked", {"revoked": status(authenticated=False)}, 401),
        ("other-audience", {"other-audience": status(audiences=["approval-service"])}, 401),
        ("no-audience", {"no-audience": status(audiences=[])}, 401),
        ("default", {"default": status("system:serviceaccount:dmf-approval:default")}, 401),
        (
            "installer",
            {"installer": status("system:serviceaccount:dmf-approval:approval-installer")},
            401,
        ),
        (
            "owner-own",
            {"owner-own": status("system:serviceaccount:openbao:approval-audit-owner")},
            401,
        ),
        ("boom", {}, 503),
    ],
)
def test_unauthorized_calls_leave_the_record_untouched(tmp_path, owner_url, token, review, code):
    url = owner_url(tmp_path, StandIn(**review))
    assert call(url, ENROLL, body(0), token=token)[0] == code
    assert segments(tmp_path) == []


@pytest.mark.parametrize(
    ("path", "method"),
    [
        ("/v1/enroll", "GET"),
        ("/v1/enroll", "PUT"),
        ("/v1/remove", "DELETE"),
        ("/v1/enroll/", "POST"),
        ("/v1/enroll?x=1", "POST"),
        ("/v1/read", "POST"),
        ("/", "GET"),
    ],
)
def test_every_other_path_and_method_is_404_without_a_review(tmp_path, owner_url, path, method):
    review = StandIn()
    url = owner_url(tmp_path, review)
    assert call(url, path, body(0), method=method)[0] == 404
    assert review.calls == [] and segments(tmp_path) == []


def raw_post(url: str, head: bytes, tail: bytes = b"") -> bytes:
    """Send a request by hand and return the whole reply. HTTP/1.0 closes after the reply."""
    host, port = url.removeprefix("http://").split(":")
    reply = b""
    with socket.create_connection((host, int(port))) as sock:
        sock.settimeout(3)  # a server that waited for a body that never comes would time out
        sock.sendall(head + b"\r\n\r\n" + tail)
        try:
            while chunk := sock.recv(4096):
                reply += chunk
        except ConnectionResetError:
            pass
    return reply


def test_a_404_does_not_read_the_body(tmp_path, owner_url):
    url = owner_url(tmp_path, StandIn())
    reply = raw_post(url, b"POST /elsewhere HTTP/1.0\r\nContent-Length: 10000000")
    assert reply.startswith(b"HTTP/1.0 404")


def port_of(url: str) -> int:
    return int(url.rsplit(":", 1)[1])


def test_a_half_request_is_cut_off_at_the_connection_deadline(tmp_path, owner_url, monkeypatch):
    monkeypatch.setattr(deadline, "CONNECTION_DEADLINE", 1.0)  # test code only
    url = owner_url(tmp_path, StandIn())
    with socket.create_connection(("127.0.0.1", port_of(url)), timeout=5) as client:
        client.sendall(b"POST /v1/enroll HTTP/1.0\r\nAuthorization: Bearer good\r\n")
        started = time.monotonic()
        assert client.recv(4096) == b""  # the owner closed the connection with no answer
    assert time.monotonic() - started < 2.0
    assert segments(tmp_path) == []


def test_headers_sent_one_byte_at_a_time_are_cut_off_at_the_connection_deadline(
    tmp_path, owner_url, monkeypatch
):
    monkeypatch.setattr(deadline, "CONNECTION_DEADLINE", 1.0)  # test code only
    url = owner_url(tmp_path, StandIn())
    reply, delay = drip_headers(port_of(url), interval=0.2)
    assert reply == b"" and delay < 2.0
    assert segments(tmp_path) == []


def test_a_body_sent_one_byte_at_a_time_is_cut_off_at_the_body_deadline(
    tmp_path, owner_url, monkeypatch
):
    monkeypatch.setattr(deadline, "BODY_DEADLINE", 1.0)  # test code only
    url = owner_url(tmp_path, StandIn())
    head = b"POST /v1/enroll HTTP/1.0\r\nAuthorization: Bearer good\r\nContent-Length: 100\r\n\r\n"
    reply, delay = drip_then_read(port_of(url), head, interval=0.4)
    assert b'{"result": "refused"}' in reply and delay < 2.0
    assert segments(tmp_path) == []


def test_a_body_over_16_kib_is_refused_without_reading_it(tmp_path, owner_url):
    url = owner_url(tmp_path, StandIn())
    head = b"POST /v1/enroll HTTP/1.0\r\nAuthorization: Bearer good\r\nContent-Length: 16385"
    assert b'{"result": "refused"}' in raw_post(url, head, b"{}")
    assert segments(tmp_path) == []


@pytest.mark.parametrize(
    "data",
    [
        {**body(0), "event": "remove"},
        {**body(0), "actor": "someone"},
        {**body(0), "role": "operator"},
        {**body(0), "extra": 1},
        {"request_id": body(0)["request_id"], "credential_id": "c"},  # no reason
        b"not json",
        b'["a list"]',
    ],
)
def test_a_body_that_breaks_the_schema_is_refused(tmp_path, owner_url, data):
    url = owner_url(tmp_path, StandIn())
    assert call(url, ENROLL, data) == (200, {"result": "refused"})
    assert segments(tmp_path) == []


def test_claimed_on_remove_is_refused(tmp_path, owner_url):
    url = owner_url(tmp_path, StandIn())
    assert call(url, REMOVE, body(0, claimed={"k": "v"})) == (200, {"result": "refused"})
    assert segments(tmp_path) == []


def test_a_broken_record_answers_500_never_refused(tmp_path, owner_url):
    url = owner_url(tmp_path, StandIn())
    call(url, ENROLL, body(0))
    ((_, path),) = segments(tmp_path)
    path.write_bytes(path.read_bytes().replace(b"cred-0", b"cred-9"))
    assert call(url, ENROLL, body(1)) == (500, {"result": "unknown"})


def test_the_client_meets_the_state_modules_owner_type(tmp_path, owner_url):
    url = owner_url(tmp_path / "record", StandIn())
    token_file = tmp_path / "token"
    token_file.write_text("good\n")
    (tmp_path / "state").mkdir()
    state = ApprovalState(tmp_path / "state", AuditClient(url, token_file))
    answer = state.enroll(0, A, WHO)  # WHO carries `actor` and `role`, which the client drops
    entries = stored(tmp_path / "record")
    request_id = entries[1]["request_id"]  # the state module draws it at random
    assert re.fullmatch(r"v0-[0-9a-f]{32}", request_id)
    expected = expected_record(
        {"request_id": request_id, "credential_id": "cred-a", "reason": "test"}
    )
    assert entries == expected  # no `role`, and `actor` is the service's
    assert (answer["seq"], answer["hash"]) == (2, expected[1]["hash"])
    state.close()


def test_the_client_reads_the_token_file_on_every_call(tmp_path, owner_url):
    review = StandIn(second=status())
    url = owner_url(tmp_path / "record", review)
    token_file = tmp_path / "token"
    client = AuditClient(url, token_file)
    entry = {"event": "enroll", "reason": "t", "credential_id": "c"}
    token_file.write_text("good")
    client({**entry, "request_id": body(0)["request_id"]})
    token_file.write_text("second\n")  # the kubelet rotated it
    client({**entry, "request_id": body(1)["request_id"]})
    assert [token for token, _ in review.calls] == ["good", "second"]


@pytest.mark.parametrize(("token", "error"), [("revoked", 401), ("boom", 503)])
def test_the_client_raises_for_401_and_503(tmp_path, owner_url, token, error):
    url = owner_url(tmp_path / "record", StandIn())
    token_file = tmp_path / "token"
    token_file.write_text(token)
    entry = {"event": "enroll", "request_id": body(0)["request_id"], "credential_id": "c"}
    with pytest.raises(urllib.error.HTTPError) as caught:
        AuditClient(url, token_file)({**entry, "reason": "t"})
    assert caught.value.code == error


def test_the_client_times_out_and_raises_for_other_answers(tmp_path, owner_url, monkeypatch):
    review = StandIn()
    url = owner_url(tmp_path / "record", review)
    token_file = tmp_path / "token"
    token_file.write_text("good")
    entry = {"event": "enroll", "request_id": body(0)["request_id"], "credential_id": "c"}
    monkeypatch.setattr("dmf_init.approval.owner_client.TIMEOUT_SECONDS", 0.2)
    review.delay = 1.0
    with pytest.raises((TimeoutError, urllib.error.URLError)):
        AuditClient(url, token_file)({**entry, "reason": "t"})
    review.delay = 0.0
    with pytest.raises(urllib.error.HTTPError):  # a 404 for an event with no route here
        AuditClient(url + "/wrong", token_file)({**entry, "reason": "t"})
    with pytest.raises(KeyError):
        AuditClient(url, token_file)({**entry, "event": "checkin"})


def test_a_second_owner_on_the_directory_refuses_to_start(tmp_path, owner_url):
    owner_url(tmp_path, StandIn())
    with pytest.raises(OwnerInUse):
        make_owner(tmp_path)
    with pytest.raises(OwnerInUse):
        make_server(OwnerConfig(tmp_path, "127.0.0.1", 0), StandIn())


def test_two_calls_at_once_with_the_same_bytes_leave_one_entry(tmp_path, owner_url):
    url = owner_url(tmp_path, StandIn())
    answers = []
    gate = threading.Barrier(2)

    def send():
        gate.wait()
        answers.append(call(url, ENROLL, body(0)))

    threads = [threading.Thread(target=send) for _ in range(2)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    expected = expected_record(body(0))
    assert answers == [(200, {"result": "written", "seq": 2, "hash": expected[1]["hash"]})] * 2
    assert stored(tmp_path) == expected


class FakeApiServer(BaseHTTPRequestHandler):
    """The API server's token review, for the entry point's own review function."""

    seen: list[dict] = []

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append({"path": self.path, "auth": self.headers["Authorization"], **request})
        reply = json.dumps({"status": status()}).encode()
        self.send_response(201)
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    def log_message(self, *args):
        pass


def start_entry_point(args: list[str]) -> subprocess.Popen:
    code = "from dmf_init.audit.owner_http import main; main()"
    return subprocess.Popen(
        [sys.executable, "-c", code, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_the_console_script_is_declared():
    scripts = tomllib.loads(Path("pyproject.toml").read_text())["project"]["scripts"]
    assert scripts["dmf-audit-owner"] == "dmf_init.audit.owner_http:main"


def test_entry_point_starts_with_its_configuration_and_appends_once(tmp_path):
    api = HTTPServer(("127.0.0.1", 0), FakeApiServer)
    FakeApiServer.seen = []
    threading.Thread(target=api.serve_forever, daemon=True).start()
    own_token = tmp_path / "own-token"
    own_token.write_text("owner-token\n")
    args = [
        "--directory", str(tmp_path / "record"), "--host", "127.0.0.1", "--port", "0",
        "--api-url", f"http://127.0.0.1:{api.server_address[1]}", "--token-file", str(own_token),
    ]  # fmt: skip
    expected = expected_record(body(0))
    process = start_entry_point(args)
    try:
        port = int(process.stdout.readline().strip().rsplit(":", 1)[1])
        url = f"http://127.0.0.1:{port}"
        assert call(url, ENROLL, body(0), token="caller-token")[0] == 200
        own_token.write_text("rotated\n")  # read again on the next review
        assert call(url, ENROLL, body(0), token="caller-token")[0] == 200
        second = start_entry_point(args)  # the same directory: refuses to start
        assert second.wait(timeout=10) != 0
        assert "refusing to start" in second.stderr.read()
    finally:
        process.terminate()
        process.wait(timeout=10)
        api.shutdown()
    review = {"apiVersion": "authentication.k8s.io/v1", "kind": "TokenReview"}
    spec = {"token": "caller-token", "audiences": [LITERAL_AUDIENCE]}
    path = "/apis/authentication.k8s.io/v1/tokenreviews"
    assert FakeApiServer.seen == [
        {"path": path, "auth": "Bearer owner-token", **review, "spec": spec},
        {"path": path, "auth": "Bearer rotated", **review, "spec": spec},
    ]
    genesis, entry = stored(tmp_path / "record")  # exactly two lines: the retry added none
    assert (genesis["hash"], entry["prev"]) == (restated_hash(genesis),) * 2
    assert entry["hash"] == restated_hash(entry)
    skip = ("time", "prev", "hash")
    assert {k: v for k, v in entry.items() if k not in skip} == {
        k: v for k, v in expected[1].items() if k not in skip
    }


def test_owner_imports_only_the_standard_library():
    code = (
        "import sys; import dmf_init.audit.owner_http, dmf_init.approval.owner_client;"
        "print([m for m in sys.modules if m.split('.')[0] not in sys.stdlib_module_names"
        " and m.split('.')[0] not in ('dmf_init', '__main__', 'sitecustomize')])"
    )
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert result.stdout.strip() == "[]", result.stderr
