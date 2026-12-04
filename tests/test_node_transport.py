"""The node transport: the request and the answer, what the runner is given, what a failure
leaves, and the real program text run against shims and the real service (row D11, part 2b1).
Every secret in this file is a fixed fake."""

import json
import logging
import shlex
import subprocess

import pytest
from node_transport_support import FAKE_TOKEN, TokenEnroller, run_program, shim_folder

from dmf_init import bootstrap_steps
from dmf_init.approval.node_transport import PROGRAM, NodeTransport

CODE = "CODE-SECRET-8"
SESSION = "S" * 22
BODY = {"session": SESSION, "copy": "COPY-SECRET"}


class Runner:
    """Stands in for the SSH runner. Records each call and answers with `result`."""

    def __init__(self, result) -> None:
        self.calls, self.result = [], result

    def __call__(self, remote_argv, *, input_text=None, timeout=30):
        self.calls.append((remote_argv, input_text, timeout))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def finished(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess(["x"], returncode, stdout, stderr)


def test_the_request_goes_in_input_text_and_the_answer_is_one_line_of_status_and_body():
    runner = Runner(finished('200 {"result": "done"}\n'))
    assert NodeTransport(runner)("/v1/bootstrap/result", BODY) == (200, {"result": "done"})
    (argv, input_text, timeout), = runner.calls
    assert input_text.endswith("\n") and "\n" not in input_text[:-1]
    assert json.loads(input_text) == {"path": "/v1/bootstrap/result", "body": BODY}
    assert timeout == 45
    assert argv == ["python3", "-c", shlex.quote(PROGRAM)]


def test_the_argument_list_holds_the_program_text_and_no_session_copy_or_code():
    runner = Runner(finished('200 {"code": "' + CODE + '"}'))
    NodeTransport(runner)("/v1/bootstrap/confirm", {**BODY, "code": CODE})
    argv = runner.calls[0][0]
    assert all(secret not in " ".join(argv) for secret in (SESSION, "COPY-SECRET", CODE))


def test_the_program_text_holds_no_token_value_and_no_bearer_value():
    assert FAKE_TOKEN not in PROGRAM
    assert PROGRAM.count("Bearer") == 1 and '"Bearer " + token' in PROGRAM


@pytest.mark.parametrize("failure", [
    subprocess.TimeoutExpired(["ssh", "x", CODE], 45, output=CODE, stderr=CODE),
    RuntimeError("SSH target not resolvable from inventory"),
    OSError(CODE),
    finished(f"200 {CODE}", returncode=3),
    finished(""),
    finished("not a line"),
    finished("200 not-json"),
    finished('200 ["a list"]'),
    finished('20x {"a": 1}'),
    finished('200 {"a": 1}\n200 {"a": 1}'),
])
def test_a_failure_gives_status_zero_and_leaves_no_code_in_the_result_logs_or_output(
        failure, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    status = NodeTransport(Runner(failure))("/v1/bootstrap", {})
    assert status == (0, None)
    out, err = capfd.readouterr()
    assert CODE not in repr(status) + caplog.text + out + err


def test_the_runner_standard_error_is_in_no_result():  # the transport never reads it
    result = NodeTransport(Runner(finished('200 {"a": 1}', stderr=CODE)))("/v1/bootstrap", {})
    assert CODE not in repr(result)


def test_the_openbao_runner_passes_input_and_timeout_on_and_defaults_to_thirty_seconds(
        monkeypatch):
    seen = {}
    monkeypatch.setattr(bootstrap_steps, "_resolve_openbao_ssh", lambda ctx: ("node", None))
    monkeypatch.setattr(bootstrap_steps.subprocess, "run",
                        lambda argv, **options: seen.update(options, argv=argv))
    bootstrap_steps._run_openbao_ssh(object(), ["true"])
    assert (seen["timeout"], seen["input"]) == (30, None)
    bootstrap_steps._run_openbao_ssh(object(), ["true"], input_text="x\n", timeout=45)
    assert (seen["timeout"], seen["input"]) == (45, "x\n")


@pytest.fixture
def service(tmp_path):
    harness = TokenEnroller(tmp_path, credential=None)
    yield harness
    harness.close()


def program(service, tmp_path, request, **env):
    folder = shim_folder(tmp_path / "shims")
    done = run_program(PROGRAM, json.dumps(request) + "\n", folder, service.internal_port, **env)
    log = (folder / "kubectl.log").read_text() if (folder / "kubectl.log").exists() else ""
    return done, log


def test_the_program_prints_the_status_and_the_body_and_keeps_the_token_out_of_arguments(
        service, tmp_path):
    done, log = program(service, tmp_path, {"path": "/v1/capabilities", "body": {}})
    assert done.returncode == 0 and done.stderr == ""
    status, _, body = done.stdout.partition(" ")
    assert (int(status), json.loads(body)["capabilities"]) == (200, ["first-enrollment"])
    assert done.stdout.count("\n") == 1 and FAKE_TOKEN not in done.stdout
    assert [line.split()[2] for line in log.splitlines()] == ["create", "get", "port-forward"]
    assert FAKE_TOKEN not in log
    assert service.tokens == [FAKE_TOKEN]  # the service saw it in the Authorization header


def test_the_program_prints_a_refusal_status_with_its_body(service, tmp_path):
    done, _ = program(service, tmp_path, {"path": "/v1/capabilities", "body": {}},
                      SHIM_TOKEN="other-token")
    assert done.returncode == 0 and done.stdout.startswith("401 ")


@pytest.mark.parametrize("fail, code", [("FAIL_CREATE", 2), ("FAIL_GET", 3), ("FAIL_FORWARD", 3)])
def test_a_failing_shim_gives_its_exit_code_and_no_output(service, tmp_path, fail, code):
    done, _ = program(service, tmp_path, {"path": "/v1/capabilities", "body": {}}, **{fail: "1"})
    assert (done.returncode, done.stdout, done.stderr) == (code, "", "")


def test_a_request_the_program_cannot_read_gives_exit_code_four_and_no_output(service, tmp_path):
    folder = shim_folder(tmp_path / "shims")
    done = run_program(PROGRAM, "not json\n", folder, service.internal_port)
    assert (done.returncode, done.stdout, done.stderr) == (4, "", "")


def test_a_port_with_no_listener_gives_exit_code_four_and_no_output(service, tmp_path):
    folder = shim_folder(tmp_path / "shims")
    request = json.dumps({"path": "/v1/capabilities", "body": {}}) + "\n"
    done = run_program(PROGRAM, request, folder, 1)
    assert (done.returncode, done.stdout, done.stderr) == (4, "", "")
