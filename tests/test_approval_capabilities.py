"""Row D7e: the capability report on the internal listener, for the installer's identity only."""

import json
from pathlib import Path

import pytest
from approval_service_support import CONSOLE, Harness

INSTALLER = "system:serviceaccount:dmf-approval:approval-installer"
ROUTE = "/v1/capabilities"
VERSION_FILE = Path(__file__).resolve().parent.parent / "VERSION"


@pytest.fixture
def h(tmp_path):
    harness = Harness(tmp_path)
    harness.identity = {"username": INSTALLER, "audiences": ["approval-service"]}
    yield harness
    harness.close()


def test_the_installer_gets_200_and_exactly_a_version_the_capability_list_and_first_passkey(h):
    status, body = h.internal("POST", ROUTE, {}, token="installer")
    assert status == 200, body
    answer = json.loads(body)
    assert set(answer) == {"version", "capabilities", "first_passkey"}
    assert isinstance(answer["version"], str)
    assert answer["capabilities"] == ["first-enrollment"]


def test_the_reported_version_equals_the_text_of_the_version_file(h):
    answer = json.loads(h.internal("POST", ROUTE, {}, token="installer")[1])
    assert answer["version"] == VERSION_FILE.read_text().strip()


@pytest.mark.parametrize("token, identity", [
    ("good", {"username": CONSOLE, "audiences": ["approval-service"]}),
    (None, None),
    ("good", {"username": INSTALLER, "audiences": ["approval-audit-owner"]}),
])
def test_the_console_no_token_and_a_wrong_audience_get_401(h, token, identity):
    h.identity = identity or h.identity
    assert h.internal("POST", ROUTE, {}, token=token)[0] == 401


def test_a_review_that_does_not_answer_gets_503(h):
    h.identity = None
    assert h.internal("POST", ROUTE, {}, token="installer")[0] == 503


def test_a_body_with_a_field_gets_400(h):
    assert h.internal("POST", ROUTE, {"x": 1}, token="installer")[0] == 400
