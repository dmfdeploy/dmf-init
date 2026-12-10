"""The audit owner's listener: two routes behind a token review (G5), standard library only."""

from __future__ import annotations

import argparse
import json
import ssl
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..deadline import read_exactly, start_deadline
from .owner import ROUTES, AuditOwner, OwnerInUse

MAX_BODY = 16 * 1024
USERNAME = "system:serviceaccount:dmf-approval:approval-service"
AUDIENCE = "approval-audit-owner"
KUBE_DIR = "/var/run/secrets/kubernetes.io/serviceaccount"

# A review takes the caller's token and the audience to check. It returns the TokenReview's
# `status` object, or raises if the API server gives no answer.
Review = Callable[[str, str], dict]


@dataclass(frozen=True)
class OwnerConfig:
    directory: Path
    host: str = "0.0.0.0"
    port: int = 8080
    username: str = USERNAME
    audience: str = AUDIENCE


def kube_review(api_url: str, token_file: str, ca_file: str) -> Review:
    """Review tokens with the API server, as the owner's own service account.

    The owner's token file is read on every review, so the kubelet's rotation needs no restart.
    """

    def review(token: str, audience: str) -> dict:
        body = {
            "apiVersion": "authentication.k8s.io/v1",
            "kind": "TokenReview",
            "spec": {"token": token, "audiences": [audience]},
        }
        own = Path(token_file).read_text().strip()
        request = urllib.request.Request(
            f"{api_url}/apis/authentication.k8s.io/v1/tokenreviews",
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {own}", "Content-Type": "application/json"},
            method="POST",
        )
        https = api_url.startswith("https")
        context = ssl.create_default_context(cafile=ca_file) if https else None
        with urllib.request.urlopen(request, timeout=10, context=context) as response:
            return json.load(response)["status"]

    return review


def denied_status(authorization: str, review: Review, username: str, audience: str) -> int | None:
    """Review a bearer token (G5). Return 401 or 503 for a call to refuse, else None.

    The call passes only when the review says `authenticated` is true, `audiences` is a list
    that holds `audience`, and `user.username` is exactly `username`. A review that gives no
    answer is 503, an unknown outcome and not a refusal. Nothing is cached.
    """
    scheme, _, token = authorization.partition(" ")
    if scheme != "Bearer" or not token:
        return 401
    try:
        status = review(token, audience)
    except Exception:
        return 503
    user = status.get("user") if isinstance(status, dict) else None
    audiences = status.get("audiences") if isinstance(status, dict) else None
    ok = isinstance(user, dict) and user.get("username") == username
    ok = ok and status.get("authenticated") is True
    ok = ok and isinstance(audiences, list) and audience in audiences
    return None if ok else 401


class Handler(BaseHTTPRequestHandler):
    server: OwnerServer
    timeout = 10  # seconds a client may stall on a read

    def setup(self) -> None:
        super().setup()
        self._deadline = start_deadline(self.connection)

    def finish(self) -> None:
        self._deadline.cancel()
        super().finish()

    def __getattr__(self, name: str):
        if name.startswith("do_"):  # every method other than POST: 404, and the body stays unread
            return lambda: self._reply(404, {"error": "not found"})
        raise AttributeError(name)

    def do_POST(self) -> None:
        if self.path not in ROUTES:
            return self._reply(404, {"error": "not found"})
        denied = self._denied()
        if denied:
            return self._reply(denied, {"error": "unauthorized" if denied == 401 else "no review"})
        try:
            answer = self.server.owner.append(self.path, self._body())
        except Exception:
            return self._reply(500, {"result": "unknown"})  # an unknown outcome, never `refused`
        self._reply(200, answer)

    def _denied(self) -> int | None:
        """Return 401 or 503 if the call isn't the allowed service account's, else None."""
        config = self.server.config
        return denied_status(
            self.headers.get("Authorization", ""),
            self.server.review,
            config.username,
            config.audience,
        )

    def _body(self) -> object:
        """Return the parsed body, or None for one that fails: too long, or not JSON."""
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) > MAX_BODY:
            return None
        raw = read_exactly(self.connection, self.rfile, int(length))
        try:
            return None if raw is None else json.loads(raw)
        except ValueError:
            return None

    def _reply(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class OwnerServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, config: OwnerConfig, review: Review, owner: AuditOwner) -> None:
        super().__init__((config.host, config.port), Handler)
        self.config, self.review, self.owner = config, review, owner


def make_server(config: OwnerConfig, review: Review, owner: AuditOwner | None = None):
    """Take the directory's lock and bind the listener. Raises OwnerInUse for a second owner."""
    owner = owner or AuditOwner(config.directory)
    try:
        return OwnerServer(config, review, owner)
    except BaseException:
        owner.close()
        raise


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Write the approval audit record.")
    parser.add_argument("--directory", default="/var/lib/dmf-audit", type=Path)
    parser.add_argument("--host", default=OwnerConfig.host)
    parser.add_argument("--port", default=OwnerConfig.port, type=int)
    parser.add_argument("--username", default=USERNAME)
    parser.add_argument("--audience", default=AUDIENCE)
    parser.add_argument("--api-url", default="https://kubernetes.default.svc")
    parser.add_argument("--token-file", default=f"{KUBE_DIR}/token")
    parser.add_argument("--ca-file", default=f"{KUBE_DIR}/ca.crt")
    args = parser.parse_args(argv)
    config = OwnerConfig(args.directory, args.host, args.port, args.username, args.audience)
    try:
        server = make_server(config, kube_review(args.api_url, args.token_file, args.ca_file))
    except OwnerInUse as exc:
        raise SystemExit(f"refusing to start: {exc}") from exc
    print(f"listening on {server.server_address[0]}:{server.server_address[1]}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
