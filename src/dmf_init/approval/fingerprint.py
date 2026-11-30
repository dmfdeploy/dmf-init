"""The fingerprint that the administrator compares on two devices, from the build plan's G9.

The input is these bytes in this order, with nothing between them: the credential ID's length
as two bytes (big-endian), the credential ID, the credential's public key as an uncompressed
P-256 point (65 bytes), and the 16 bytes that the 22-character session ID decodes to. The
fingerprint is the first 10 bytes of the SHA-256 of that input (decision 110). Its text is the
RFC 4648 base32 of those bytes, 16 characters with no padding, in four groups of four.

At a first enrollment the session ID is the bootstrap record's. At a later enrollment it is
the enrollment session's ID ("Copy design (G3)", decision 109). The service uses this rule to
check a first enrollment's confirmation, and presents the same inputs at a later one.
"""

from __future__ import annotations

import base64
import hashlib

POINT_BYTES = 65
SESSION_BYTES = 16
FINGERPRINT_BYTES = 10


def session_bytes(session_id: str) -> bytes:
    """The 16 bytes of a 22-character base64url session ID."""
    raw = base64.urlsafe_b64decode(session_id + "=" * (-len(session_id) % 4))
    if len(session_id) != 22 or len(raw) != SESSION_BYTES:
        raise ValueError("a session ID is 22 base64url characters")
    return raw


def fingerprint_input(credential_id: bytes, public_key: bytes, session_id: str) -> bytes:
    if len(public_key) != POINT_BYTES or public_key[0] != 4:
        raise ValueError("the public key is an uncompressed P-256 point of 65 bytes")
    return (len(credential_id).to_bytes(2, "big") + credential_id + public_key
            + session_bytes(session_id))


def fingerprint(credential_id: bytes, public_key: bytes, session_id: str) -> str:
    """The text the page and dmf-init show, such as `P24O MYH5 FW4E RT4P`."""
    digest = hashlib.sha256(fingerprint_input(credential_id, public_key, session_id)).digest()
    text = base64.b32encode(digest[:FINGERPRINT_BYTES]).decode("ascii")
    return " ".join(text[i : i + 4] for i in range(0, len(text), 4))
