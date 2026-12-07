"""The public listener: the page's static files and the session calls, behind one refusal.

The rules come from "Limits and the uniform refusal (G4)" and decision 101 in the build plan.
The listener sends three kinds of response and no others:

1. The uniform refusal: status `404`, the same headers and the same bytes (`REFUSAL`), whatever
   the path, the method or the reason. Nothing else leaves it: no `400`, `401`, `403`, `405`,
   `409`, `413`, `429` or `500`. The same holds in LAN mode and in public mode.
2. A static file of the page, with `200`, while a session is live or retained.
3. A successful session call, with `200`. The result call (decision 124) that passes its checks
   on a session retained after a completed enrollment is one too.

The order of the checks is G4's. Nothing live and nothing retained gets the refusal without a
read of the body (step 1). A `GET` of a static file gets its file, and any other request
outside the session calls gets the refusal with no count (step 2). A session call that isn't a
`POST`, or whose body is over 16 KiB, is refused and counted if its source isn't paused
(step 3). A call that names no live session is the same (step 4), unless it is the result call
on a retained session. A call that names a live session, or is the result call on a retained
session, runs its checks with no limit, and a failure counts toward the counter for that
session only (step 5).

The enrollment calls (`/v1/enroll/begin`, `finish`, `credential` and `result`) are session
calls like the approve calls, and they name a bootstrap record by its session ID too. A wrong
code is a step 5 failure, so it never changes a pause.

The handler writes its own bytes, so the framework adds no `Date` or `Server` header, and it
logs nothing, so no log line holds a path, a session ID or a response.
"""

from __future__ import annotations

import json
import mimetypes
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from .approve_flow import ApproveFlow, FlowRefused
from .enroll_flow import EnrollFlow
from .limits import Limits
from .sessions import SessionTable

MAX_BODY = 16 * 1024
MAX_LENGTH_DIGITS = 5  # 16 KiB and one byte is 16385
BODY_DEADLINE = 10  # seconds from the start of a body read to its end, however the bytes arrive
CONNECTION_DEADLINE = 20  # seconds from accept to the end of the connection, on both listeners
# Each session call: the flow that serves it and the method it runs.
CALLS = {
    "/v1/approve/begin": ("flow", "begin"), "/v1/approve/finish": ("flow", "finish"),
    "/v1/enroll/begin": ("enrollment", "begin"), "/v1/enroll/finish": ("enrollment", "finish"),
    "/v1/enroll/credential": ("enrollment", "credential"),
    "/v1/enroll/result": ("enrollment", "result"),
}
RESULT_CALL = CALLS["/v1/enroll/result"]
# Every `200` the listener sends carries these. The page loads nothing from another origin, runs no
# inline script or style, can't be framed and sends no referrer.
PAGE_HEADERS = (
    "Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'\r\n"
    "Referrer-Policy: no-referrer\r\n"
)
PAGE_DIR = Path(__file__).parent / "page"  # the page's files, outside the launcher's `static/app`
REFUSAL = (
    b"HTTP/1.1 404 Not Found\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n"
    b"Content-Length: 10\r\n"
    b"Cache-Control: no-store\r\n"
    b"Connection: close\r\n"
    b"\r\n"
    b"not found\n"
)


def _no_password(*_args) -> str:
    raise OSError("the key needs a password")  # OpenSSL would otherwise ask on the terminal


def page_context(cert_file, key_file) -> ssl.SSLContext:
    """Return the page listener's TLS context: TLS 1.3 and up, no client certificate.

    Raise an `OSError` if a file is missing, unreadable or invalid, if the pair doesn't match, or
    if the key is encrypted. The service reads the files once, so a restart picks up renewed ones.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(cert_file, key_file, password=_no_password)
    return context


def start_deadline(connection) -> threading.Timer:
    """Shut the connection down `CONNECTION_DEADLINE` seconds from now, and return the timer.

    Both handlers call this from `setup()` and cancel the timer in `finish()`. The deadline is
    absolute for the connection, so a client that sends the request line or the headers one byte
    at a time, each byte inside the per-read timeout, can't hold a thread past it. A connection
    shut down while the standard library parses the request ends with no answer, which is what
    the library does for any dropped connection. The timer is a daemon, so it never keeps the
    process alive.

    The number of simultaneous connections isn't bounded here. That is a question for the
    deployment step (D10).
    """

    def expire() -> None:
        try:  # the base method leaves a TLS socket's state to the worker, which closes it last
            socket.socket.shutdown(connection, socket.SHUT_RDWR)
        except OSError:  # the connection has already closed
            pass

    timer = threading.Timer(CONNECTION_DEADLINE, expire)
    timer.daemon = True
    timer.start()
    return timer


def read_exactly(connection, rfile, count: int) -> bytes | None:
    """Return exactly `count` bytes of the body, or None if they don't all arrive in time.

    Both listeners read their body here. The deadline is `BODY_DEADLINE` seconds from the start
    of this read, and it covers the body read only. Before each `read1` the socket's timeout is
    set to the time left, or to the handler's own per-read timeout if that is shorter, so a
    client that sends one byte at a time can't hold the thread past the deadline. A passed
    deadline, an `OSError` and an early end of the stream all give None.

    The request line and the headers are read by the standard library before the handler runs,
    and this deadline doesn't cover them. The connection deadline does: see `start_deadline`.
    `http.server` reads the request line with `readline(65537)` and `http.client.parse_headers`
    reads at most 100 header lines of 64 KiB each, so those limits bound their size, and the
    connection deadline bounds their sending time. The body deadline is shorter than the
    connection deadline, so a slow body ends here first, with the handler's own answer.
    """
    deadline = time.monotonic() + BODY_DEADLINE
    per_read = connection.gettimeout()
    parts: list[bytes] = []
    missing = count
    try:
        while missing > 0:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            connection.settimeout(left if per_read is None else min(left, per_read))
            chunk = rfile.read1(missing)
            if not chunk:  # the client closed before the whole body arrived
                return None
            parts.append(chunk)
            missing -= len(chunk)
    except OSError:  # the socket timed out, or the client reset the connection
        return None
    if time.monotonic() > deadline:  # the last chunk came in after the deadline
        return None
    return b"".join(parts)


def read_body(connection, rfile, headers) -> bytes | None:
    """Return the body, or None if it is over 16 KiB or has no usable length.

    It reads at most 16 KiB and one more byte. A body that has the extra byte is oversize.
    A body with no `Content-Length`, such as a chunked one, isn't read at all. A read that
    fails, passes the deadline or returns fewer bytes than the length counts as oversize too.
    """
    length = headers.get("Content-Length", "")
    if "Transfer-Encoding" in headers or not length.isascii() or not length.isdigit():
        return None
    if len(length) > MAX_LENGTH_DIGITS:  # over 99,999, so oversize; no `int()` on a long string
        return None
    data = read_exactly(connection, rfile, min(int(length), MAX_BODY + 1))
    if data is None:
        return None
    return data if len(data) <= MAX_BODY and len(data) == int(length) else None


def _json(body: bytes) -> dict | None:
    try:
        parsed = json.loads(body)
    except (ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


class PublicHandler(BaseHTTPRequestHandler):
    server: PublicServer
    timeout = 10  # seconds a client may stall on a read

    def setup(self) -> None:
        super().setup()
        self._deadline = start_deadline(self.connection)

    def finish(self) -> None:
        self._deadline.cancel()
        super().finish()

    def handle(self) -> None:
        """Run the TLS handshake here, in the connection's own thread, then serve HTTP.

        The socket timeout bounds the whole handshake from its start. The connection deadline runs
        from `setup()`. If either ends the handshake first, the call raises an `OSError`, and the
        connection ends with no answer.
        """
        if isinstance(self.connection, ssl.SSLSocket):
            try:
                self.connection.do_handshake()
            except OSError:
                return
        super().handle()

    def __getattr__(self, name: str):
        if name.startswith("do_"):  # every method goes through one path
            return self._handle
        raise AttributeError(name)

    def log_message(self, *args) -> None:
        """Log nothing: a request line can hold a path and the framework adds the client."""

    def send_error(self, code, message=None, explain=None) -> None:
        """A request the framework can't parse gets the uniform refusal too."""
        self._refuse()

    def _handle(self) -> None:
        path = self.path.split("?", 1)[0]
        table = self.server.table
        if not (table.anything_live() or table.anything_retained()):  # step 1
            return self._refuse()
        call = CALLS.get(path)
        if call is None:  # step 2
            return self._static(path) if self.command == "GET" else self._refuse()
        self._session_call(call)

    def _session_call(self, call: tuple[str, str]) -> None:
        source = self.client_address[0]
        post = self.command == "POST"
        body = read_body(self.connection, self.rfile, self.headers) if post else None
        if body is None:  # step 3: a wrong method, an oversize body or no usable length
            kind = "method" if self.command != "POST" else "oversize"
            return self._unnamed(source, kind)
        request = _json(body)
        session_id = request.get("session") if request else None
        if not isinstance(session_id, str) or not self._names(call, session_id):
            return self._unnamed(source, "unknown-session")  # step 4
        try:  # step 5
            answer = self._run(call, session_id, request)
        except FlowRefused as refused:
            self.server.limits.live_failure(source, refused.code)
            return self._refuse()
        except Exception:
            self.server.limits.live_failure(source, "error")
            return self._refuse()
        self._send(200, json.dumps(answer).encode(), "application/json")

    def _names(self, call: tuple[str, str], session_id: str) -> bool:
        """A live session, or a retained one when the call is the result call (decision 135)."""
        table = self.server.table
        if table.named(session_id) is not None:
            return True
        return call == RESULT_CALL and table.retained(session_id) is not None

    def _run(self, call: tuple[str, str], session_id: str, request: dict) -> dict:
        """Run a call on the flow that serves it. The approve flow takes a response, not a body."""
        flow, method = call
        if flow == "enrollment":
            return getattr(self.server.enrollment, method)(session_id, request)
        if method == "finish":
            return self.server.flow.finish(session_id, request.get("response"))
        return self.server.flow.begin(session_id)

    def _unnamed(self, source: str, kind: str) -> None:
        self.server.limits.unnamed_failure(source, kind)  # counted only if no pause applies
        self._refuse()

    def _static(self, path: str) -> None:
        root = self.server.static_dir
        try:
            target = (root / (unquote(path).lstrip("/") or "index.html")).resolve()
            data = target.read_bytes() if root in target.parents and target.is_file() else None
        except (OSError, ValueError):
            data = None
        if data is None:
            return self._refuse()
        kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._send(200, data, kind)

    def _send(self, status: int, data: bytes, content_type: str) -> None:
        head = (
            f"HTTP/1.1 {status} OK\r\nContent-Type: {content_type}\r\n"
            f"Content-Length: {len(data)}\r\nCache-Control: no-store\r\n"
            f"X-Content-Type-Options: nosniff\r\n{PAGE_HEADERS}Connection: close\r\n\r\n"
        )
        self.close_connection = True
        self.wfile.write(head.encode("ascii") + data)

    def _refuse(self) -> None:
        self.close_connection = True  # an unread body would otherwise be read as a request
        try:
            self.wfile.write(REFUSAL)
        except OSError:  # the client has gone, and there is nobody to answer
            pass


class PublicServer(ThreadingHTTPServer):
    daemon_threads = True
    page_tls: ssl.SSLContext | None = None  # set before serving; None keeps the listener plain

    def __init__(
        self,
        address: tuple[str, int],
        flows: tuple[ApproveFlow, EnrollFlow],
        table: SessionTable,
        limits: Limits,
        static_dir: Path,
    ) -> None:
        super().__init__(address, PublicHandler)
        self.flow, self.enrollment = flows
        self.table, self.limits = table, limits
        self.static_dir = Path(static_dir).resolve()

    def get_request(self):
        """Accept a connection and, with a TLS context, wrap it without a handshake.

        The handshake waits on the client, so it runs in the worker thread and never here. If the
        wrap fails before the socket moves to the wrapper, nothing else closes it, so close it. The
        standard library's loop catches only `OSError`, so any other failure becomes one.
        """
        request, address = super().get_request()
        if self.page_tls is None:
            return request, address
        try:
            return self.page_tls.wrap_socket(
                request, server_side=True, do_handshake_on_connect=False), address
        except OSError:
            request.close()
            raise
        except Exception:
            request.close()
            raise OSError("the connection couldn't be wrapped") from None

    def handle_error(self, request, client_address) -> None:
        """Write nothing: the default prints the client's address and a traceback."""
