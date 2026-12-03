"""Seal a copy (G3) of caller-supplied bytes to the public key of a passkey.

The seal is HPKE base mode (RFC 9180): DHKEM(X25519, HKDF-SHA256), HKDF-SHA256 and AES-256-GCM,
one seal at sequence 0. With the same inputs and the same ephemeral secret, it makes the same
bytes as the page's `hpke.js` `sealCopy`. A copy is 0x01, `enc` (32 bytes), then the ciphertext
and the 16-byte tag. The associated data is 0x01 followed by the credential ID.

A refusal raises `SealError` with a fixed text that holds no input.
"""

import hmac
import secrets

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

COPY_VERSION = 1
# A copy is at most 4096 bytes. It adds the version byte, `enc` and the tag to the plaintext.
MAX_PLAINTEXT = 4096 - (1 + 32 + 16)
INFO = b"dmf-copy-v1"
KEM_SUITE = b"KEM\x00\x20"


class SealError(ValueError):
    """The key or the plaintext can't be sealed."""


def _extract(suite: bytes, salt: bytes, label: bytes, ikm: bytes) -> bytes:
    # An empty salt is 32 zero bytes (RFC 5869).
    return hmac.digest(salt or bytes(32), b"HPKE-v1" + suite + label + ikm, "sha256")


def _expand(suite: bytes, prk: bytes, label: bytes, info: bytes, length: int) -> bytes:
    # One HMAC block, so at most 32 bytes (RFC 5869).
    labeled = length.to_bytes(2, "big") + b"HPKE-v1" + suite + label + info
    return hmac.digest(prk, labeled + b"\x01", "sha256")[:length]


def _kem_secret(dh: bytes, enc: bytes, pk: bytes) -> bytes:
    if hmac.compare_digest(dh, bytes(32)):
        raise SealError("the shared secret is all zero")
    prk = _extract(KEM_SUITE, b"", b"eae_prk", dh)
    return _expand(KEM_SUITE, prk, b"shared_secret", enc + pk, 32)


def _encapsulate(ephemeral: bytes, pk: bytes) -> tuple[bytes, bytes]:
    """`Encap` for an ephemeral secret: the `enc` and the shared secret."""
    secret = X25519PrivateKey.from_private_bytes(ephemeral)
    enc = secret.public_key().public_bytes_raw()
    try:
        dh = secret.exchange(X25519PublicKey.from_public_bytes(pk))
    except ValueError:
        raise SealError("the key is not a usable public key") from None
    return enc, _kem_secret(dh, enc, pk)


def _key_schedule(shared: bytes, info: bytes, aead_id: int = 2, key_length: int = 32):
    """The key and base nonce of base mode. The AEAD is a parameter so RFC 9180 A.1 can run."""
    suite = b"HPKE\x00\x20\x00\x01\x00" + bytes([aead_id])
    context = (b"\x00" + _extract(suite, b"", b"psk_id_hash", b"")
               + _extract(suite, b"", b"info_hash", info))
    secret = _extract(suite, shared, b"secret", b"")
    return (_expand(suite, secret, b"key", context, key_length),
            _expand(suite, secret, b"base_nonce", context, 12))


def _seal(pk: bytes, credential_id: bytes, plaintext: bytes, ephemeral: bytes) -> bytes:
    # `ephemeral` is a parameter so the test vectors can fix it. `seal_copy` draws a fresh one.
    if len(pk) != 32 or not plaintext or len(plaintext) > MAX_PLAINTEXT:
        raise SealError("a copy needs a 32-byte key and a plaintext of 1 to the limit")
    enc, shared = _encapsulate(ephemeral, pk)
    key, nonce = _key_schedule(shared, INFO)
    aad = bytes([COPY_VERSION]) + credential_id
    return bytes([COPY_VERSION]) + enc + AESGCM(key).encrypt(nonce, plaintext, aad)


def seal_copy(pk: bytes, credential_id: bytes, plaintext: bytes) -> bytes:
    """The copy of `plaintext` for the 32-byte public key `pk`, bound to `credential_id`."""
    return _seal(pk, credential_id, plaintext, secrets.token_bytes(32))
