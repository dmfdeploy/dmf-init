"""The public listener: the page's static files and the session calls, behind one refusal.

The rules come from "Limits and the uniform refusal (G4)" and decision 101 in the build plan.
The listener sends three kinds of response and no others:

1. The uniform refusal: status `404`, the same headers and the same bytes (`REFUSAL`), whatever
   the path, the method or the reason. Nothing else leaves it: no `400`, `401`, `403`, `405`,
   `409`, `413`, `429` or `500`. The same holds in LAN mode and in public mode.
2. A static file of the page, with `200`, while a session is live.
3. A successful session call, with `200`.

The order of the checks is G4's. Nothing live gets the refusal without a read of the body
(step 1). A `GET` of a static file gets its file, and any other request outside the session
calls gets the refusal with no count (step 2). A session call that isn't a `POST`, or whose body
is over 16 KiB, is refused and counted if its source isn't paused (step 3). A call that names no
live session is the same (step 4). A call that names a live session runs its checks with no
limit, and a failure counts toward the counter for that session only (step 5).

The handler writes its own bytes, so the framework adds no `Date` or `Server` header, and it
logs nothing, so no log line holds a path, a session ID or a response.
"""

from __future__ import annotations

import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from .approve_flow import ApproveFlow, FlowRefused
from .limits import Limits
from .sessions import SessionTable

MAX_BODY = 16 * 1024
MAX_LENGTH_DIGITS = 5  # 16 KiB and one byte is 16385
CALLS = {"/v1/approve/begin": "begin", "/v1/approve/finish": "finish"}
REFUSAL = (
    b"HTTP/1.1 404 Not Found\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n"
    b"Content-Length: 10\r\n"
    b"Cache-Control: no-store\r\n"
    b"Connection: close\r\n"
    b"\r\n"
    b"not found\n"
)


def read_body(rfile, headers) -> bytes | None:
    """Return the body, or None if it is over 16 KiB or has no usable length.

    It reads at most 16 KiB and one more byte. A body that has the extra byte is oversize.
    A body with no `Content-Length`, such as a chunked one, isn't read at all. A read that fails
    or returns fewer bytes than the length counts as oversize too.
    """
    length = headers.get("Content-Length", "")
    if "Transfer-Encoding" in headers or not length.isascii() or not length.isdigit():
        return None
    if len(length) > MAX_LENGTH_DIGITS:  # over 99,999, so oversize; no `int()` on a long string
        return None
    try:
        data = rfile.read(min(int(length), MAX_BODY + 1))
    except OSError:  # a client that withholds the body until the socket times out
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
        if not self.server.table.anything_live():  # step 1
            return self._refuse()
        call = CALLS.get(path)
        if call is None:  # step 2
            return self._static(path) if self.command == "GET" else self._refuse()
        self._session_call(call)

    def _session_call(self, call: str) -> None:
        source = self.client_address[0]
        body = read_body(self.rfile, self.headers) if self.command == "POST" else None
        if body is None:  # step 3: a wrong method, an oversize body or no usable length
            kind = "method" if self.command != "POST" else "oversize"
            return self._unnamed(source, kind)
        request = _json(body)
        session_id = request.get("session") if request else None
        if not isinstance(session_id, str) or self.server.table.session(session_id) is None:
            return self._unnamed(source, "unknown-session")  # step 4
        try:  # step 5
            args = (session_id, request.get("response")) if call == "finish" else (session_id,)
            answer = getattr(self.server.flow, call)(*args)
        except FlowRefused as refused:
            self.server.limits.live_failure(source, refused.code)
            return self._refuse()
        except Exception:
            self.server.limits.live_failure(source, "error")
            return self._refuse()
        self._send(200, json.dumps(answer).encode(), "application/json")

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
            "X-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n"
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

    def __init__(
        self,
        address: tuple[str, int],
        flow: ApproveFlow,
        table: SessionTable,
        limits: Limits,
        static_dir: Path,
    ) -> None:
        super().__init__(address, PublicHandler)
        self.flow, self.table, self.limits = flow, table, limits
        self.static_dir = Path(static_dir).resolve()
