#!/usr/bin/env python3
"""Release smoke check (G10): start a deployed entry point in its image and wait for its answers.

Usage: release_smoke_check.py {launcher,audit-owner,approval} IMAGE [--platform P] [--timeout S]

An entry point starts when its process runs in the image, reads the test configuration that this
script writes (no secret and no value the build plan doesn't name), and each of its listeners
answers one request with an answer of its own: the launcher's `200` on its web port, the audit
owner's `401` to a call without a token, and, for the approval service, the uniform `404` on the
public listener and a `401` on the internal listener for a call without a token. Help text, a
version or an import doesn't count. A process that exits early, or a listener that doesn't answer
before the time limit, fails the check. The script uses the standard library only. It publishes
ports on the loopback address only. It reaches a registry in one case: for an image given as
name@sha256:<digest> with a platform, it reads the index from the registry to pick the manifest
of that platform, and pulls that manifest by its own digest before it starts the container.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

LOOPBACK = "127.0.0.1"
KUBE = "/var/run/secrets/kubernetes.io/serviceaccount"
REFUSAL_BODY = b"not found\n"
POLICY = b'path "sys/health" {\n  capabilities = ["read"]\n}\n'
CATALOGUE = f"""schema_version: 1
entries:
  - name: smoke
    consequence: Changes nothing.
    policy_name: catalogue-smoke
    policy_file: files/policies/catalogue/smoke.hcl
    policy_sha256: {hashlib.sha256(POLICY).hexdigest()}
    requests:
      - path: sys/health
        capability: read
    request_count: 1
    parameters: {{}}
"""


class SmokeFailure(Exception):
    """The entry point didn't start."""


@dataclass(frozen=True)
class Probe:
    """One request that a listener must answer: the status, and the body if one is given."""

    port: int
    method: str
    path: str
    status: int
    body: bytes | None = None


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind((LOOPBACK, 0))
        return sock.getsockname()[1]


def ask(probe: Probe) -> bool | None:
    """Send the probe's request with no token. Return None if nothing answered yet."""
    connection = http.client.HTTPConnection(LOOPBACK, probe.port, timeout=2)
    try:
        connection.request(probe.method, probe.path)
        response = connection.getresponse()
        body = response.read()
    except (OSError, http.client.HTTPException):
        return None
    finally:
        connection.close()
    return response.status == probe.status and probe.body in (None, body)


def check(argv: list[str], probes: list[Probe], timeout: float) -> None:
    """Run `argv` and wait until every probe is answered. Raise SmokeFailure otherwise."""
    pending = list(probes)
    process = subprocess.Popen(argv, stdin=subprocess.DEVNULL)
    deadline = time.monotonic() + timeout
    try:
        while pending:
            if process.poll() is not None:
                raise SmokeFailure(f"the process exited with status {process.returncode}")
            if time.monotonic() > deadline:
                raise SmokeFailure(f"no answer on port {pending[0].port} in {timeout:g} seconds")
            answered = ask(pending[0])
            if answered is False:
                raise SmokeFailure(f"port {pending[0].port} gave an answer that isn't its own")
            if answered:
                pending.pop(0)
            else:
                time.sleep(0.2)
    finally:
        process.terminate()
        process.wait()


def write_config(root: Path) -> None:
    """Write the test configuration for all three entry points under `root`."""
    for name in ("state", "counter", "page", "audit", "mount"):
        (root / name).mkdir()
    (root / "page" / "index.html").write_text("<!doctype html>\n")
    (root / "token").write_text("smoke-test-token\n")
    (root / "ca.crt").write_text("smoke-test-ca\n")
    folder = root / "mount" / "..2026_01_01_00_00_00.1"
    folder.mkdir()
    (folder / "catalogue.yml").write_text(CATALOGUE)
    (folder / "smoke.hcl").write_bytes(POLICY)
    (root / "mount" / "..data").symlink_to(folder.name)
    for key in ("catalogue.yml", "smoke.hcl"):
        (root / "mount" / key).symlink_to(f"..data/{key}")
    os.rename(root / "mount", root / "catalogue")
    for path in (root, *root.rglob("*")):
        if not path.is_symlink():
            path.chmod(0o777 if path.is_dir() else 0o644)


def platform_image(image: str, platform: str) -> str:
    """For name@sha256:<index digest> and a platform, pull and return name@<platform digest>."""
    name, at, _ = image.partition("@sha256:")
    if not (at and platform):
        return image
    os_, _, arch = platform.partition("/")
    inspect = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", "--raw", image],
        capture_output=True, text=True,
    )
    if inspect.returncode:
        raise SmokeFailure(f"couldn't read {image}: {inspect.stderr.strip()}")
    try:
        entries = json.loads(inspect.stdout)["manifests"]
    except (ValueError, KeyError, TypeError):
        raise SmokeFailure(f"{image} isn't an image index") from None
    for entry in entries:
        found = entry.get("platform", {})
        if (found.get("os"), found.get("architecture")) == (os_, arch):
            picked = f"{name}@{entry['digest']}"
            break
    else:
        raise SmokeFailure(f"{image} has no manifest for {platform}")
    pull = subprocess.run(["docker", "pull", "--platform", platform, picked])
    if pull.returncode:
        raise SmokeFailure(f"couldn't pull {picked}")
    return picked


def docker_run(image: str, name: str, platform: str, options: list[str], command: list[str]):
    base = ["docker", "run", "--rm", "--init", "--name", name]
    return [*base, *(["--platform", platform] if platform else []), *options, image, *command]


def publish(host_port: int, container_port: int) -> list[str]:
    return ["-p", f"{LOOPBACK}:{host_port}:{container_port}"]


def launcher(image: str, root: Path, platform: str = "") -> tuple[list[str], list[Probe]]:
    port = free_port()
    # The launcher refuses a data root that is mounted noexec, so the mount is `:exec`, as in the
    # README's launch command.
    options = ["--tmpfs", "/tmp/dmf-init-data:exec", *publish(port, 8000)]
    probes = [Probe(port, "GET", "/healthz", 200)]
    return docker_run(image, "smoke-launcher", platform, options, []), probes


def audit_owner(image: str, root: Path, platform: str = "") -> tuple[list[str], list[Probe]]:
    port = free_port()
    options = [
        "-v", f"{root / 'audit'}:/var/lib/dmf-audit",
        "-v", f"{root / 'token'}:{KUBE}/token:ro",
        "-v", f"{root / 'ca.crt'}:{KUBE}/ca.crt:ro",
        *publish(port, 8080),
    ]
    probes = [Probe(port, "POST", "/v1/enroll", 401)]
    return docker_run(image, "smoke-audit", platform, options, []), probes


def approval_command(root: str, bind: str, public: int, internal: int) -> list[str]:
    """The command `dmf-approval-service` with the test configuration, serving both listeners."""
    return [
        "dmf-approval-service",
        "--state-dir", f"{root}/state", "--counter-dir", f"{root}/counter",
        "--catalogue-dir", f"{root}/catalogue", "--static-dir", f"{root}/page",
        "--rp-id", "smoke.invalid", "--origin", "https://smoke.invalid",
        "--console-username", "system:serviceaccount:smoke:console",
        "--public-host", bind, "--public-port", str(public),
        "--internal-host", bind, "--internal-port", str(internal),
        "--token-file", f"{root}/token", "--owner-token-file", f"{root}/token",
        "--ca-file", f"{root}/ca.crt", "--owner-url", "http://smoke.invalid",
    ]


def approval(image: str, root: Path, platform: str = "") -> tuple[list[str], list[Probe]]:
    public, internal = free_port(), free_port()
    options = ["-v", f"{root}:/smoke", *publish(public, 8443), *publish(internal, 8080)]
    command = approval_command("/smoke", "0.0.0.0", 8443, 8080)
    probes = [
        Probe(public, "GET", "/smoke", 404, REFUSAL_BODY),
        Probe(internal, "POST", "/v1/sessions", 401),
    ]
    return docker_run(image, "smoke-approval", platform, options, command), probes


ENTRY_POINTS = {"launcher": launcher, "audit-owner": audit_owner, "approval": approval}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Release smoke check (G10).")
    parser.add_argument("entry_point", choices=sorted(ENTRY_POINTS))
    parser.add_argument("image")
    parser.add_argument("--platform", default="", help="for example linux/arm64")
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_config(root)
        try:
            image = platform_image(args.image, args.platform)
            command, probes = ENTRY_POINTS[args.entry_point](image, root, args.platform)
            check(command, probes, args.timeout)
        except SmokeFailure as failure:
            print(f"smoke check failed for {args.entry_point}: {failure}", file=sys.stderr)
            return 1
    print(f"smoke check passed for {args.entry_point}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
