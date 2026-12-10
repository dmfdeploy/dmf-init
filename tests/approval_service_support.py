"""A running approval service for the D6 tests, and the test side of a finish call.

Public calls go through a socket pair into the real handler, so a test names the client
address (the limits are per source). A few tests use a real socket too. The test authenticator
and the fixture credential come from `webauthn_support` and are test code only.

Expected values come from outside the service: the plan's vectors, literals in the tests,
`hashlib` and `json` applied by hand to the message the page receives.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import socket
import threading
import time
from pathlib import Path

from approval_catalogue_support import build_mount
from approval_state_support import WHO, Clock, FakeOwner
from webauthn_support import (
    APPROVER_ID,
    ORIGIN,
    POINT,
    RP_ID,
    b64url,
    header,
    sign,
)

from dmf_init.approval.public_http import PublicHandler
from dmf_init.approval.service import ApprovalService, ServiceConfig

FIXTURES = Path(__file__).parent / "fixtures"
CATALOGUE = FIXTURES / "approval_catalogue"
PAGE = FIXTURES / "approval_page"
CONSOLE = "system:serviceaccount:dmf-approval:approval-console"
RECIPIENT = "ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8"  # the key digest of the plan's vector
NOW = 1789999000
ADMIN = "198.51.100.7"
REFUSAL = (b"HTTP/1.1 404 Not Found\r\nContent-Type: text/plain; charset=utf-8\r\n"
           b"Content-Length: 10\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n"
           b"not found\n")  # a literal from the plan's rule: one status, headers and body
BEGIN, FINISH = "/v1/approve/begin", "/v1/approve/finish"
REQUEST = {"entry": "ops-admin-password-rotation", "params": {"password_length": 32}}
CREDENTIAL = {"id": b64url(APPROVER_ID), "public_key": b64url(POINT), "counter": 0,
              "copy": "copy-of-the-approver"}


def executor(session_id: str) -> str:
    """Test code that turns the `409 executor_unavailable` switch off, in process."""
    return RECIPIENT


class Harness:
    config_extra: dict = {}  # more `ServiceConfig` fields, set by a subclass

    def __init__(self, tmp_path: Path, *, catalogue: Path | None = None, credential=CREDENTIAL,
                 executor_for=executor, state_dir: Path | None = None) -> None:
        self.closed = False
        tmp_path.mkdir(parents=True, exist_ok=True)
        (tmp_path / "state").mkdir(exist_ok=True)
        if catalogue is None:  # the real fixture, laid out as a ConfigMap mount
            (tmp_path / "catalogue").mkdir()
            catalogue = build_mount(
                tmp_path / "catalogue", (CATALOGUE / "catalogue.yml").read_text(),
                {"ops-admin-password-rotation.hcl":
                 (CATALOGUE / "ops-admin-password-rotation.hcl").read_bytes()})
        self.catalogue = catalogue
        self.clock = Clock(NOW)
        self.owner = self.make_owner()
        self.reviews: list[tuple[str, str]] = []
        self.identity = {"username": CONSOLE, "audiences": ["approval-service"]}
        config = ServiceConfig(
            state_dir or tmp_path / "state", tmp_path / "counter", catalogue, PAGE, RP_ID, ORIGIN,
            CONSOLE, ("127.0.0.1", 0), ("127.0.0.1", 0), **self.config_extra)
        self.service = ApprovalService(config, self.review, self.owner, clock=self.clock,
                                       executor=executor_for)
        if credential is not None:
            self.service.state.enroll(0, credential, WHO)
        self.service.serve()
        self.internal_port = self.service.internal.server_address[1]
        self.public_port = self.service.public.server_address[1]

    def make_owner(self) -> FakeOwner:
        return FakeOwner()

    def review(self, token: str, audience: str) -> dict:
        self.reviews.append((token, audience))
        if self.identity is None:
            raise ConnectionError("the API server gave no answer")
        return {"authenticated": True, "user": {"username": self.identity["username"]},
                "audiences": self.identity["audiences"]}

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.service.close()

    # ---- the console's side: the internal listener over a real socket ----

    def internal(self, method: str, path: str, body=None, token: str | None = "good", raw=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.internal_port, timeout=10)
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        data = raw if raw is not None else None if body is None else json.dumps(body)
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        answer = response.status, response.read()
        connection.close()
        return answer

    def create(self, request=REQUEST) -> dict:
        status, body = self.internal("POST", "/v1/sessions", request)
        assert status == 200, body
        return json.loads(body)

    # ---- the page's side: the public listener through a socket pair ----

    def public(self, raw: bytes, source: str = ADMIN, *, refused_early: bool = False) -> bytes:
        """Send raw request bytes to the real handler as `source`. Return the response bytes.

        Pass `refused_early=True` only when the handler refuses on the header and leaves the
        body unread. Linux then resets the connection, and the read ends on that reset. Without
        it, a reset propagates, so a handler that answers without reading the body fails.
        """
        client, server_end = socket.socketpair()
        client.settimeout(10)
        sender = threading.Thread(target=lambda: _send(client, raw))
        sender.start()
        PublicHandler(server_end, (source, 40000), self.service.public)
        server_end.close()
        sender.join()
        chunks = []
        try:
            while chunk := client.recv(65536):
                chunks.append(chunk)
        except ConnectionResetError:  # Linux resets a peer closed with unread data
            if not refused_early:
                raise
        finally:
            client.close()
        return b"".join(chunks)

    def call(self, method: str, path: str, body: bytes = b"", source: str = ADMIN,
             *, refused_early: bool = False, **headers: str) -> bytes:
        lines = [f"{method} {path} HTTP/1.1", "Host: approve.dmf.example.com"]
        lines += [f"{name.replace('_', '-')}: {value}" for name, value in headers.items()]
        if method == "POST" and "Content_Length" not in headers:
            lines.append(f"Content-Length: {len(body)}")
        return self.public(("\r\n".join(lines) + "\r\n\r\n").encode() + body, source,
                           refused_early=refused_early)

    def post(self, path: str, obj, source: str = ADMIN) -> bytes:
        return self.call("POST", path, json.dumps(obj).encode(), source)

    def begin(self, session: str, source: str = ADMIN) -> dict:
        return ok(self.post("/v1/approve/begin", {"session": session}, source))

    def finish(self, session: str, response: dict, source: str = ADMIN) -> bytes:
        return self.post("/v1/approve/finish", {"session": session, "response": response}, source)

    def started(self, request=REQUEST) -> tuple[str, dict]:
        """Create a session as the console and begin it as the page."""
        session = self.create(request)["session"]
        return session, self.begin(session)

    def counter(self):
        return self.service._counter

    def table(self):
        return self.service.public.table

    def flow_state(self, session: str) -> str:
        return self.service.public.flow._flows[session].state


def _send(client: socket.socket, raw: bytes) -> None:
    try:
        client.sendall(raw)
    except OSError:  # the handler refused and closed before it read everything
        pass


def ok(raw: bytes) -> dict:
    head, _, body = raw.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200 OK"), raw[:200]
    return json.loads(body)


def status_of(raw: bytes) -> int:
    return int(raw.split(b" ", 2)[1])


def independent_challenge(message: dict) -> bytes:
    """The challenge of D1: SHA-256 over the sorted, compact JSON. Not the service's encoder."""
    return hashlib.sha256(json.dumps(message, sort_keys=True, separators=(",", ":")).encode()
                          ).digest()


def finish_response(begun: dict, flags: int = 0x05, counter: int = 1) -> dict:
    """The page's answer to `begin`: the test key's assertion of the challenge it was given."""
    data = header(flags, counter)
    client_json = json.dumps({"type": "webauthn.get", "challenge": begun["challenge"],
                              "origin": ORIGIN, "crossOrigin": False}).encode()
    return {"raw_id": b64url(APPROVER_ID), "client_data_json": b64url(client_json),
            "authenticator_data": b64url(data), "signature": b64url(sign(data, client_json))}


def drip_request_line(port: int, interval: float, give_up: float = 10) -> tuple[bytes, float]:
    """Send a request line one byte at a time, never ending it, and return what came back.

    Returns the bytes read and the time until the server closed the connection. A reset counts
    as a close. A server with no deadline for the connection keeps the thread, so nothing closes
    before `give_up` and the socket's own timeout raises.
    """
    done = threading.Event()
    with socket.create_connection(("127.0.0.1", port), timeout=give_up) as client:
        def drip() -> None:
            try:
                for byte in b"GET /" + b"a" * 1000:
                    if done.wait(interval):
                        return
                    client.sendall(bytes([byte]))
            except OSError:
                pass

        sender = threading.Thread(target=drip, daemon=True)
        started = time.monotonic()
        sender.start()
        reply = b""
        try:
            while chunk := client.recv(65536):
                reply += chunk
        except ConnectionResetError:
            pass
        finally:
            done.set()
        return reply, time.monotonic() - started


def drip_headers(port: int, interval: float, give_up: float = 10) -> tuple[bytes, float]:
    """Send a complete request line, then header bytes one at a time, never ending the headers.

    Returns the bytes read and the time until the server closed the connection. A server with
    no deadline for the headers keeps the thread, so nothing closes before `give_up`.
    """
    done = threading.Event()
    with socket.create_connection(("127.0.0.1", port), timeout=give_up) as client:
        client.sendall(b"GET / HTTP/1.1\r\n")

        def drip() -> None:
            try:
                for byte in b"X-Slow: " + b"a" * 1000:
                    if done.wait(interval):
                        return
                    client.sendall(bytes([byte]))
            except OSError:
                pass

        sender = threading.Thread(target=drip, daemon=True)
        started = time.monotonic()
        sender.start()
        reply = b""
        try:
            while chunk := client.recv(65536):
                reply += chunk
        except ConnectionResetError:
            pass
        finally:
            done.set()
        return reply, time.monotonic() - started


def drip_then_read(
    port: int, head: bytes, interval: float, give_up: float = 10
) -> tuple[bytes, float]:
    """Send `head`, then one byte every `interval` seconds, and return the reply and its delay.

    A server that has no total limit on the body read keeps waiting, so the reply doesn't come
    before `give_up` and the socket's own timeout raises.
    """
    done = threading.Event()
    with socket.create_connection(("127.0.0.1", port), timeout=give_up) as client:
        def drip() -> None:
            try:
                client.sendall(head)
                while not done.wait(interval):
                    client.sendall(b" ")
            except OSError:
                pass

        sender = threading.Thread(target=drip, daemon=True)
        started = time.monotonic()
        sender.start()
        reply = b""
        try:
            while chunk := client.recv(65536):
                reply += chunk
        finally:
            done.set()
            sender.join()
    return reply, time.monotonic() - started
