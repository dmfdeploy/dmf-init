"""Authenticator data: the header, the attested credential data and the extension bytes.

Rules come from the build plan's "Registration and PRF evidence" (G6). The header is 37
bytes: the RP ID hash, the flags and the signature counter. A registration adds the attested
credential data (the AAGUID, which is ignored, the credential ID and the COSE key). Either
ceremony may end with extension data, which the parser steps over and never reads.
"""

from __future__ import annotations

from dataclasses import dataclass

from cryptography.hazmat.primitives.asymmetric import ec

from .webauthn_cbor import Reader, Refusal, read_cose_key, skip_extension_map

UP, UV, BE, BS, AT, ED = 0x01, 0x04, 0x08, 0x10, 0x40, 0x80
RESERVED = 0x02 | 0x20
HEADER_BYTES = 37
AAGUID_BYTES = 16
CREDENTIAL_ID_RANGE = range(16, 1024)


@dataclass(frozen=True)
class AuthData:
    rp_id_hash: bytes
    flags: int
    counter: int
    credential_id: bytes = b""
    key_x: bytes = b""
    key_y: bytes = b""


def _header(data: bytes) -> tuple[bytes, int, int, Reader]:
    if len(data) < HEADER_BYTES:
        raise Refusal("auth-data", "the authenticator data is shorter than its 37-byte header")
    flags = data[32]
    if flags & RESERVED:
        raise Refusal("flags", "the authenticator data sets a reserved flag bit")
    if flags & BS and not flags & BE:
        raise Refusal("flags", "the backup-state flag is set without backup eligibility")
    return data[:32], flags, int.from_bytes(data[33:37], "big"), Reader(data, HEADER_BYTES)


def _end(flags: int, reader: Reader) -> None:
    """Accept the end of the data, or one extension map when the flag says so."""
    if flags & ED:
        skip_extension_map(reader)
    else:
        reader.finish("the authenticator data")


def parse_assertion_data(data: bytes) -> AuthData:
    rp_id_hash, flags, counter, reader = _header(data)
    if flags & AT:
        raise Refusal("flags", "an assertion carries attested credential data")
    _end(flags, reader)
    return AuthData(rp_id_hash, flags, counter)


def parse_registration_data(data: bytes) -> AuthData:
    rp_id_hash, flags, counter, reader = _header(data)
    if not flags & AT:
        raise Refusal("flags", "the registration has no attested credential data")
    reader.take(AAGUID_BYTES)
    length = int.from_bytes(reader.take(2), "big")
    if length not in CREDENTIAL_ID_RANGE:
        raise Refusal("credential-id", "the credential ID is not 16 to 1023 bytes")
    credential_id = reader.take(length)
    key_x, key_y = read_cose_key(reader)
    _end(flags, reader)
    return AuthData(rp_id_hash, flags, counter, credential_id, key_x, key_y)


def public_key_point(key_x: bytes, key_y: bytes) -> bytes:
    """Return the 65-byte uncompressed point, or refuse a point that isn't on P-256."""
    point = b"\x04" + key_x + key_y
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)
    except ValueError:
        raise Refusal("cose-key", "the public key is not a point on curve P-256") from None
    return point
