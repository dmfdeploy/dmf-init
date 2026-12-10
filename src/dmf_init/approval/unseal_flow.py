"""The unseal flow: an admin's tap lets the service open the store with the share it keeps.

A session goes `new`, `pending`, `asserted` (an enrolled passkey signed) and `used` (the package
arrived). The page forwards an inner package that only the service's key opens. In one asserted
session, in order:

1. Under the lock, `asserted` becomes `used`, so a second submit finds `used`.
2. The package's form is checked. A bad package has used the session up.
3. The audit owner writes the record. Any answer but `written`, including none, ends the flow:
   nothing is opened, nothing is sent, nothing is retried ("no record, no action").
4. The service opens the package with its key and calls the store once.

An entry means an unseal was approved and attempted, not that the open or the call happened.
It holds the passkey's ID (proven) and the console user's name (claimed, never proven), and
never the share, the key, the package or the session. A restart ends all sessions.
"""

from __future__ import annotations

import re
import secrets
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from ..audit.owner import valid_subject
from .approve_flow import (
    BadRequest,
    ExecutorUnavailable,
    FlowRefused,
    Site,
    b64url,
    parse_assertion,
    registry_view,
    short_code,
    unb64url,
)
from .inner_seal import InnerError, open_inner, public_of
from .session_message import SessionMessageRefused, challenge, encode, request_digest
from .sessions import SessionTable
from .state import ApprovalState, Owner
from .webauthn_cbor import Refusal
from .webauthn_purpose import ZERO_POLICY, key_digest
from .webauthn_types import Ceremony
from .webauthn_verify import verify_assertion

MAX_PACKAGE_CHARS = 400
MIN_PACKAGE_BYTES = 32 + 16
SHARE = re.compile(rb"[0-9a-f]{2,256}")


class Store(Protocol):
    def unseal(self, share_hex: str) -> str: ...


@dataclass(frozen=True)
class UnsealSetup:
    """What the flow needs beyond the approval flow's: the key's file, the audit owner's
    channel and the store."""

    key_file: Path
    owner: Owner
    store: Store


@dataclass
class _Session:
    subject: str  # the console's user name, unverified
    recipient: str  # the key digest of the service's key
    state: str = "new"
    fields: dict[str, Any] = field(default_factory=dict)
    options: frozenset[bytes] = frozenset()
    credential_id: bytes = b""
    asserted_at: int = 0


class UnsealFlow:
    def __init__(self, state: ApprovalState, table: SessionTable, site: Site,
                 setup: UnsealSetup | None) -> None:
        self._state, self._table, self._site, self._setup = state, table, site, setup
        self._epoch = b64url(site.random(16))
        self._sessions: dict[str, _Session] = {}
        self._lock = threading.Lock()

    def _private(self) -> bytes:
        assert self._setup is not None
        return self._setup.key_file.read_bytes()

    def create(self, subject: object) -> dict[str, Any]:
        """Start an unseal session for the console. Raises BadRequest or ExecutorUnavailable."""
        if not valid_subject(subject):
            raise BadRequest("the subject isn't a console user name")
        if self._setup is None:
            raise ExecutorUnavailable
        try:
            recipient = key_digest(public_of(self._private()))
        except (OSError, InnerError, Refusal):
            raise ExecutorUnavailable from None
        session = self._table.create_session(self._state.registry()["version"])
        with self._lock:
            self._sessions = {i: s for i, s in self._sessions.items() if self._table.session(i)}
            self._sessions[session.id] = _Session(str(subject), recipient)
        return {"session": session.id, "code": short_code(session.id),
                "expires_at": int(session.expires_at)}

    def begin(self, session_id: str) -> dict[str, Any]:
        """Return what the page signs. Succeeds once in a session."""
        with self._lock:
            session, flow = self._live(session_id)
            registry, _ = registry_view(self._state.registry())
            if flow.state != "new" or not registry.entries:
                raise FlowRefused("state")
            if registry.version != session.registry_version:
                raise FlowRefused("registry")
            fields = {
                "v": 1, "purpose": "unseal", "session": session_id, "epoch": self._epoch,
                "entry": "unseal", "policy_sha256": ZERO_POLICY,
                "request_digest": request_digest("unseal", {}), "rp_id": self._site.rp_id,
                "registry_version": registry.version, "recipient": flow.recipient,
                "nonce": b64url(self._site.random(16)), "expires_at": int(session.expires_at),
            }
            try:
                digest = challenge(encode(fields))
            except SessionMessageRefused:
                raise FlowRefused("message") from None
            flow.state, flow.fields, flow.options = "pending", fields, frozenset(registry.entries)
            return {"code": short_code(session_id), "message": fields,
                    "challenge": b64url(digest), "options": sorted(b64url(i) for i in flow.options)}

    def finish(self, session_id: str, response: object) -> dict[str, str]:
        """Verify the assertion and release the passkey's copy. Succeeds once in a session."""
        assertion = parse_assertion(response)
        with self._lock:
            _, flow = self._live(session_id)
            registry, copies = registry_view(self._state.registry())
            ctx = Ceremony(fields=flow.fields, origin=self._site.origin, rp_id=self._site.rp_id,
                           now=int(self._site.clock()), epoch=self._epoch, state=flow.state,
                           registry=registry, options=flow.options)
            try:
                verified = verify_assertion(ctx, assertion)
            except Refusal as refusal:
                raise FlowRefused(refusal.code) from None
            copy = copies.get(verified.credential_id)
            if copy is None:
                self._end(session_id)
                raise FlowRefused("no-copy")
            credential = verified.credential_id
            flow.state, flow.credential_id = "asserted", credential
            flow.asserted_at = int(self._site.clock())
            return {"copy": copy}

    def submit(self, session_id: str, request: dict) -> dict[str, str]:
        """Run the steps in the module's order. Every path ends the session."""
        with self._lock:
            _, flow = self._live(session_id)
            if flow.state != "asserted":
                raise FlowRefused("state")
            flow.state = "used"
        try:
            return {"result": self._unseal(flow, request.get("package"))}
        finally:
            with self._lock:
                self._end(session_id)

    def _unseal(self, flow: _Session, package: object) -> str:
        assert self._setup is not None
        sealed = self._package(package)
        private = self._private()
        if key_digest(public_of(private)) != flow.recipient:
            raise FlowRefused("key")
        entry = {"event": "unseal", "correlation_id": secrets.token_hex(16),
                 "credential_id": b64url(flow.credential_id),
                 "uv": True,  # the verifier refuses an assertion without user verification
                 "asserted_at": flow.asserted_at,
                 "claimed": {"subject": flow.subject, "source": "console"}}
        try:
            written = self._setup.owner(entry).get("result") == "written"
        except Exception:
            written = False
        if not written:
            raise FlowRefused("record")
        try:
            share = open_inner(private, sealed)
        except InnerError:
            raise FlowRefused("open") from None
        if SHARE.fullmatch(share) is None:
            raise FlowRefused("open")
        return self._setup.store.unseal(share.decode("ascii"))

    @staticmethod
    def _package(value: object) -> bytes:
        if not isinstance(value, str) or len(value) > MAX_PACKAGE_CHARS:
            raise FlowRefused("package")
        package = unb64url(value, "package")
        if len(package) < MIN_PACKAGE_BYTES:  # `enc` and the tag: nothing shorter can open
            raise FlowRefused("package")
        return package

    def _end(self, session_id: str) -> None:
        self._table.end_session(session_id)
        self._sessions.pop(session_id, None)

    def _live(self, session_id: str) -> tuple[Any, _Session]:
        session = self._table.session(session_id)
        flow = self._sessions.get(session_id)
        if session is None or flow is None:
            raise FlowRefused("unknown")
        return session, flow
