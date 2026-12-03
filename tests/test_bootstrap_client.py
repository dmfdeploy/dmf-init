"""The installer's client against a stand-in service that answers a given status (row D11,
part 1b). The stand-in's bodies hold text that no error may repeat."""

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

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


@pytest.fixture
def stand_in(tmp_path):
    server = HTTPServer(("127.0.0.1", 0), StandIn)
    server.seen, server.bodies, server.answer = [], [], (200, {})
    threading.Thread(target=server.serve_forever, daemon=True).start()
    token = tmp_path / "token"
    token.write_text(TOKEN)
    server.client = BootstrapClient(f"http://127.0.0.1:{server.server_address[1]}", token)
    server.token_file = token
    yield server
    server.shutdown()
    server.server_close()


CALLS = {"start": lambda c: c.start(), "credential": lambda c: c.credential("s"),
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


def test_the_second_call_sends_the_new_token(stand_in):
    stand_in.answer = (202, {"result": "unknown"})
    stand_in.client.confirm("s", "f", 0, "c")
    stand_in.token_file.write_text("new-token\n")
    stand_in.client.confirm("s", "f", 0, "c")
    assert [auth for _, auth in stand_in.seen] == [f"Bearer {TOKEN}", "Bearer new-token"]


def test_the_group_is_sent_only_when_given(stand_in):
    stand_in.answer = (200, {"result": "done", "registry_version": 1})
    assert stand_in.client.confirm("s", "f", 0, "c", group="new").registry_version == 1
    assert stand_in.client.confirm("s", "f", 0, "c").result == "done"
    assert ["group" in body for body in stand_in.bodies] == [True, False]


def test_no_service_is_an_unusable_answer(stand_in):
    stand_in.shutdown()
    stand_in.server_close()
    with pytest.raises(Unusable):
        stand_in.client.start()
