"""The inner package: the library's HPKE seal and open.

The library takes no associated data, and the published HPKE test vectors all use some, so no
published vector runs through the library as it is. The proof is two independent codes that
agree. The code that the published vector checks (the outer seal's key schedule) seals a package
with the inner `info` and empty associated data, and the library opens it.
"""

import os

import pytest
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hpke import AEAD, KDF, KEM, Suite

from dmf_init.approval.copy_seal import _encapsulate, _key_schedule
from dmf_init.approval.inner_seal import INFO, InnerError, open_inner, public_of, seal_inner

# Public test values, not secrets: the CFRG HPKE test vector for DHKEM(X25519, HKDF-SHA256),
# HKDF-SHA256, AES-256-GCM, base mode.
V_INFO = bytes.fromhex("4f6465206f6e2061204772656369616e2055726e")
V_SK_E = bytes.fromhex("179d4b53b6365c45b600c4163b61d95cbc2f4d9e36f1695558dce265ab8bab11")
V_PK_R = bytes.fromhex("430f4b9859665145a6b1ba274024487bd66f03a2dd577d7753c68d7d7d00c00c")
V_ENC = bytes.fromhex("6c93e09869df3402d7bf231bf540fadd35cd56be14f97178f0954db94b7fc256")
V_SHARED = bytes.fromhex("3101c54c3a4f87439eaac080699ed9bbcc726ffe44e860c0424ccb7e3e2ead7b")
V_KEY = bytes.fromhex("f50b0609186798729ed0564b36ef2ef8044f1f9d05636874d1f46c819c7a669f")
V_NONCE = bytes.fromhex("151d9929e2449747889bc923")
V_AAD = bytes.fromhex("436f756e742d30")
V_CT = bytes.fromhex("e5d84cd531cfb583096e7cfa9641bd3079cf3a91cda813c52deb5f512be9931980a41de1"
                     "25a925cdad859d5b7a")
SHARE = os.urandom(32).hex().encode()  # made at run time, never a fixture


def test_the_outer_key_schedule_matches_a_published_vector_for_this_suite():
    enc, shared = _encapsulate(V_SK_E, V_PK_R)
    assert (enc, shared) == (V_ENC, V_SHARED)
    key, nonce = _key_schedule(shared, V_INFO)
    assert (key, nonce) == (V_KEY, V_NONCE)
    assert AESGCM(key).encrypt(nonce, bytes.fromhex(
        "4265617574792069732074727574682c20747275746820626561757479"), V_AAD) == V_CT


def test_the_library_opens_what_the_vector_checked_code_seals_with_the_inner_info():
    private = os.urandom(32)
    enc, shared = _encapsulate(os.urandom(32), public_of(private))
    key, nonce = _key_schedule(shared, INFO)
    package = enc + AESGCM(key).encrypt(nonce, SHARE, b"")
    assert open_inner(private, package) == SHARE


def test_round_trip_and_fresh_packages():
    private = os.urandom(32)
    one, two = seal_inner(public_of(private), SHARE), seal_inner(public_of(private), SHARE)
    assert one != two
    assert len(one) == 32 + len(SHARE) + 16
    assert open_inner(private, one) == open_inner(private, two) == SHARE


def test_a_wrong_key_an_altered_or_cut_package_and_another_info_fail_to_open():
    private = os.urandom(32)
    package = seal_inner(public_of(private), SHARE)
    other_info = Suite(KEM.X25519, KDF.HKDF_SHA256, AEAD.AES_256_GCM).encrypt(
        SHARE, X25519PublicKey.from_public_bytes(public_of(private)), b"another-info")
    for bad in (package[:-1], package[:40], b"", package[:-1] + bytes([package[-1] ^ 1]),
                other_info):
        with pytest.raises(InnerError) as refused:
            open_inner(private, bad)
        assert SHARE.decode() not in str(refused.value)
    with pytest.raises(InnerError):
        open_inner(os.urandom(32), package)
    with pytest.raises(InnerError):
        open_inner(b"short", package)


def test_a_key_of_the_wrong_size_cannot_seal():
    with pytest.raises(InnerError):
        seal_inner(b"short", SHARE)
