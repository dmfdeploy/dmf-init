"""A transport for `BootstrapClient` that calls a listener over HTTP with a token read from a
file on each call. Test code only: the installer reaches the service through the node."""

import json
import urllib.error
import urllib.request
from pathlib import Path


def http_transport(base_url: str, token_file: Path):
    def transport(route: str, body: dict) -> tuple[int, dict | None]:
        token = Path(token_file).read_text().strip()  # read on each call, so rotation just works
        request = urllib.request.Request(
            base_url.rstrip("/") + route, data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:  # its body stays unread
            return error.code, None
        except (OSError, ValueError):
            return 0, None
    return transport
