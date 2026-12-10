"""Seal and open the inner package: the unseal share, sealed to the approval service's key.

Library HPKE (RFC 9180, base mode): DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, AES-256-GCM, the
`info` below and no associated data. A package is `enc` (32 bytes), then the ciphertext and
tag. Base mode doesn't authenticate the sender. A failure raises `InnerError` with a fixed text.
"""

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.hpke import AEAD, KDF, KEM, Suite

INFO = b"dmf-unseal-inner-v1"
KEY_BYTES = 32
_SUITE = Suite(KEM.X25519, KDF.HKDF_SHA256, AEAD.AES_256_GCM)


class InnerError(ValueError):
    """A key or a package that can't be used."""


def public_of(private: bytes) -> bytes:
    """The 32-byte public key of a 32-byte private key."""
    try:
        return X25519PrivateKey.from_private_bytes(private).public_key().public_bytes_raw()
    except ValueError:
        raise InnerError("the service key isn't a usable private key") from None


def seal_inner(public: bytes, share: bytes) -> bytes:
    try:
        return _SUITE.encrypt(share, X25519PublicKey.from_public_bytes(public), INFO)
    except ValueError:
        raise InnerError("the package couldn't be sealed") from None


def open_inner(private: bytes, package: bytes) -> bytes:
    try:
        return _SUITE.decrypt(package, X25519PrivateKey.from_private_bytes(private), INFO)
    except (InvalidTag, ValueError):
        raise InnerError("the package couldn't be opened") from None
