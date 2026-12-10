"""D6b: the page listener ends TLS itself (the two options, the context and the handshake).

The numbers in the comments are the rows of the table of connections for this piece. A row marked
pin passes on the code before this change too. Each test binds to 127.0.0.1 on a free port.
"""

import datetime
import hashlib
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from approval_state_support import FakeOwner
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from test_approval_serve import call, flags, review_as

from dmf_init import deadline as deadlines
from dmf_init.approval import serve
from dmf_init.approval.public_http import PublicHandler, PublicServer, page_context
from dmf_init.approval.service import INSTALLER

NAME = "approval.test"
REFUSAL_BODY = b"not found\n"
needs_user = pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores file permissions, so nothing is unreadable")


def make_pair(folder: Path, label: str, *, expired: bool = False, password: bytes | None = None):
    """Write a self-signed EC certificate for NAME and its key, and return both paths."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, NAME)])
    now = datetime.datetime.now(datetime.UTC)
    start, end = (now - datetime.timedelta(days=30), now - datetime.timedelta(days=1)) if expired \
        else (now - datetime.timedelta(days=1), now + datetime.timedelta(days=30))
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(start).not_valid_after(end)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(NAME)]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_file, key_file = folder / f"{label}.crt", folder / f"{label}.key"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    protection = (serialization.BestAvailableEncryption(password) if password
                  else serialization.NoEncryption())
    key_file.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, protection))
    return cert_file, key_file


def trusting(*cert_files: Path) -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    for cert_file in cert_files:
        context.load_verify_locations(str(cert_file))
    return context


def open_tls(port: int, context: ssl.SSLContext, name: str = NAME) -> ssl.SSLSocket:
    raw = socket.create_connection(("127.0.0.1", port), timeout=10)
    try:
        return context.wrap_socket(raw, server_hostname=name)
    except BaseException:
        raw.close()
        raise


def read_all(connection) -> bytes:
    data = b""
    while chunk := connection.recv(4096):
        data += chunk
    return data


def tls_get(port: int, context: ssl.SSLContext, path: str = "/x"):
    """Return the negotiated version and the whole answer of a verified request."""
    with open_tls(port, context) as connection:
        connection.sendall(f"GET {path} HTTP/1.1\r\nHost: {NAME}\r\n\r\n".encode())
        return connection.version(), read_all(connection)


def until(condition, limit: float = 15.0) -> bool:
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


def ends_without_http(connection) -> bool:
    """True if the peer ends the stream, or resets it, and sends no HTTP."""
    try:
        data = read_all(connection)
    except OSError:
        return True
    return not data.startswith(b"HTTP/")


class Probe:
    """What the workers did: when each ran its handler, how it ended, and the error hook calls."""

    def __init__(self) -> None:
        self.entered: list[int] = []
        self.done: list[int] = []
        self.raised: list[BaseException] = []
        self.hook: list[type] = []
        self.handshake: list[BaseException | None] = []
        self.started = time.monotonic()


@pytest.fixture
def probe(monkeypatch):
    seen = Probe()
    handle = PublicHandler.handle
    error = PublicServer.handle_error
    handshake = ssl.SSLSocket.do_handshake

    def watched(self):
        seen.entered.append(1)
        try:
            handle(self)
        except BaseException as caught:
            seen.raised.append(caught)
            raise
        finally:
            seen.done.append(1)

    def hooked(self, request, client_address):
        seen.hook.append(sys.exc_info()[0])
        error(self, request, client_address)

    def shaken(self, *args):
        if not self.server_side:  # the test clients are SSL sockets too
            return handshake(self, *args)
        try:
            handshake(self, *args)
        except BaseException as caught:
            seen.handshake.append(caught)
            raise
        seen.handshake.append(None)

    monkeypatch.setattr(PublicHandler, "handle", watched)
    monkeypatch.setattr(PublicServer, "handle_error", hooked)
    monkeypatch.setattr(ssl.SSLSocket, "do_handshake", shaken)
    return seen


@pytest.fixture
def pair(tmp_path):
    return make_pair(tmp_path, "page")


@pytest.fixture
def started(tmp_path):
    services = []

    def start(*extra, state="state", counter="counter"):
        argv = flags(tmp_path, *extra, state=state, counter=counter)
        service = serve.build(argv, review_as(INSTALLER), FakeOwner())
        services.append(service)
        return service

    yield start
    for service in services:
        service.close()


@pytest.fixture
def tls(started, pair):
    """A service whose page listener ends TLS, and a client context that trusts its certificate."""
    service = started("--page-cert-file", str(pair[0]), "--page-key-file", str(pair[1]))
    return service, service.public.server_address[1], trusting(pair[0])


def quiet(capfd) -> bool:
    return capfd.readouterr() == ("", "")


# ---- the options and the files at start (rows 12, 13, 14, 15, 16, 20) ----

@pytest.fixture
def construction(monkeypatch):
    built = []

    def never(*args, **kwargs):
        built.append(1)
        raise AssertionError("a service was constructed")

    monkeypatch.setattr(serve, "ApprovalService", never)
    return built


@pytest.mark.parametrize("given", ["--page-cert-file", "--page-key-file"])
def test_one_of_the_two_options_alone_exits_with_status_2_and_the_pair_sentence(  # row 13
        tmp_path, capsys, construction, given):
    argv = flags(tmp_path, given, str(tmp_path / "secret-name.pem"))
    with pytest.raises(SystemExit) as stopped:
        serve.build(argv, review_as(INSTALLER), FakeOwner())
    err = capsys.readouterr().err
    assert stopped.value.code == 2
    assert "--page-cert-file and --page-key-file go together" in err
    assert "secret-name" not in err
    assert construction == []


@pytest.fixture
def files(tmp_path):
    good = make_pair(tmp_path, "good")
    other = make_pair(tmp_path, "other")
    junk = tmp_path / "junk.pem"
    junk.write_text("not a pem file")
    return {"good": good, "other": other, "junk": junk, "missing": tmp_path / "gone.pem",
            "folder": tmp_path}


@pytest.mark.parametrize("case", ["missing cert", "missing key", "junk cert", "junk key",
                                  "mismatched key", "folder as cert", "unreadable key"])
def test_an_unusable_certificate_or_key_exits_with_the_fixed_text_and_builds_nothing(  # row 12
        files, tmp_path, capfd, construction, case):
    if case == "unreadable key" and os.geteuid() == 0:
        pytest.skip("root reads every file")
    cert, key = files["good"]
    cert, key = {
        "missing cert": (files["missing"], key), "missing key": (cert, files["missing"]),
        "junk cert": (files["junk"], key), "junk key": (cert, files["junk"]),
        "mismatched key": (cert, files["other"][1]), "folder as cert": (files["folder"], key),
        "unreadable key": (cert, key),
    }[case]
    if case == "unreadable key":
        key.chmod(0)
        try:
            open(key).close()
            pytest.skip("this user reads a file with mode 0")
        except PermissionError:
            pass
    try:
        with pytest.raises(SystemExit) as stopped:
            serve.build(flags(tmp_path, "--page-cert-file", str(cert), "--page-key-file", str(key)),
                        review_as(INSTALLER), FakeOwner())
    finally:
        if case == "unreadable key":
            key.chmod(0o600)
    assert str(stopped.value) == serve.PAGE_TLS_REFUSAL
    assert stopped.value.__cause__ is None and stopped.value.__suppress_context__
    assert str(tmp_path) not in str(stopped.value)
    assert quiet(capfd)
    assert construction == []


def test_an_encrypted_key_exits_with_the_fixed_text_and_does_not_prompt(tmp_path):  # row 16
    cert, key = make_pair(tmp_path, "locked", password=b"secret")
    argv = flags(tmp_path, "--page-cert-file", str(cert), "--page-key-file", str(key))
    code = ("import sys; from dmf_init.approval import serve; serve.build(sys.argv[1:])")
    env = {**os.environ, "PYTHONPATH": str(Path(serve.__file__).parents[2])}
    done = subprocess.run(
        [sys.executable, "-c", code, *argv], stdin=subprocess.DEVNULL, capture_output=True,
        text=True, timeout=60, start_new_session=True, env=env)
    assert done.returncode == 1
    assert done.stderr.strip() == serve.PAGE_TLS_REFUSAL
    assert done.stdout == ""


def test_the_context_floor_is_tls_1_3_and_it_asks_for_no_client_certificate(pair):
    context = page_context(*pair)
    assert context.minimum_version == ssl.TLSVersion.TLSv1_3
    assert context.verify_mode == ssl.CERT_NONE


def test_the_internal_listener_answers_in_plain_text_beside_the_tls_page(tls):  # row 15
    service, port, client = tls
    assert tls_get(port, client)[0] == "TLSv1.3"
    assert call(service, "GET", "/healthz")[0] == 200
    assert service.internal.socket.__class__ is socket.socket


def test_a_public_address_in_use_with_valid_tls_files_raises_an_oserror(tmp_path, pair):  # row 20
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        argv = flags(tmp_path, "--page-cert-file", str(pair[0]), "--page-key-file", str(pair[1]),
                     "--public-port", str(taken.getsockname()[1]))
        with pytest.raises(OSError) as raised:
            serve.build(argv, review_as(INSTALLER), FakeOwner())
    assert not isinstance(raised.value, SystemExit)


def test_without_the_options_the_page_listener_is_plain_and_answers_http(started):  # row 14, pin
    service = started()
    with socket.create_connection(("127.0.0.1", service.public.server_address[1]), 10) as plain:
        plain.sendall(b"GET /x HTTP/1.1\r\n\r\n")
        assert read_all(plain).endswith(REFUSAL_BODY)


# ---- who gets an answer (rows 1, 2, 6, 7, 18) ----

def test_a_trusted_client_negotiates_tls_1_3_and_gets_the_refusal(tls, capfd, probe):  # row 1
    _, port, client = tls
    version, answer = tls_get(port, client)
    assert version == "TLSv1.3"
    assert answer.startswith(b"HTTP/1.1 404 Not Found\r\n") and answer.endswith(REFUSAL_BODY)
    assert until(lambda: len(probe.done) == 1) and quiet(capfd)


def test_a_plain_request_to_the_tls_page_gets_no_http_answer(tls, capfd, probe):  # row 2
    _, port, client = tls
    assert tls_get(port, client)[1].endswith(REFUSAL_BODY)  # the control, same endpoint
    with socket.create_connection(("127.0.0.1", port), timeout=10) as plain:
        plain.sendall(b"GET /x HTTP/1.1\r\nHost: approval.test\r\n\r\n")
        assert ends_without_http(plain)
    assert until(lambda: len(probe.done) == 2) and quiet(capfd)
    assert probe.hook == []


def test_a_client_limited_to_tls_1_2_is_refused_and_a_tls_1_3_client_is_answered(  # row 6
        tls, capfd, probe):
    _, port, client = tls
    assert tls_get(port, client)[0] == "TLSv1.3"  # the control, same endpoint
    old = ssl.create_default_context()
    old.minimum_version = ssl.TLSVersion.TLSv1_2
    old.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(
        client.get_ca_certs(binary_form=True)[0]))
    old.maximum_version = ssl.TLSVersion.TLSv1_2
    with pytest.raises(ssl.SSLError):
        open_tls(port, old)
    assert until(lambda: len(probe.done) == 2) and quiet(capfd)


def test_a_valid_http_garbage_line_over_tls_gets_the_refusal(tls, capfd, probe):  # row 7
    _, port, client = tls
    with open_tls(port, client) as connection:
        connection.sendall(b"NOT A REQUEST\r\n\r\n")
        assert read_all(connection).endswith(REFUSAL_BODY)
    assert until(lambda: len(probe.done) == 1) and quiet(capfd)
    assert probe.hook == []


@pytest.mark.parametrize("failure", [ssl.SSLError("injected"), ConnectionResetError()],
                         ids=["tls read failure", "reset"])
def test_a_read_failure_in_a_tls_worker_reaches_the_error_hook_and_prints_nothing(  # rows 7, 8
        tls, capfd, probe, monkeypatch, failure):
    _, port, client = tls
    armed = [failure]

    def fail(self, *args):
        if armed:
            raise armed.pop()
        return ssl.SSLSocket.read(self, *args)

    monkeypatch.setattr(ssl.SSLSocket, "recv_into", fail)
    with open_tls(port, client) as connection:
        connection.sendall(b"GET /x HTTP/1.1\r\n\r\n")
        assert ends_without_http(connection)
    assert until(lambda: len(probe.done) == 1)
    assert probe.hook == [type(failure)] and armed == []
    assert quiet(capfd)


def test_a_read_reset_in_a_plain_worker_reaches_the_error_hook_and_prints_nothing(  # row 8
        started, capfd, probe, monkeypatch):
    service = started()
    armed = [ConnectionResetError()]
    original = socket.socket.recv_into

    def fail(self, *args):
        if armed:
            raise armed.pop()
        return original(self, *args)

    monkeypatch.setattr(socket.socket, "recv_into", fail)
    with socket.create_connection(("127.0.0.1", service.public.server_address[1]), 10) as plain:
        plain.sendall(b"GET /x HTTP/1.1\r\n\r\n")
        assert ends_without_http(plain)
    assert until(lambda: len(probe.done) == 1)
    assert probe.hook == [ConnectionResetError] and quiet(capfd)


def test_a_client_that_resets_after_the_handshake_ends_its_worker_quietly(tls, capfd, probe):
    _, port, client = tls  # row 8, TLS side: the reset may or may not reach the hook
    connection = open_tls(port, client)
    connection.sendall(b"GET /x HT")
    connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
    connection.close()
    assert until(lambda: len(probe.done) == 1) and quiet(capfd)


def test_a_client_that_closes_without_close_notify_ends_its_worker_quietly(  # row 9
        tls, capfd, probe):
    _, port, client = tls
    connection = open_tls(port, client)
    os.close(connection.detach())  # the TCP close, with no TLS close_notify
    assert until(lambda: len(probe.done) == 1) and quiet(capfd)


def test_an_untrusted_or_mismatched_certificate_is_refused_by_the_client(  # row 18
        tls, tmp_path, capfd, probe):
    _, port, client = tls
    assert tls_get(port, client)[1].endswith(REFUSAL_BODY)  # the control, same endpoint
    stranger = trusting(make_pair(tmp_path, "stranger")[0])
    with pytest.raises(ssl.SSLCertVerificationError):
        open_tls(port, stranger)
    with pytest.raises(ssl.SSLCertVerificationError):
        open_tls(port, client, name="other.test")
    assert until(lambda: len(probe.done) == 3) and quiet(capfd)


def test_an_expired_certificate_starts_and_the_client_refuses_it(
        started, tmp_path, capfd, probe):  # row 18
    cert, key = make_pair(tmp_path, "old", expired=True)
    service = started("--page-cert-file", str(cert), "--page-key-file", str(key))
    with pytest.raises(ssl.SSLCertVerificationError, match="expired"):
        open_tls(service.public.server_address[1], trusting(cert))
    assert until(lambda: len(probe.done) == 1) and quiet(capfd)


# ---- where the handshake runs and how long it may take (rows 3, 4, 5, 10, 21) ----

@pytest.fixture
def short(monkeypatch):
    """Set the per-read timeout and the connection deadline of the page listener."""

    def set_to(read: float, deadline: float) -> None:
        monkeypatch.setattr(PublicHandler, "timeout", read)
        monkeypatch.setattr(deadlines, "CONNECTION_DEADLINE", deadline)

    return set_to


HELLO_START = b"\x16\x03\x01\x02\x00\x01\x00\x01"  # a handshake record header and no more


@pytest.mark.parametrize("sent", [b"", HELLO_START], ids=["nothing sent", "start of a hello"])
def test_a_peer_stalled_in_the_handshake_holds_only_its_own_worker(  # rows 3, 4
        tls, capfd, probe, short, sent):
    _, port, client = tls
    short(2, 60)
    stalled = socket.create_connection(("127.0.0.1", port), timeout=10)
    try:
        if sent:
            stalled.sendall(sent)
        assert until(lambda: len(probe.entered) == 1)
        assert tls_get(port, client)[1].endswith(REFUSAL_BODY)  # a second client, verified
        assert until(lambda: len(probe.done) == 1)
        assert len(probe.entered) == 2  # the stalled worker is the one still inside its handler
        assert probe.handshake.count(None) == 1  # only the second client's handshake finished
        assert until(lambda: len(probe.done) == 2)  # then the stalled one ends on its own
        assert quiet(capfd) and probe.hook == []
    finally:
        stalled.close()


def drip(port: int, stop: threading.Event) -> None:
    raw = socket.create_connection(("127.0.0.1", port), timeout=10)
    try:
        raw.sendall(HELLO_START)
        while not stop.is_set():
            raw.sendall(b"\x00")
            time.sleep(0.1)
    except OSError:
        pass
    finally:
        raw.close()


def test_a_handshake_that_drips_ends_at_the_socket_timeout_from_its_start(  # row 5
        tls, capfd, probe, short):
    _, port, _ = tls
    short(1, 60)  # the 60-second connection deadline can't be what ends this
    stop = threading.Event()
    sender = threading.Thread(target=drip, args=(port, stop), daemon=True)
    sender.start()
    try:
        assert until(lambda: len(probe.entered) == 1) and probe.done == []
        assert until(lambda: len(probe.done) == 1, 10)
        assert [type(e) for e in probe.handshake] == [TimeoutError]
        assert quiet(capfd)
    finally:
        stop.set()
        sender.join(10)


def test_a_handshake_that_drips_ends_at_the_connection_deadline_if_that_comes_first(  # row 5
        tls, capfd, probe, short):
    _, port, _ = tls
    short(60, 1)  # the 60-second socket timeout can't be what ends this
    stop = threading.Event()
    sender = threading.Thread(target=drip, args=(port, stop), daemon=True)
    sender.start()
    try:
        assert until(lambda: len(probe.entered) == 1) and probe.done == []
        assert until(lambda: len(probe.done) == 1, 10)
        assert len(probe.handshake) == 1 and isinstance(probe.handshake[0], OSError)
        assert not isinstance(probe.handshake[0], TimeoutError)
        assert quiet(capfd) and probe.hook == []
    finally:
        stop.set()
        sender.join(10)


def test_a_deadline_that_fires_before_the_handshake_makes_it_raise_an_oserror(  # row 10
        tls, capfd, probe, short, monkeypatch):
    _, port, _ = tls
    short(60, 0.05)
    fired = threading.Event()
    shutdown = socket.socket.shutdown
    handshake = ssl.SSLSocket.do_handshake  # the recording wrapper of `probe`

    def shut(self, how):
        shutdown(self, how)
        if how == socket.SHUT_RDWR:
            fired.set()

    def late(self, *args):
        assert fired.wait(10)  # the timer's shutdown is complete before the handshake starts
        handshake(self, *args)

    monkeypatch.setattr(socket.socket, "shutdown", shut)
    monkeypatch.setattr(ssl.SSLSocket, "do_handshake", late)
    with socket.create_connection(("127.0.0.1", port), timeout=10) as raw:
        assert until(lambda: len(probe.done) == 1)
        assert ends_without_http(raw)
    assert len(probe.handshake) == 1 and isinstance(probe.handshake[0], OSError)
    assert probe.raised == [] and probe.hook == [] and quiet(capfd)


@pytest.mark.parametrize("limits", [(60, 1), (1, 60)], ids=["deadline", "read timeout"])
def test_a_request_left_half_sent_over_tls_ends_with_no_answer_and_no_output(  # row 21
        tls, capfd, probe, short, limits):
    _, port, client = tls
    short(*limits)
    with open_tls(port, client) as connection:
        connection.sendall(b"GET /x HT")
        try:
            data = read_all(connection)
        except (ssl.SSLEOFError, ConnectionResetError):
            data = b""  # the stream ended with no TLS close, and nothing was garbled
        assert data == b""
    # A read that the deadline cut can reach the error hook; the hook writes nothing.
    assert until(lambda: len(probe.done) == 1) and quiet(capfd)


# ---- accept-loop failures (rows 11, 17) ----

class Refusing:
    """A context stub whose `wrap_socket` raises, and keeps the socket it was given."""

    def __init__(self, failure: Exception) -> None:
        self.failure, self.taken = failure, []

    def wrap_socket(self, request, **kwargs):
        self.taken.append(request)
        raise self.failure


@pytest.mark.parametrize("failure", [OSError("injected"), RuntimeError("injected")],
                         ids=["oserror", "other exception"])
def test_a_wrap_that_raises_closes_the_accepted_socket_and_the_loop_goes_on(  # rows 11, 17
        tls, capfd, probe, failure):
    service, port, client = tls
    real = service.public.page_tls
    stub = Refusing(failure)
    service.public.page_tls = stub
    with socket.create_connection(("127.0.0.1", port), timeout=10) as raw:
        assert until(lambda: len(stub.taken) == 1)
        assert ends_without_http(raw)
    assert stub.taken[0].fileno() == -1  # closed
    service.public.page_tls = real
    assert tls_get(port, client)[1].endswith(REFUSAL_BODY)  # the same server still answers
    assert quiet(capfd)


# ---- renewal (row 23) ----

def leaf(port: int, context: ssl.SSLContext) -> str:
    with open_tls(port, context) as connection:
        return hashlib.sha256(connection.getpeercert(binary_form=True)).hexdigest()


def test_a_running_server_keeps_its_certificate_and_a_restart_serves_the_new_one(  # row 23
        started, tmp_path):
    first = make_pair(tmp_path, "first")
    second = make_pair(tmp_path, "second")
    trusts_first, trusts_second = trusting(first[0]), trusting(second[0])
    served = tmp_path / "served.crt", tmp_path / "served.key"
    served[0].write_bytes(first[0].read_bytes())
    served[1].write_bytes(first[1].read_bytes())
    argv = ("--page-cert-file", str(served[0]), "--page-key-file", str(served[1]))
    service = started(*argv)
    port = service.public.server_address[1]
    before = leaf(port, trusts_first)
    served[0].write_bytes(second[0].read_bytes())
    served[1].write_bytes(second[1].read_bytes())
    assert leaf(port, trusts_first) == before  # the running server doesn't read the files again
    restarted = started(*argv, state="state2", counter="counter2")
    assert leaf(restarted.public.server_address[1], trusts_second) != before
