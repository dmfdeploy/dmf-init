"""The fingerprint of G9, byte for byte, and each variant that G9 names.

The expected values are the literals of "Bootstrap confidentiality (G9)": its `input`, `first10`
and `text`, which `openssl`, coreutils `base32`, Python and Node all reproduce.
"""

import hashlib

import pytest
from webauthn_support import non_canonical

from dmf_init.approval.enrollment import cose_key
from dmf_init.approval.fingerprint import fingerprint, fingerprint_input

CREDENTIAL_ID = bytes(range(0x40, 0x50))
X = bytes.fromhex("6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296")
Y = bytes.fromhex("4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5")
POINT = b"\x04" + X + Y
SESSION = "AAECAwQFBgcICQoLDA0ODw"
COSE = bytes.fromhex(
    "a5010203262001215820" + X.hex() + "225820" + Y.hex())
INPUT = bytes.fromhex(
    "0010404142434445464748494a4b4c4d4e4f04" + X.hex() + Y.hex()
    + "000102030405060708090a0b0c0d0e0f")
FIRST10 = "7eb8e660fd2db848cf8f"
TEXT = "P24O MYH5 FW4E RT4P"


def first10(data: bytes) -> str:
    return hashlib.sha256(data).digest()[:10].hex()


def test_the_input_is_g9s_ninety_nine_bytes():
    assert fingerprint_input(CREDENTIAL_ID, POINT, SESSION) == INPUT
    assert len(INPUT) == 99


def test_the_text_is_g9s_four_groups_of_four():
    assert fingerprint(CREDENTIAL_ID, POINT, SESSION) == TEXT


def test_g9s_literals_are_the_same_vector():
    assert first10(INPUT) == FIRST10  # `hashlib` over the literal input, not the module


def test_the_cose_key_of_the_point_is_g9s():
    assert cose_key(POINT) == COSE


@pytest.mark.parametrize("name, other", [
    ("a longer credential ID",
     b"\x00\x11" + CREDENTIAL_ID + b"\x00" + POINT + bytes(range(16))),
    ("another order", POINT + CREDENTIAL_ID + b"\x00\x10" + bytes(range(16))),
    ("the compressed key", b"\x00\x10" + CREDENTIAL_ID + b"\x03" + X + bytes(range(16))),
    ("the COSE-encoded key", b"\x00\x10" + CREDENTIAL_ID + COSE + bytes(range(16))),
    ("the session ID as its 22 characters",
     b"\x00\x10" + CREDENTIAL_ID + POINT + SESSION.encode()),
])
def test_each_variant_g9_names_gives_another_value(name, other):
    assert first10(other) != FIRST10, name


def test_a_longer_credential_id_gives_another_text():
    assert fingerprint(CREDENTIAL_ID + b"\x00", POINT, SESSION) != TEXT


@pytest.mark.parametrize("public_key", [
    b"\x03" + X, COSE, X + Y, b"\x04" + X, b"\x05" + X + Y])
def test_a_key_that_isnt_an_uncompressed_point_is_refused(public_key):
    with pytest.raises(ValueError):
        fingerprint(CREDENTIAL_ID, public_key, SESSION)


@pytest.mark.parametrize(
    "session", [SESSION + "A", SESSION[:-1], "", "A" * 24, non_canonical(SESSION)]
)
def test_a_session_id_that_isnt_the_canonical_22_characters_is_refused(session):
    with pytest.raises(ValueError):
        fingerprint(CREDENTIAL_ID, POINT, session)
