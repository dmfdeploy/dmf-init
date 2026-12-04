"""Shims and a service for running the node program on this machine. Test code only."""

import os
import stat
import subprocess
from pathlib import Path

from enroll_support import Enroller

FAKE_TOKEN = "TOKEN-SECRET-FAKE-7"

SHIMS = {
    "sudo": 'if [ "$1" = "-n" ]; then shift; fi\nexec "$@"\n',
    "timeout": 'shift\nexec "$@"\n',
    "kubectl": """echo "$@" >> "$SHIM_LOG"
case "$3" in
  create) [ -n "$FAIL_CREATE" ] && exit 1; echo "$SHIM_TOKEN" ;;
  get) [ -n "$FAIL_GET" ] && exit 1; echo 9200 ;;
  port-forward) [ -n "$FAIL_FORWARD" ] && exit 1
    echo "Forwarding from 127.0.0.1:$SHIM_PORT -> 9200"; exec sleep 60 ;;
esac
""",
}


class TokenEnroller(Enroller):
    """The service, accepting `FAKE_TOKEN` as the installer's token and keeping what it was sent."""

    def __init__(self, tmp_path, **options) -> None:
        self.tokens: list[str] = []
        super().__init__(tmp_path, **options)

    def review(self, token: str, audience: str) -> dict:
        self.tokens.append(token)
        return super().review("installer" if token == FAKE_TOKEN else token, audience)


def shim_folder(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in SHIMS.items():
        shim = folder / name
        shim.write_text("#!/bin/sh\n" + text)
        shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
    return folder


def run_program(program: str, request: str, folder: Path, port: int, **env: str):
    """Run the program text with `python3 -c`, the request on standard input and the shims first
    on `PATH`. `env` adds variables, such as `FAIL_GET=1`."""
    environ = {**os.environ, "PATH": f"{folder}:{os.environ['PATH']}", "SHIM_PORT": str(port),
               "SHIM_LOG": str(folder / "kubectl.log"), "SHIM_TOKEN": FAKE_TOKEN, **env}
    return subprocess.run(["python3", "-c", program], input=request, capture_output=True,
                          text=True, env=environ, timeout=60, check=False)
