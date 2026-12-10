"""Connection and body deadlines of the listeners that serve a client; standard library only."""

from __future__ import annotations

import socket
import threading
import time

BODY_DEADLINE = 10  # seconds from the start of a body read to its end, however the bytes arrive
CONNECTION_DEADLINE = 20  # seconds from accept to the end of the connection, on both listeners


def start_deadline(connection) -> threading.Timer:
    """Shut the connection down `CONNECTION_DEADLINE` seconds from now, and return the timer.

    Both handlers call this from `setup()` and cancel the timer in `finish()`. The deadline is
    absolute for the connection, so a client that sends the request line or the headers one byte
    at a time, each byte inside the per-read timeout, can't hold a thread past it. A connection
    shut down while the standard library parses the request ends with no answer, which is what
    the library does for any dropped connection. The timer is a daemon, so it never keeps the
    process alive.

    The number of simultaneous connections isn't bounded here. That is a question for the
    deployment step.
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
