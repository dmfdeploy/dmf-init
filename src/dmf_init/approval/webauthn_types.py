"""The values that the verifier takes and returns. It keeps no state of its own."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class RegistryEntry:
    credential_id: bytes
    public_key: bytes  # 65 bytes, an uncompressed P-256 point
    counter: int  # the last signature counter the credential reported


@dataclass(frozen=True)
class Registry:
    version: int
    entries: Mapping[bytes, RegistryEntry]


@dataclass(frozen=True)
class PendingCredential:
    """A credential from a registration that isn't in the registry. It can pass `bind` only."""

    session: str  # the session whose registration created it
    credential_id: bytes
    public_key: bytes
    counter: int
    registry_version: int  # the version of that registration's message
    pk: bytes | None = None  # the key `bind` binds, stored once at `begin`
    bind_recipient: str | None = None  # set when its `bind` assertion verifies
    bind_version: int | None = None
    label: str | None = None  # the device's name, set with the accepted registration (case 52)


@dataclass(frozen=True)
class Ceremony:
    """What the service knows when a ceremony finishes.

    `fields` are the twelve message fields that the service built from its own state at
    `begin`. The verifier encodes them again and never reads a message from the client.
    """

    fields: Mapping[str, Any]
    origin: str
    rp_id: str
    now: int
    epoch: str
    state: str
    registry: Registry
    used_nonces: frozenset[str] = frozenset()
    options: frozenset[bytes] = frozenset()  # the credential IDs that `begin` offered
    pending: PendingCredential | None = None
    removing: bytes | None = None  # the credential that `remove-approve` names


@dataclass(frozen=True)
class RegistrationResponse:
    raw_id: bytes
    client_data_json: bytes
    attestation_object: bytes


@dataclass(frozen=True)
class AssertionResponse:
    raw_id: bytes
    client_data_json: bytes
    authenticator_data: bytes
    signature: bytes


@dataclass(frozen=True)
class Verified:
    credential_id: bytes
    counter: int = field(default=0)
