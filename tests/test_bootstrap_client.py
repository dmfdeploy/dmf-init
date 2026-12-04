"""The installer's client against a stand-in that answers a given status (row D11, parts 1b and
2b1), once through a fake transport and once through the HTTP transport of the test support. The
stand-in's bodies hold text that no error may repeat."""

import dataclasses
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from bootstrap_http_support import http_transport

from dmf_init.approval.bootstrap_client import (
    BootstrapClient,
    NotAuthorized,
    Refused,
    UnknownSession,
    Unusable,
)

BODY_TEXT = "BODYTEXT-SECRET"
TOKEN = "token-SECRET-1"


class StandIn(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.bodies.append(body)
        self.server.seen.append((self.path, self.headers["Authorization"]))
        status, body = self.server.answer
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:
        """Log nothing."""


class FakeTransport:
    """The client's transport, answering `answer` and recording each call."""

    def __init__(self) -> None:
        self.seen, self.bodies, self.answer = [], [], (200, {})
        self.client = BootstrapClient(self)

    def __call__(self, route, body):
        self.seen.append(route)
        self.bodies.append(body)
        status, answer = self.answer
        return status, answer

    def stop(self) -> None:
        self.answer = (0, None)


class HttpStandIn:
    def __init__(self, tmp_path) -> None:
        self.server = HTTPServer(("127.0.0.1", 0), StandIn)
        self.server.seen, self.server.bodies, self.server.answer = [], [], (200, {})
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.token_file = tmp_path / "token"
        self.token_file.write_text(TOKEN)
        url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.client = BootstrapClient(http_transport(url, self.token_file))
        self.url = url

    bodies = property(lambda self: self.server.bodies)
    seen = property(lambda self: [path for path, _ in self.server.seen])
    answer = property(lambda self: self.server.answer,
                      lambda self, value: setattr(self.server, "answer", value))

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(params=["fake transport", "http transport"])
def stand_in(request, tmp_path):
    stand = FakeTransport() if request.param == "fake transport" else HttpStandIn(tmp_path)
    yield stand
    if isinstance(stand, HttpStandIn):
        stand.stop()


CALLS = {"capabilities": lambda c: c.capabilities(), "start": lambda c: c.start(),
         "credential": lambda c: c.credential("s"), "result": lambda c: c.result("s"),
         "confirm": lambda c: c.confirm("s", "f", 0, "c")}


@pytest.mark.parametrize("status, kind", [(401, NotAuthorized), (404, UnknownSession),
                                          (409, Refused), (500, Unusable)])
@pytest.mark.parametrize("call", CALLS)
def test_a_status_is_a_typed_error_that_holds_no_body_or_token(
        stand_in, caplog, call, status, kind):
    caplog.set_level(logging.DEBUG)
    stand_in.answer = (status, {"error": BODY_TEXT})
    with pytest.raises(kind) as error:
        CALLS[call](stand_in.client)
    texts = str(error.value) + repr(error.value) + repr(error.value.__cause__)
    assert BODY_TEXT not in texts + caplog.text and TOKEN not in texts + caplog.text


def test_an_unknown_outcome_from_confirm_is_returned_and_not_resent(stand_in):
    stand_in.answer = (202, {"result": "unknown"})
    outcome = stand_in.client.confirm("s", "f", 0, "c")
    assert (outcome.result, outcome.registry_version) == ("unknown", None)
    assert len(stand_in.seen) == 1


def test_an_unknown_outcome_from_another_route_is_refused(stand_in):
    stand_in.answer = (202, {"result": "unknown"})
    with pytest.raises(Unusable):
        stand_in.client.credential("s")


def test_the_http_transport_sends_the_new_token_on_the_second_call(tmp_path):
    stand = HttpStandIn(tmp_path)
    stand.answer = (202, {"result": "unknown"})
    stand.client.confirm("s", "f", 0, "c")
    stand.token_file.write_text("new-token\n")
    stand.client.confirm("s", "f", 0, "c")
    assert [auth for _, auth in stand.server.seen] == [f"Bearer {TOKEN}", "Bearer new-token"]
    stand.stop()


def test_the_group_is_sent_only_when_given(stand_in):
    stand_in.answer = (200, {"result": "done", "registry_version": 1})
    assert stand_in.client.confirm("s", "f", 0, "c", group="new").registry_version == 1
    assert stand_in.client.confirm("s", "f", 0, "c").result == "done"
    assert ["group" in body for body in stand_in.bodies] == [True, False]


def test_no_service_is_an_unusable_answer(stand_in):
    stand_in.stop()
    with pytest.raises(Unusable):
        stand_in.client.start()


@pytest.mark.parametrize("value", ["none", "pending", "enrolled"])
def test_capabilities_returns_the_names_and_the_field_and_sends_an_empty_body_to_its_route(
        stand_in, value):
    stand_in.answer = (200, {"version": 1, "capabilities": ["first-enrollment"],
                             "first_passkey": value})
    answer = stand_in.client.capabilities()
    assert (tuple(answer.names), answer.first_passkey) == (("first-enrollment",), value)
    assert (stand_in.seen, stand_in.bodies) == (["/v1/capabilities"], [{}])


@pytest.mark.parametrize("value", ["done", "", "None", "ENROLLED", None, 1, True, ["none"], {}])
def test_capabilities_refuses_a_field_that_is_not_one_of_the_three_words(stand_in, value):
    stand_in.answer = (200, {"version": 1, "capabilities": ["first-enrollment"],
                             "first_passkey": value})
    with pytest.raises(Unusable):
        stand_in.client.capabilities()


def test_the_capabilities_record_is_frozen(stand_in):
    stand_in.answer = (200, {"version": 1, "capabilities": [], "first_passkey": "none"})
    answer = stand_in.client.capabilities()
    with pytest.raises(dataclasses.FrozenInstanceError):
        answer.first_passkey = "enrolled"  # type: ignore[misc]


@pytest.mark.parametrize("answer", [
    {"version": 1, "capabilities": []},
    {"capabilities": [], "first_passkey": "none"}, {"version": 1, "first_passkey": "none"},
    {"version": 1, "capabilities": "first-enrollment", "first_passkey": "none"},
    {"version": 1, "capabilities": [1], "first_passkey": "none"},
    {"version": 1, "capabilities": [], "first_passkey": "none", "extra": 1}])
def test_capabilities_refuses_an_answer_that_is_not_exactly_the_three_keys_with_a_list_of_names(
        stand_in, answer):
    stand_in.answer = (200, answer)
    with pytest.raises(Unusable):
        stand_in.client.capabilities()


@pytest.mark.parametrize("word", ["done", "pending"])
def test_result_returns_done_and_pending_and_sends_the_session(stand_in, word):
    stand_in.answer = (200, {"result": word})
    assert stand_in.client.result("s") == word
    assert (stand_in.seen, stand_in.bodies) == (["/v1/bootstrap/result"], [{"session": "s"}])


@pytest.mark.parametrize("answer", [{"result": "done", "extra": 1}, {"result": "maybe"}, {}])
def test_result_refuses_an_extra_key_a_wrong_word_and_an_empty_answer(stand_in, answer):
    stand_in.answer = (200, answer)
    with pytest.raises(Unusable):
        stand_in.client.result("s")


def test_result_raises_unknown_session_for_404(stand_in):
    stand_in.answer = (404, {"error": BODY_TEXT})
    with pytest.raises(UnknownSession):
        stand_in.client.result("s")
