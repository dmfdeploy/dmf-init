"""The internal listener: the console's session requests, behind a token review.

The rules come from these sections of the build plan:
- "How an administrator approves an operation": only the console, over the cluster-internal
  address and with its service account token, asks for a session.
- "Service-to-owner channel (G5)": the token review. The call passes only for the exact full
  service account name, with the audience `approval-service`, and nothing is cached.
- "Case table", rows 12, 17 and 18, and the paragraph after the table: a running service
  answers `409 executor_unavailable` on every operation session.

- "First enrollment (decision 98)", "Bootstrap confidentiality (G9)" and "Service-to-owner
  channel (G5)": the installer's three routes start a first enrollment, read the pending
  credential and confirm it. They take the identity `approval-installer`, and the console's
  token is refused there as the installer's is refused on `/v1/sessions`. The body of
  `/v1/sessions` may also name `enroll` or `remove`, which start a later enrollment or a
  removal. Their answers hold the service's fixed words: `404` for an unknown session, `409` for
  a refusal and `202` while the audit owner hasn't answered.

"Pull requests", rows D7e and D7g, and decision 152: `POST /v1/capabilities` takes an empty
object and answers the service's version, its capability list and `first_passkey` (`none`,
`pending` or `enrolled`). A pending audit entry is sent once before the field is read. It takes
the installer's identity, and only that identity gets the report.

"Pull requests", row D7f, and decision 154: `POST /v1/bootstrap/result` takes the session and
nothing else, for the installer's identity only. It answers `done` or `pending` for a first
enrollment, and `404` for an ended or unknown session.

The review runs before the body is read, so a call without the right identity gets `401` and
no parse. `/healthz` is a fixed `200` with no review. The console's name has no default.
The caller supplies no actor: the body holds `entry` and `params` and nothing else. The
limits of the public listener don't apply here.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version

from ..audit.owner_http import Review, denied_status
from .approve_flow import ApproveFlow, BadRequest, ExecutorUnavailable, FlowRefused
from .enroll_flow import EnrollFlow
from .public_http import read_exactly, start_deadline

AUDIENCE = "approval-service"
MAX_BODY = 16 * 1024
MAX_LENGTH_DIGITS = 5  # a longer length is oversize, and `int()` refuses 4,300 digits
FIELDS = {"entry", "params"}
FIRST_ENROLLMENT = "first-enrollment"  # the capability name in the report
# Each POST route: the method that serves it. Only `/v1/sessions` takes the console's identity.
ROUTES = {"/v1/sessions": "_create", "/v1/bootstrap": "_bootstrap",
          "/v1/bootstrap/credential": "_credential", "/v1/bootstrap/confirm": "_confirm",
          "/v1/capabilities": "_capabilities", "/v1/bootstrap/result": "_result"}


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
        route = ROUTES.get(self.path)
        if route is None:
            return self._reply(404, {"error": "not found"})
        server = self.server
        who = server.username if route == "_create" else server.installer
        denied = denied_status(self.headers.get("Authorization", ""), server.review, who, AUDIENCE)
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
        try:
            request = json.loads(body)
            if not isinstance(request, dict):
                raise BadRequest("the body isn't an object")
            answer = getattr(self, route)(request)
        except (ValueError, RecursionError, BadRequest):
            return self._reply(400, {"error": "bad request"})
        except ExecutorUnavailable:
            return self._reply(409, {"error": "executor_unavailable"})
        except FlowRefused as refused:  # an unknown session reads as unknown, never as refused
            status = 404 if refused.code == "unknown" else 409
            return self._reply(status, {"error": "not found" if status == 404 else "refused"})
        self._reply(202 if answer.get("result") == "unknown" else 200, answer)

    def _create(self, request: dict) -> dict:
        """The console starts an approval, a later enrollment or a removal."""
        if not {"entry"} <= set(request) <= FIELDS:
            raise BadRequest("the body isn't an entry and its parameters")
        if request["entry"] in ("enroll", "remove"):
            if set(request) != {"entry"}:
                raise BadRequest("an enrollment or a removal takes no parameters")
            return self.server.enrollment.create(request["entry"])
        return self.server.flow.create(request["entry"], request.get("params", {}))

    def _bootstrap(self, request: dict) -> dict:
        """The installer starts a first enrollment. The code leaves only in this answer."""
        if request:
            raise BadRequest("a bootstrap record takes no parameters")
        return self.server.enrollment.create_bootstrap()

    def _credential(self, request: dict) -> dict:
        """The installer reads the pending credential's values to make the first copy."""
        if set(request) != {"session"} or not isinstance(request["session"], str):
            raise BadRequest("the body names a session and nothing else")
        return self.server.enrollment.evidence(request["session"])

    def _result(self, request: dict) -> dict:
        """The installer asks whether its first enrollment has finished (decision 154)."""
        if set(request) != {"session"} or not isinstance(request["session"], str):
            raise BadRequest("the body names a session and nothing else")
        return self.server.enrollment.bootstrap_result(request["session"])

    def _confirm(self, request: dict) -> dict:
        """The installer confirms the fingerprint and posts the first copy in one call."""
        session = request.get("session")
        if not isinstance(session, str):
            raise BadRequest("the body names a session")
        try:
            return self.server.enrollment.confirm(session, request)
        except FlowRefused as refused:
            if refused.code == "request":
                raise BadRequest("the body has other fields") from None
            raise

    def _capabilities(self, request: dict) -> dict:
        """The installer reads the service's version and what it can do."""
        if request:
            raise BadRequest("a capability report takes no parameters")
        return {"version": version("dmf-init"), "capabilities": [FIRST_ENROLLMENT],
                "first_passkey": self.server.enrollment.first_passkey()}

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
        self,
        address: tuple[str, int],
        flows: tuple[ApproveFlow, EnrollFlow],
        review: Review,
        usernames: tuple[str, str],
    ) -> None:
        super().__init__(address, InternalHandler)
        self.flow, self.enrollment = flows
        self.review = review
        self.username, self.installer = usernames
