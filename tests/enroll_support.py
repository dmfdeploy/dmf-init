"""A running approval service for the D7 tests, and the test authenticator's side of enrollment.

The fixture credential and the test authenticator are test code and never ship. Expected values
come from the build plan: its message digests for the credential `40..4f`, G3's `pk`, key digest
and copy, G9's fingerprint vector, and `hashlib` applied by hand.
"""

from __future__ import annotations

import base64
import hashlib
import json
import urllib.error

from approval_service_support import (
    ADMIN,
    CREDENTIAL,
    Harness,
    ok,
)
from approval_state_support import FakeOwner
from webauthn_support import (
    APPROVER_ID,
    CRED_ID,
    ORIGIN,
    PK,
    POINT,
    attestation,
    b64url,
    client_data,
    header,
    registration_data,
    sign,
)

INSTALLER = "system:serviceaccount:dmf-approval:approval-installer"
ENROLL_BEGIN, ENROLL_FINISH, ENROLL_CREDENTIAL = (
    "/v1/enroll/begin", "/v1/enroll/finish", "/v1/enroll/credential")
SECOND_ID = bytes(range(0x90, 0xA0))
THIRD_ID = bytes(range(0xA0, 0xB0))
# G3's copy vector: version byte, `enc`, ciphertext and tag. 74 bytes.
LABEL = "Anna's iPad"
# The enrolled approver and every other fixture entry carry a label and a date, as the service
# writes them.
APPROVER_LABEL, APPROVER_DATE = "Approver", "2020-01-01T00:00:00Z"
APPROVER = CREDENTIAL | {"label": APPROVER_LABEL, "date": APPROVER_DATE}
NAMED_BY_RAW_ID = object()  # `register` names a new passkey by its ID unless the test sends a label
COPY = b64url(bytes.fromhex(
    "01675dd574ed7789310b3d2e7681f3790b466c773b1521fecf36577958371ea52f"
    "a91ae49d1fe676aba0a2cd6f981e29e1462c20cab01323ca5ddcf6790d75efb4"
    "52835f4dfd22522648"))
PK_TEXT = b64url(PK)
BIND_RECIPIENT = "AVILn9ctxppmqBJLuRJlmcpAw-ZdqBm70cYWWuu8vW8"  # G3's digest of `PK`
DIGESTS = {  # request digests of G11 for the credential 40..4f
    "register": "4f2140ee499ca9b03d7d7914cb59524d57682bd09c8dc568780b68b4cdd87f3a",
    "bind": "3da40cdeda2a775e166b859feef65a79c29916685a883feb0a367a1d34d4d070",
    "enroll-approve": "a23a920e2853a8a7eadd53034a739856faa443a63070e0d75c0a2595d2f62ff3",
    "remove-approve": "9363fea39c87c3086c84317aea57de98c8bdb7e67555065307eeb94df4869d9d",
}


def shown(raw_id: bytes, session: str, point: bytes = POINT) -> str:
    """G9's fingerprint, computed here from its rule and not by the service."""
    digest = hashlib.sha256(len(raw_id).to_bytes(2, "big") + raw_id + point
                            + base64.urlsafe_b64decode(session + "==")).digest()[:10]
    text = base64.b32encode(digest).decode()
    return " ".join(text[i : i + 4] for i in range(0, 16, 4))


def credential_record(raw_id: bytes, copy: str = "copy-of-another") -> dict:
    return {"id": b64url(raw_id), "public_key": CREDENTIAL["public_key"], "counter": 0,
            "copy": copy, "label": f"Passkey {raw_id[0]:x}", "date": APPROVER_DATE}


class RaisingOwner(FakeOwner):
    """An owner that fails with a given exception and writes nothing, until `fail` is None."""

    def __init__(self, fail: BaseException | None = None) -> None:
        super().__init__()
        self.fail = fail

    def __call__(self, entry: dict) -> dict:
        if self.fail is not None:
            self.calls.append(entry)
            raise self.fail
        return super().__call__(entry)


def http_error(status: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://owner/v1/enroll", status, "no", {}, None)


def registration_for(begun: dict, raw_id: bytes = CRED_ID) -> dict:
    """The page's answer to `register`: an unsigned attestation of the challenge it was given."""
    data = registration_data(cred_id=raw_id)
    client_json = client_data("webauthn.create", "register", challenge=begun["challenge"])
    return {"raw_id": b64url(raw_id), "client_data_json": b64url(client_json),
            "attestation_object": b64url(attestation(data))}


def assertion_for(begun: dict, raw_id: bytes, flags: int = 0x05, counter: int = 1) -> dict:
    """The test key's assertion of the challenge, as the credential `raw_id`."""
    data = header(flags, counter)
    client_json = json.dumps({"type": "webauthn.get", "challenge": begun["challenge"],
                              "origin": ORIGIN, "crossOrigin": False}).encode()
    return {"raw_id": b64url(raw_id), "client_data_json": b64url(client_json),
            "authenticator_data": b64url(data), "signature": b64url(sign(data, client_json))}


class Enroller(Harness):
    """The service with the installer's identity added, and calls for each enrollment step."""

    def __init__(self, tmp_path, *, owner: FakeOwner | None = None, **options) -> None:
        self._given_owner = owner
        options.setdefault("credential", APPROVER)
        super().__init__(tmp_path, **options)

    def make_owner(self) -> FakeOwner:
        return self._given_owner or FakeOwner()

    def review(self, token: str, audience: str) -> dict:
        if token == "installer":
            self.reviews.append((token, audience))
            return {"authenticated": True, "user": {"username": INSTALLER},
                    "audiences": ["approval-service"]}
        return super().review(token, audience)

    def registry(self) -> dict:
        return self.service.state.registry()

    def enrolled_ids(self) -> list[str]:
        return [c["id"] for c in self.registry()["credentials"]]

    def enroll_entries(self) -> list[dict]:
        return [e for e in self.owner.entries if e["event"] == "enroll"]

    # ---- the console and the installer ----

    def later(self, entry: str = "enroll") -> str:
        """The console starts a later enrollment or a removal."""
        return self.create({"entry": entry})["session"]

    def bootstrap(self) -> dict:
        status, body = self.internal("POST", "/v1/bootstrap", {}, token="installer")
        assert status == 200, body
        return json.loads(body)

    def installer(self, path: str, body: dict) -> tuple[int, dict]:
        status, raw = self.internal("POST", path, body, token="installer")
        return status, json.loads(raw)

    # ---- the page's steps ----

    def offer(self, session: str, step: str, source: str = ADMIN, **extra) -> dict:
        return ok(self.offer_raw(session, step, source, **extra))

    def offer_raw(self, session: str, step: str, source: str = ADMIN, **extra) -> bytes:
        """A `begin`. The register step carries `LABEL` unless the test sends another."""
        if step == "register":
            extra.setdefault("label", LABEL)
        return self.post(ENROLL_BEGIN, {"session": session, "step": step, **extra}, source)

    def finish_raw(self, session: str, step: str, response: dict, source: str = ADMIN,
                   **extra) -> bytes:
        body = {"session": session, "step": step, "response": response, **extra}
        return self.post(ENROLL_FINISH, body, source)

    def register(self, session: str, raw_id: bytes = CRED_ID, label: object = NAMED_BY_RAW_ID,
                 **extra) -> bytes:
        if label is NAMED_BY_RAW_ID:  # two passkeys of one test never share a name
            label = LABEL if raw_id == CRED_ID else f"Passkey {raw_id[0]:x}"
        begun = self.offer(session, "register", label=label, **extra)
        return self.finish_raw(session, "register", registration_for(begun, raw_id),
                               label=label)

    def bind(self, session: str, raw_id: bytes = CRED_ID, pk: bytes = PK) -> bytes:
        begun = self.offer(session, "bind", pk=b64url(pk))
        return self.finish_raw(session, "bind", assertion_for(begun, raw_id))

    def bound(self, session: str, raw_id: bytes = CRED_ID, **extra) -> None:
        """Register and bind a pending credential. Both steps get a `200`."""
        assert ok(self.register(session, raw_id, **extra)) == {"result": "registered"}
        assert ok(self.bind(session, raw_id)) == {"result": "bound"}

    def approve(self, session: str, approver: bytes = APPROVER_ID, copy: str = COPY,
                version: int | None = None, begun: dict | None = None, **extra) -> bytes:
        """Begin `enroll-approve` (unless `begun`), release the approver's copy, post the new one.

        Returns the second request's answer, or the first's when the release is refused.
        """
        begun = begun or self.offer(session, "enroll-approve")
        released = self.release(session, begun, approver)
        if b'"released"' not in released:
            return released
        version = begun["message"]["registry_version"] if version is None else version
        return self.copy_request(session, copy, version, ok(released)["secret"], **extra)

    def release(self, session: str, begun: dict, approver: bytes = APPROVER_ID, **extra) -> bytes:
        """The first request of a later enrollment: the assertion alone."""
        return self.finish_raw(session, "enroll-approve", assertion_for(begun, approver), **extra)

    def copy_request(self, session: str, copy: str, version: int, secret: str, **extra) -> bytes:
        """The second request: the copy, the version it was made at and the one-time secret."""
        return self.post(ENROLL_FINISH, {"session": session, "step": "enroll-approve",
                                         "copy": copy, "registry_version": version,
                                         "secret": secret, **extra})

    def second_request(self, session: str, copy: str = COPY) -> dict:
        """Begin, release and return the second request's body, to send later."""
        begun = self.offer(session, "enroll-approve")
        released = ok(self.release(session, begun))
        assert released["result"] == "released"
        return {"session": session, "step": "enroll-approve", "copy": copy,
                "registry_version": begun["message"]["registry_version"],
                "secret": released["secret"]}

    def listed(self, session: str) -> dict:
        """A removal's listing step: its first `begin`, with no `credential`."""
        return self.offer(session, "remove-approve")

    def begin_removal(self, session: str, removed: str) -> dict:
        """The listing step, then the second `begin` that names the passkey to remove."""
        self.listed(session)
        return self.offer(session, "remove-approve", credential=removed)

    def removal(self, session: str, removed: bytes, approver: bytes) -> bytes:
        begun = self.begin_removal(session, b64url(removed))
        return self.finish_raw(session, "remove-approve", assertion_for(begun, approver))

    def credential_route(self, session: str) -> bytes:
        return self.post(ENROLL_CREDENTIAL, {"session": session})

    def confirm(self, session: str, fingerprint: str, copy: str = COPY, version: int = 0,
                **extra) -> tuple[int, dict]:
        return self.installer("/v1/bootstrap/confirm", {
            "session": session, "fingerprint": fingerprint, "registry_version": version,
            "copy": copy, **extra})

