"""The approve flow: create a session, `begin` it, `finish` it with an assertion.

The rules:
- The console asks for a session over the internal address only, and the page shows the
  consequence from the service's own catalogue.
- The service builds every message field itself, and the verifier recomputes the message at
  `finish`. A value from the client is only compared.
- An `approve` message names a catalogue entry, its policy digest, the registry version at
  `begin` and a non-empty recipient (the executor's key digest).
- Each call succeeds at most once in a session.

This module keeps no registry and no counter. The registry is read from the state module,
the session lifetime comes from the session table, and every check of the assertion is
the verifier's. A refusal raises `FlowRefused` with a short code that goes to the
failed-attempt counter. The code never carries a session ID or a value of the client's.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .catalogue import CatalogueError, Entry, resolve_parameters
from .session_message import SessionMessageRefused, challenge, encode, request_digest
from .sessions import SessionTable
from .state import ApprovalState
from .webauthn_cbor import Refusal
from .webauthn_types import AssertionResponse, Ceremony, Registry, RegistryEntry
from .webauthn_verify import verify_assertion

# The executor's key digest for a session (`recipient` of an `approve` message). Slice E
# supplies the real one. A running service in slice D has none, so no operation session starts.
Executor = Callable[[str], str]


class FlowRefused(Exception):
    """A call that fails. `code` is a short fixed word and holds nothing from the client."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class BadRequest(Exception):
    """The console's request names no catalogue entry, or its parameters don't fit."""


class ExecutorUnavailable(Exception):
    """No executor can run an operation yet (slice D), so no operation session starts."""


@dataclass
class Flow:
    entry: Entry
    params: Mapping[str, int]
    recipient: str
    state: str = "new"  # new, then pending (begin passed), then asserted (finish passed)
    fields: dict[str, Any] = field(default_factory=dict)
    options: frozenset[bytes] = frozenset()


def short_code(session_id: str) -> str:
    """The code such as `4F7-K2Q` that the console and the page show to be compared."""
    letters = base64.b32encode(hashlib.sha256(session_id.encode()).digest())[:6].decode()
    return f"{letters[:3]}-{letters[3:]}"


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def unb64url(value: object, code: str = "encoding") -> bytes:
    """Decode unpadded base64url and accept only text that encodes back to itself."""
    if not isinstance(value, str) or not value.isascii():
        raise FlowRefused(code)
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except ValueError:
        raise FlowRefused(code) from None
    if b64url(raw) != value:
        raise FlowRefused(code)
    return raw


def registry_view(raw: Mapping[str, Any]) -> tuple[Registry, dict[bytes, str]]:
    """The verifier's view of the state module's registry, and each credential's stored copy.

    A credential holds `id` and `public_key` in base64url, a `counter` and its `copy`.
    """
    entries: dict[bytes, RegistryEntry] = {}
    copies: dict[bytes, str] = {}
    try:
        for credential in raw["credentials"]:
            raw_id = unb64url(credential["id"], "registry")
            key = unb64url(credential["public_key"], "registry")
            entries[raw_id] = RegistryEntry(raw_id, key, int(credential.get("counter", 0)))
            if isinstance(credential.get("copy"), str) and credential["copy"]:
                copies[raw_id] = credential["copy"]
    except (KeyError, TypeError, ValueError):
        raise FlowRefused("registry") from None
    return Registry(raw["version"], entries), copies


def parse_assertion(response: object) -> AssertionResponse:
    names = ("raw_id", "client_data_json", "authenticator_data", "signature")
    if not isinstance(response, dict) or set(response) != set(names):
        raise FlowRefused("response")
    values = [unb64url(response[name]) for name in names]
    return AssertionResponse(*values)


def message_fields(site: Site, epoch: str, session: Any, recipient: str,
                   registry_version: int, **entry: Any) -> dict[str, Any]:
    """The twelve message fields: the entry's own four (`purpose`, `entry`, `policy_sha256` and
    `request_digest`) from `entry`, the rest from the service's state. The order is the one the
    page has always received."""
    return {"v": 1, "purpose": entry["purpose"], "session": session.id, "epoch": epoch,
            "entry": entry["entry"], "policy_sha256": entry["policy_sha256"],
            "request_digest": entry["request_digest"], "rp_id": site.rp_id,
            "registry_version": registry_version, "recipient": recipient,
            "nonce": b64url(site.random(16)), "expires_at": int(session.expires_at)}


def verified_copy(state: ApprovalState, site: Site, epoch: str, flow: Any,
                  assertion: AssertionResponse) -> tuple[bytes, str | None]:
    """Verify the assertion for a flow in `pending`. Return the passkey's ID and its copy, or
    None for the copy if it has none. Raises FlowRefused with the verifier's code."""
    registry, copies = registry_view(state.registry())
    ctx = Ceremony(fields=flow.fields, origin=site.origin, rp_id=site.rp_id,
                   now=int(site.clock()), epoch=epoch, state=flow.state,
                   registry=registry, options=flow.options)
    try:
        verified = verify_assertion(ctx, assertion)
    except Refusal as refusal:
        raise FlowRefused(refusal.code) from None
    return verified.credential_id, copies.get(verified.credential_id)


@dataclass(frozen=True)
class Site:
    """What the flow knows about where it runs: the page's name and origin, and its sources."""

    rp_id: str
    origin: str  # with the port if it isn't 443
    clock: Callable[[], float]
    random: Callable[[int], bytes] = secrets.token_bytes


class ApproveFlow:
    def __init__(
        self,
        state: ApprovalState,
        table: SessionTable,
        catalogue: tuple[Entry, ...],
        site: Site,
        executor: Executor | None = None,
    ) -> None:
        self._state, self._table, self._site, self._executor = state, table, site, executor
        self._entries = {entry.name: entry for entry in catalogue}
        self._epoch = b64url(site.random(16))  # a session of an earlier start has another epoch
        self._flows: dict[str, Flow] = {}
        self._lock = threading.Lock()  # each call of a session runs one at a time

    def create(self, name: object, values: object) -> dict[str, Any]:
        """Start an approval session for the console. Raises BadRequest or ExecutorUnavailable.

        The request is checked first, so a request with free text, an unknown field or an
        out-of-bounds parameter is `BadRequest` whether or not an executor exists.
        """
        entry = self._entries.get(name) if isinstance(name, str) else None
        try:
            if entry is None:
                raise BadRequest("the entry isn't in the catalogue")
            params = resolve_parameters(entry, values if isinstance(values, dict) else None)
        except CatalogueError as exc:
            raise BadRequest(str(exc)) from None
        if self._executor is None:
            raise ExecutorUnavailable
        session = self._table.create_session(self._state.registry()["version"])
        recipient = self._executor(session.id)
        if not recipient:  # G11: an `approve` message never has an empty recipient (case 12)
            self._table.end_session(session.id)
            raise ExecutorUnavailable
        with self._lock:
            self._flows = {i: f for i, f in self._flows.items() if self._table.session(i)}
            self._flows[session.id] = Flow(entry, params, recipient)
        return {"session": session.id, "code": short_code(session.id),
                "expires_at": int(session.expires_at)}

    def begin(self, session_id: str) -> dict[str, Any]:
        """Return what the page shows and signs. Succeeds once in a session."""
        with self._lock:
            session, flow = self._live(session_id)
            if flow.state != "new":
                raise FlowRefused("state")
            registry, _ = registry_view(self._state.registry())
            if not registry.entries or registry.version != session.registry_version:
                raise FlowRefused("registry")
            fields = message_fields(
                self._site, self._epoch, session, flow.recipient, registry.version,
                purpose="approve", entry=flow.entry.name, policy_sha256=flow.entry.policy_sha256,
                request_digest=request_digest(flow.entry.name, flow.params))
            try:
                digest = challenge(encode(fields))
            except SessionMessageRefused:
                raise FlowRefused("message") from None
            flow.state, flow.fields = "pending", fields
            flow.options = frozenset(registry.entries)
            return {"consequence": flow.entry.consequence, "code": short_code(session_id),
                    "message": fields, "challenge": b64url(digest),
                    "options": sorted(b64url(i) for i in flow.options)}

    def finish(self, session_id: str, response: object) -> dict[str, str]:
        """Verify the assertion and release the credential's copy. Succeeds once in a session."""
        assertion = parse_assertion(response)
        with self._lock:
            _, flow = self._live(session_id)
            _, copy = verified_copy(self._state, self._site, self._epoch, flow, assertion)
            if copy is None:  # a registered credential with no stored copy (case 7)
                self._table.end_session(session_id)
                self._flows.pop(session_id, None)
                raise FlowRefused("no-copy")
            flow.state = "asserted"
            return {"copy": copy}

    def _live(self, session_id: str) -> tuple[Any, Flow]:
        session = self._table.session(session_id)
        flow = self._flows.get(session_id)
        if session is None or flow is None:
            raise FlowRefused("unknown")
        return session, flow

