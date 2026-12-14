"""A test authenticator: signed assertions, unsigned attestation objects and client data.

This code builds fixtures and never ships. The expected values come from the build plan
(its message and challenge vectors) and from a Node script that hashed the register and
remove messages. A test never reads an expected byte from the verifier.
"""

from __future__ import annotations

import hashlib
import json
import struct
from base64 import urlsafe_b64encode

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from dmf_init.approval.webauthn_types import (
    AssertionResponse,
    Ceremony,
    PendingCredential,
    RegistrationResponse,
    Registry,
    RegistryEntry,
)

ORIGIN = "https://approve.dmf.example.com"
RP_ID = "approve.dmf.example.com"
SESSION = "AAECAwQFBgcICQoLDA0ODw"
EPOCH = "EBESExQVFhcYGRobHB0eHw"
NONCE = "QEFCQ0RFRkdISUpLTE1OTw"
NOW = 1789999000
CRED_ID = bytes(range(0x40, 0x50))
APPROVER_ID = bytes(range(0x80, 0x90))
PK = bytes.fromhex("b1f1b840de7a3241b02748cf9b05b74dc8c5e8451298738817bd76aa8ebe8c2b")
BIND_RECIPIENT = "AVILn9ctxppmqBJLuRJlmcpAw-ZdqBm70cYWWuu8vW8"

KEY = ec.derive_private_key(0x0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF,
                            ec.SECP256R1())
NUMBERS = KEY.public_key().public_numbers()
X, Y = NUMBERS.x.to_bytes(32, "big"), NUMBERS.y.to_bytes(32, "big")
POINT = b"\x04" + X + Y

# Each message and its SHA-256 challenge. Approve, bind and enroll-approve are the plan's
# vectors. Register and remove-approve were hashed by a Node script.
_COMMON = (b'"epoch":"EBESExQVFhcYGRobHB0eHw","expires_at":1790000000,'
           b'"nonce":"QEFCQ0RFRkdISUpLTE1OTw","policy_sha256":"%s","purpose":"%s",')
_ZERO = b"0" * 64
_TAIL = b'"rp_id":"approve.dmf.example.com","session":"AAECAwQFBgcICQoLDA0ODw","v":1}'


def _message(entry: bytes, policy: bytes, purpose: bytes, rest: bytes) -> bytes:
    return b'{"entry":"%s",' % entry + _COMMON % (policy, purpose) + rest + _TAIL


def _bound(entry: bytes, digest: bytes) -> bytes:
    rest = (b'"recipient":"%s","registry_version":3,"request_digest":"%s",'
            % (BIND_RECIPIENT.encode(), digest))
    return _message(entry, _ZERO, entry, rest)


MESSAGES = {
    "approve": (
        b'{"entry":"ops-admin-password-rotation","epoch":"EBESExQVFhcYGRobHB0eHw",'
        b'"expires_at":1790000000,"nonce":"QEFCQ0RFRkdISUpLTE1OTw",'
        b'"policy_sha256":"2e08fe196b5610e6cc585c171e375395478243551b2be2bdf393d92a86b0a5d7",'
        b'"purpose":"approve","recipient":"ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8",'
        b'"registry_version":3,'
        b'"request_digest":"0c7646cd3862b7a8707a759db02dc3d5e003b5579de0ecaa092f8818197f7d3e",'
        + _TAIL,
        "653d2b43716d4586a54da322b2e709d33e8940d6388f163d13cd02e477da1a63"),
    "register": (
        _message(b"register", _ZERO, b"register",
                 b'"recipient":"","registry_version":0,"request_digest":"4f2140ee499ca9b03d7d'
                 b'7914cb59524d57682bd09c8dc568780b68b4cdd87f3a",'),
        "b01f5abee494a2124a81b00fba2290eb431c2a387f3cd2f03455ba4eb132618c"),
    "bind": (
        _bound(b"bind", b"3da40cdeda2a775e166b859feef65a79c29916685a883feb0a367a1d34d4d070"),
        "b1dad9a5b19bc72af7002c9bc64c10beda6882f3a405b4dc31f1c1d0ffcdf88c"),
    "enroll-approve": (
        _bound(b"enroll-approve",
               b"a23a920e2853a8a7eadd53034a739856faa443a63070e0d75c0a2595d2f62ff3"),
        "488c3068f2a7021623f8772ff1b43629d9d8b7b20cd858217d5777c323e8524c"),
    "remove-approve": (
        _message(b"remove-approve", _ZERO, b"remove-approve",
                 b'"recipient":"","registry_version":3,"request_digest":"9363fea39c87c3086c84'
                 b'317aea57de98c8bdb7e67555065307eeb94df4869d9d",'),
        "939c24d2217e5e8a111b87959b87ba3463dcc5ce0d91c56a23f732a29d443cde"),
}


def b64url(raw: bytes) -> str:
    return urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def non_canonical(text: str) -> str:
    """Flip a spare bit of the last character: the same bytes, another spelling."""
    return text[:-1] + _ALPHABET[_ALPHABET.index(text[-1]) ^ 1]


# ---- CBOR, written here so that the verifier's reader isn't its own test ----

def head(major: int, value: int) -> bytes:
    if value < 24:
        return bytes([major << 5 | value])
    size, code = (1, 24) if value < 256 else (2, 25) if value < 65536 else (4, 26)
    return bytes([major << 5 | code]) + value.to_bytes(size, "big")


def cint(value: int) -> bytes:
    return head(0, value) if value >= 0 else head(1, -1 - value)


def cbytes(raw: bytes) -> bytes:
    return head(2, len(raw)) + raw


def ctext(text: str) -> bytes:
    return head(3, len(text.encode())) + text.encode()


def cmap(*pairs: tuple[bytes, bytes]) -> bytes:
    return head(5, len(pairs)) + b"".join(key + value for key, value in pairs)


def cose_key(extra=(), **changes) -> bytes:
    """An ES256 key. A change replaces `kty`, `alg`, `crv`, `x` or `y`."""
    key = {"kty": 2, "alg": -7, "crv": 1, "x": X, "y": Y, **changes}
    return cmap((cint(1), cint(key["kty"])), (cint(3), cint(key["alg"])),
                (cint(-1), cint(key["crv"])), (cint(-2), cbytes(key["x"])),
                (cint(-3), cbytes(key["y"])), *extra)


# ---- authenticator data, attestation, client data and signatures ----

def header(flags: int, counter: int, rp_id: str = RP_ID) -> bytes:
    return hashlib.sha256(rp_id.encode()).digest() + bytes([flags]) + struct.pack(">I", counter)


def registration_data(**changes) -> bytes:
    """Registration authenticator data. A change replaces a part, named as in the format."""
    part = {"flags": 0x45, "counter": 0, "cred_id": CRED_ID, "key": cose_key(),
            "extension": b"", "rp_id": RP_ID, **changes}
    return (header(part["flags"], part["counter"], part["rp_id"]) + bytes(16)
            + struct.pack(">H", len(part["cred_id"])) + part["cred_id"] + part["key"]
            + part["extension"])


def attestation(auth_data: bytes, fmt="none", statement=None) -> bytes:
    statement = cmap() if statement is None else statement
    return cmap((ctext("fmt"), ctext(fmt)), (ctext("attStmt"), statement),
                (ctext("authData"), cbytes(auth_data)))


ABSENT = object()


def client_data(kind: str, purpose: str, **changes) -> bytes:
    """Client data JSON for a purpose's challenge. A change of `ABSENT` drops the field."""
    data = {"type": kind, "challenge": b64url(bytes.fromhex(MESSAGES[purpose][1])),
            "origin": ORIGIN, "crossOrigin": False}
    data.update(changes)
    return json.dumps({k: v for k, v in data.items() if v is not ABSENT}).encode()


def sign(auth_data: bytes, client_json: bytes) -> bytes:
    signed = auth_data + hashlib.sha256(client_json).digest()
    return KEY.sign(signed, ec.ECDSA(hashes.SHA256()))


def registration(purpose="register", client_json=None, **changes) -> RegistrationResponse:
    data = registration_data(**changes)
    client_json = client_data("webauthn.create", purpose) if client_json is None else client_json
    return RegistrationResponse(CRED_ID, client_json, attestation(data))


def assertion(purpose: str, client_json=None, data=None, **changes) -> AssertionResponse:
    """A signed assertion. Changes replace `flags`, `counter`, `raw_id` or `signature`."""
    part = {"flags": 0x05, "counter": 1, "raw_id": APPROVER_ID, "signature": None, **changes}
    data = header(part["flags"], part["counter"]) if data is None else data
    client_json = client_data("webauthn.get", purpose) if client_json is None else client_json
    signature = sign(data, client_json) if part["signature"] is None else part["signature"]
    return AssertionResponse(part["raw_id"], client_json, data, signature)


# ---- the service's side of a ceremony ----

def fields_of(purpose: str) -> dict:
    return json.loads(MESSAGES[purpose][0])


def _entry(credential_id: bytes, counter: int = 0) -> RegistryEntry:
    return RegistryEntry(credential_id, POINT, counter)


def ceremony(purpose: str, **changes) -> Ceremony:
    """A valid ceremony for a purpose. Keyword arguments replace its parts."""
    enrolling = purpose in ("register", "bind")
    registered = {APPROVER_ID: _entry(APPROVER_ID)}
    if purpose == "remove-approve":
        registered[CRED_ID] = _entry(CRED_ID)
    pending = None
    if purpose in ("bind", "enroll-approve"):
        bound = purpose == "enroll-approve"
        pending = PendingCredential(
            SESSION, CRED_ID, POINT, 0, 3, PK,
            BIND_RECIPIENT if bound else None, 3 if bound else None)
    values = {
        "fields": fields_of(purpose), "origin": ORIGIN, "rp_id": RP_ID, "now": NOW,
        "epoch": EPOCH, "state": "open" if enrolling else "pending",
        "registry": Registry(0 if purpose == "register" else 3,
                             {} if purpose == "register" else registered),
        "options": frozenset({APPROVER_ID}), "pending": pending,
        "removing": CRED_ID if purpose == "remove-approve" else None,
    }
    values.update(changes)
    return Ceremony(**values)
