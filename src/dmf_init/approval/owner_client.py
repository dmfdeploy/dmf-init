"""The approval service's client for the audit owner's channel. Meets state.py's `Owner`."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

ROUTES = {"enroll": "/v1/enroll", "remove": "/v1/remove", "unseal": "/v1/unseal"}
# The state module's entries carry `actor` and `role` from its caller. The channel doesn't take
# them: the owner sets `actor` from the token it reviews and writes no `role`. The client drops
# them before it sends.
NOT_SENT = ("event", "actor", "role")
TIMEOUT_SECONDS = 10


class AuditClient:
    def __init__(self, base_url: str, token_file: Path) -> None:
        self._base_url = base_url.rstrip("/")
        self._token_file = Path(token_file)

    def __call__(self, entry: dict) -> dict:
        """Send the entry and return the owner's answer. Raises for an unknown outcome: `401`,
        `503` or any other status, a timeout, or an answer that is neither written nor refused."""
        route = ROUTES[entry["event"]]  # KeyError for an event the owner has no route for
        body = {key: value for key, value in entry.items() if key not in NOT_SENT}
        token = self._token_file.read_text().strip()  # read on each call, so rotation just works
        request = urllib.request.Request(
            self._base_url + route,
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            answer = json.load(response)
        if not isinstance(answer, dict) or answer.get("result") not in ("written", "refused"):
            raise ValueError("the audit owner gave an answer that is neither written nor refused")
        return answer
