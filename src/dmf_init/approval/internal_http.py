"""The internal listener: the console's session requests, behind a token review.

The rules come from these sections of the build plan:
- "How an administrator approves an operation": only the console, over the cluster-internal
  address and with its service account token, asks for a session.
- "Service-to-owner channel (G5)": the token review. The call passes only for the exact full
  service account name, with the audience `approval-service`, and nothing is cached.
- "Case table", rows 12, 17 and 18, and the paragraph after the table: a running service
  answers `409 executor_unavailable` on every operation session.

The review runs before the body is read, so a call without the right identity gets `401` and
no parse. `/healthz` is a fixed `200` with no review. The console's name has no default.
The caller supplies no actor: the body holds `entry` and `params` and nothing else. The
limits of the public listener don't apply here.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..audit.owner_http import Review, denied_status
from .approve_flow import ApproveFlow, BadRequest, ExecutorUnavailable
from .public_http import read_exactly, start_deadline

AUDIENCE = "approval-service"
MAX_BODY = 16 * 1024
MAX_LENGTH_DIGITS = 5  # a longer length is oversize, and `int()` refuses 4,300 digits
FIELDS = {"entry", "params"}


class InternalHandler(BaseHTTPRequestHandler):
    server: InternalServer
    timeout = 10  # seconds a client may stall on a read

    def setup(self) -> None:
        super().setup()
        self._deadline = start_deadline(self.connection)

    def finish(self) -> None:
        self._deadline.cancel()
        super().finish()

    def __getattr__(self, name: str):
        if name.startswith("do_"):  # every other method: 404, and the body stays unread
            return lambda: self._reply(404, {"error": "not found"})
        raise AttributeError(name)

    def log_message(self, *args) -> None:
        """Log nothing: a request line can hold more than the service should write down."""

    def do_GET(self) -> None:
        if self.path == "/healthz":
            return self._reply(200, {"status": "ok"})
        self._reply(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path != "/v1/sessions":
            return self._reply(404, {"error": "not found"})
        server = self.server
        denied = denied_status(
            self.headers.get("Authorization", ""), server.review, server.username, AUDIENCE
        )
        if denied:  # before the body is read
            return self._reply(denied, {"error": "unauthorized" if denied == 401 else "no review"})
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdigit():
            return self._reply(400, {"error": "bad request"})
        if len(length) > MAX_LENGTH_DIGITS or int(length) > MAX_BODY:  # size alone, body unread
            return self._reply(413, {"error": "too large"})
        body = read_exactly(self.connection, self.rfile, int(length))
        if body is None:  # withheld, too slow, or the client closed early: never parsed
            return self._reply(400, {"error": "bad request"})
        self._create(body)

    def _create(self, body: bytes) -> None:
        try:
            request = json.loads(body)
            if not isinstance(request, dict) or not {"entry"} <= set(request) <= FIELDS:
                raise BadRequest("the body isn't an entry and its parameters")
            answer = self.server.flow.create(request["entry"], request.get("params", {}))
        except (ValueError, RecursionError, BadRequest):
            return self._reply(400, {"error": "bad request"})
        except ExecutorUnavailable:
            return self._reply(409, {"error": "executor_unavailable"})
        self._reply(200, answer)

    def _reply(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class InternalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self, address: tuple[str, int], flow: ApproveFlow, review: Review, username: str
    ) -> None:
        super().__init__(address, InternalHandler)
        self.flow, self.review, self.username = flow, review, username
