"""The command `dmf-approval-service` (row D6a): its flags, its refusals and its two listeners."""

import http.client
import importlib.util
import json
import os
import socket
import sys
import tomllib
from pathlib import Path

import pytest
from approval_catalogue_support import build_mount
from approval_state_support import FakeOwner

from dmf_init.approval import serve
from dmf_init.approval.public_http import PAGE_DIR
from dmf_init.approval.service import INSTALLER

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("smoke", ROOT / "scripts/release_smoke_check.py")
smoke = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = smoke
spec.loader.exec_module(smoke)

CATALOGUE = Path(__file__).parent / "fixtures" / "approval_catalogue"
CONSOLE = "system:serviceaccount:dmf-approval:approval-console"
REQUIRED = ["--state-dir", "--counter-dir", "--catalogue-dir", "--rp-id", "--origin",
            "--console-username", "--owner-url", "--owner-token-file"]


def review_as(username: str):
    def review(token: str, audience: str) -> dict:
        return {"authenticated": True, "user": {"username": username},
                "audiences": ["approval-service"]}
    return review


def flags(tmp_path: Path, *extra: str, state: str = "state", counter: str = "counter"):
    (tmp_path / state).mkdir(exist_ok=True)
    base = tmp_path / "catalogue"
    if not base.exists():
        base.mkdir()
        policy = "ops-admin-password-rotation.hcl"
        build_mount(base, (CATALOGUE / "catalogue.yml").read_text(),
                    {policy: (CATALOGUE / policy).read_bytes()})
    return ["--state-dir", str(tmp_path / state), "--counter-dir", str(tmp_path / counter),
            "--catalogue-dir", str(base / "mount"), "--rp-id", "approve.example.com",
            "--origin", "https://approve.example.com", "--console-username", CONSOLE,
            "--public-host", "127.0.0.1", "--public-port", "0",
            "--internal-host", "127.0.0.1", "--internal-port", "0",
            "--owner-url", "http://owner.invalid", "--owner-token-file", str(tmp_path / "t"),
            *extra]


def call(service, method: str, path: str):
    port = service.internal.server_address[1]
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request(method, path, body="{}", headers={"Authorization": "Bearer t"})
    response = connection.getresponse()
    answer = response.status, response.read()
    connection.close()
    return answer


@pytest.fixture
def started(tmp_path):
    services = []

    def start(*extra, username=INSTALLER):
        service = serve.build(flags(tmp_path, *extra), review_as(username), FakeOwner())
        services.append(service)
        return service

    yield start
    for service in services:
        service.close()


def test_the_console_script_is_declared():
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    assert scripts["dmf-approval-service"] == "dmf_init.approval.serve:main"


@pytest.mark.parametrize("flag", REQUIRED)
def test_a_missing_required_flag_exits_with_a_message_and_starts_no_service(
        tmp_path, monkeypatch, capsys, flag):
    def never(*args, **kwargs):
        raise AssertionError("a service was constructed")

    monkeypatch.setattr(serve, "ApprovalService", never)
    argv = flags(tmp_path)
    at = argv.index(flag)
    del argv[at:at + 2]
    with pytest.raises(SystemExit) as stopped:
        serve.build(argv, review_as(INSTALLER), FakeOwner())
    assert stopped.value.code == 2
    assert flag in capsys.readouterr().err


def test_both_listeners_answer(started):
    service = started()
    assert call(service, "GET", "/healthz")[0] == 200
    status, body = call(service, "POST", "/v1/capabilities")
    assert status == 200 and json.loads(body)["capabilities"] == ["first-enrollment"]
    connection = http.client.HTTPConnection("127.0.0.1", service.public.server_address[1])
    connection.request("GET", "/anything")
    response = connection.getresponse()
    assert (response.status, response.read()) == (404, b"not found\n")
    connection.close()


def test_a_review_naming_the_console_gets_401_on_the_installers_route(started):
    service = started(username=CONSOLE)
    assert call(service, "POST", "/v1/capabilities")[0] == 401


def test_a_second_start_over_the_same_state_directory_refuses_with_a_fixed_text(
        started, tmp_path):
    started()
    with pytest.raises(SystemExit) as stopped:
        serve.build(flags(tmp_path, counter="other"), review_as(INSTALLER), FakeOwner())
    assert str(stopped.value) == serve.REFUSAL


def refused(tmp_path, argv):
    with pytest.raises(SystemExit) as stopped:
        serve.build(argv, review_as(INSTALLER), FakeOwner())
    assert str(stopped.value) == serve.REFUSAL
    assert str(tmp_path) not in str(stopped.value)


needs_user = pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores directory permissions, so nothing is unwritable")


def test_a_missing_state_directory_refuses_with_the_fixed_text(tmp_path):
    argv = flags(tmp_path)
    (tmp_path / "state").rmdir()
    refused(tmp_path, argv)


@needs_user
def test_an_unwritable_state_directory_refuses_with_the_fixed_text(tmp_path):
    argv = flags(tmp_path)
    (tmp_path / "state").chmod(0o500)
    try:
        refused(tmp_path, argv)
    finally:
        (tmp_path / "state").chmod(0o700)


def test_a_state_path_that_is_a_file_refuses_with_the_fixed_text(tmp_path):
    argv = flags(tmp_path)
    (tmp_path / "state").rmdir()
    (tmp_path / "state").write_text("not a directory")
    refused(tmp_path, argv)


@needs_user
def test_an_unwritable_counter_directory_refuses_with_the_fixed_text(tmp_path):
    argv = flags(tmp_path)
    (tmp_path / "counter").mkdir(mode=0o500)
    try:
        refused(tmp_path, argv)
    finally:
        (tmp_path / "counter").chmod(0o700)


def test_a_counter_path_that_is_a_file_refuses_with_the_fixed_text(tmp_path):
    argv = flags(tmp_path)
    (tmp_path / "counter").write_text("not a directory")
    refused(tmp_path, argv)


def test_a_public_address_in_use_raises_an_oserror_that_is_not_a_refusal(tmp_path):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = str(taken.getsockname()[1])
        argv = flags(tmp_path, "--public-port", port)
        with pytest.raises(OSError) as raised:
            serve.build(argv, review_as(INSTALLER), FakeOwner())
    assert not isinstance(raised.value, SystemExit)


def test_no_flag_name_holds_executor_or_operation():
    names = [a for action in serve.parser()._actions for a in action.option_strings]
    assert not [n for n in names if "executor" in n or "operation" in n]


def test_the_packaged_page_is_the_default_static_directory(started):
    assert started().public.static_dir == PAGE_DIR.resolve()


def test_an_explicit_static_directory_replaces_the_packaged_page(started, tmp_path):
    assert started("--static-dir", str(tmp_path)).public.static_dir == (
        tmp_path.resolve())


def test_the_installers_name_is_the_default_installer_username(started):
    assert serve.parser().get_default("installer_username") == INSTALLER


def test_the_smoke_check_command_starts_the_script_with_every_required_flag():
    command = smoke.approval_command("/smoke", "0.0.0.0", 8443, 8080)
    assert command[0] == "dmf-approval-service"
    assert set(REQUIRED) <= set(command)


@pytest.mark.parametrize("given", [["--unseal-key-file"], ["--store-url"],
                                   ["--unseal-key-file", "--store-ca-file"]])
def test_the_unseal_flags_go_together(tmp_path, given):
    values = {"--unseal-key-file": str(tmp_path / "k"), "--store-url": "https://store.invalid",
              "--store-ca-file": str(tmp_path / "ca")}
    extra = [part for flag in given for part in (flag, values[flag])]
    with pytest.raises(SystemExit) as stopped:
        serve.build(flags(tmp_path, *extra), review_as(INSTALLER), FakeOwner())
    assert stopped.value.code == 2


@pytest.mark.parametrize("url", ["http://store.invalid", "https://u@store.invalid",
                                 "https://store.invalid/?q=1"])
def test_a_store_address_that_is_not_plain_https_is_refused_at_startup(tmp_path, url):
    extra = ["--unseal-key-file", str(tmp_path / "k"), "--store-url", url,
             "--store-ca-file", str(tmp_path / "ca")]
    with pytest.raises(SystemExit) as stopped:
        serve.build(flags(tmp_path, *extra), review_as(INSTALLER), FakeOwner())
    assert stopped.value.code == 2
