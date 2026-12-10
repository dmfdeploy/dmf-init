"""The service's call to the secret store's unseal endpoint.

`unseal` reads the seal status, sends the share once and reads the status again. It checks the
store's certificate against the store's own CA file, follows no redirect, uses no proxy, reads
at most 4 KiB, waits at most 5 seconds and makes one attempt. It logs nothing and keeps no text
from an answer, so no error holds the share. The result is one word: `unsealed`,
`already-unsealed` (nothing sent), `sealed` (still sealed after the call), `refused` (the store
needs more than one share; nothing sent) or `unknown` (a status is missing, or the send got no
answer and the store is still sealed). After `unknown` the caller doesn't retry.
"""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request

MAX_ANSWER = 4096
TIMEOUT_SECONDS = 5
STATUS, UNSEAL = "/v1/sys/seal-status", "/v1/sys/unseal"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class StoreClient:
    def __init__(self, base_url: str, ca_file: str) -> None:
        self._base_url = base_url.rstrip("/")
        context = ssl.create_default_context(cafile=ca_file)
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context),
            _NoRedirect)

    def _call(self, path: str, body: dict | None = None) -> dict:
        request = urllib.request.Request(
            self._base_url + path, method="GET" if body is None else "PUT",
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"})
        with self._opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            data = response.read(MAX_ANSWER + 1)
        if len(data) > MAX_ANSWER:
            raise ValueError("the answer is too long")
        return json.loads(data) if data else {}

    def unseal(self, share_hex: str) -> str:
        before = self._status()
        if before is None:
            return "unknown"
        if before["t"] != 1:
            return "refused"
        if before["sealed"] is False:
            return "already-unsealed"
        try:
            self._call(UNSEAL, {"key": share_hex})
            answered = True
        except urllib.error.HTTPError:
            answered = True  # the store answered, with an error
        except Exception:
            answered = False
        after = self._status()
        if after is None or (after["sealed"] and not answered):
            return "unknown"
        return "sealed" if after["sealed"] else "unsealed"

    def _status(self) -> dict | None:
        try:
            status = self._call(STATUS)
        except Exception:
            return None
        ok = isinstance(status, dict) and type(status.get("sealed")) is bool
        return status if ok and type(status.get("t")) is int else None
