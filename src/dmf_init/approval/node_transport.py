"""Reach the approval service's internal listener from the installer, through the install's node.

The installer sends one program to the node over SSH. The program reads one JSON line on standard
input, asks the cluster for a short-lived service-account token, forwards the service's port to
the node's loopback address, sends one request with the token in the `Authorization` header and
prints the status and the body on one line. The token stays inside that program: it is in no
argument list and no output. A failed stop of the forward is ignored, and after a good answer
the program prints the answer. Each other failure the program checks for ends with an exit code
and no output: 2 no token, 3 no port or no port-forward, 4 no answer or a request line it can't
read. The program starts the forward under `timeout 60`.
"""

from __future__ import annotations

import json
import shlex
import subprocess
from collections.abc import Callable
from typing import Any

TIMEOUT_SECONDS = 45

PROGRAM = r'''
import http.client, json, re, subprocess, sys
KC = ["sudo", "-n", "kubectl", "--kubeconfig", "/etc/rancher/k3s/k3s.yaml"]
NS = ["-n", "dmf-approval"]
def out(args, code):
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        sys.exit(code)
    if done.returncode != 0 or not done.stdout.strip():
        sys.exit(code)
    return done.stdout.strip()
try:
    req = json.loads(sys.stdin.readline())
    path, body = req["path"], json.dumps(req["body"])
except (ValueError, KeyError, TypeError):
    sys.exit(4)
token = out(KC + ["create", "token", "approval-installer", *NS,
                  "--audience", "approval-service", "--duration", "600s"], 2)
port = out(KC + ["get", "svc", "approval-service-internal", *NS,
                 "-o", "jsonpath={.spec.ports[0].port}"], 3)
try:
    fwd = subprocess.Popen(["sudo", "-n", "timeout", "60", *KC[2:], "port-forward", *NS,
                            "--address", "127.0.0.1", "svc/approval-service-internal",
                            ":" + port],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
except (OSError, subprocess.SubprocessError):
    sys.exit(3)
try:
    match = re.match(r"Forwarding from 127\.0\.0\.1:(\d+)", fwd.stdout.readline())
    if not match:
        sys.exit(3)
    try:
        conn = http.client.HTTPConnection("127.0.0.1", int(match.group(1)), timeout=15)
        conn.request("POST", path, body, {"Authorization": "Bearer " + token,
                                          "Content-Type": "application/json"})
        resp = conn.getresponse()
        answer = json.dumps(json.loads(resp.read().decode()))
    except (OSError, ValueError, http.client.HTTPException):
        sys.exit(4)
    print(resp.status, answer)
finally:
    try:
        fwd.terminate()
    except OSError:
        pass
'''

Runner = Callable[..., subprocess.CompletedProcess]


class NodeTransport:
    """A transport for `BootstrapClient`: `(route, body)` to `(status, answer)`.

    Status `0` means no usable answer: the node didn't answer, the program failed, or its output
    isn't one line of a status and a JSON object. Nothing from a failure is kept or shown.
    """

    def __init__(self, run_remote: Runner) -> None:
        self._run = run_remote

    def __call__(self, route: str, body: dict[str, Any]) -> tuple[int, dict | None]:
        request = json.dumps({"path": route, "body": body})
        try:
            done = self._run(["python3", "-c", shlex.quote(PROGRAM)],
                             input_text=request + "\n", timeout=TIMEOUT_SECONDS)
            return _parsed(done.returncode, done.stdout)
        except (subprocess.SubprocessError, RuntimeError, OSError):
            return 0, None


def _parsed(returncode: int, stdout: str) -> tuple[int, dict | None]:
    lines = stdout.splitlines() if returncode == 0 and isinstance(stdout, str) else []
    status, _, text = lines[0].partition(" ") if len(lines) == 1 else ("", "", "")
    try:
        answer = json.loads(text)
    except ValueError:
        return 0, None
    if not (status.isascii() and status.isdigit()) or not isinstance(answer, dict):
        return 0, None
    return int(status), answer
