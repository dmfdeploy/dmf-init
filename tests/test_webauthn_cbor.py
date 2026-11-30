"""The strict CBOR reader: the attestation object, the COSE key and the extension skipper."""

from __future__ import annotations

import pytest
from webauthn_support import X, Y, attestation, cbytes, cint, cmap, cose_key, ctext, head

from dmf_init.approval.webauthn_cbor import (
    Reader,
    Refusal,
    parse_attestation_object,
    read_cose_key,
    skip_extension_map,
)

AUTH = bytes(range(40))


def refused(call, code: str) -> Refusal:
    with pytest.raises(Refusal) as caught:
        call()
    assert caught.value.code == code
    return caught.value


def test_attestation_none_with_an_empty_statement_returns_auth_data():
    assert parse_attestation_object(attestation(AUTH)) == AUTH


ATTESTATION_IDS = ["fmt-packed", "statement-not-empty", "no-auth-data", "extra-key", "repeated-key",
                   "unknown-key", "byte-after", "cut-short", "not-a-map", "empty",
                   "statement-hides-pairs"]


@pytest.mark.parametrize("data", ids=ATTESTATION_IDS, argvalues=[
    attestation(AUTH, fmt="packed"),
    attestation(AUTH, statement=cmap((ctext("alg"), cint(-7)))),
    cmap((ctext("fmt"), ctext("none")), (ctext("attStmt"), cmap())),
    cmap((ctext("fmt"), ctext("none")), (ctext("attStmt"), cmap()),
         (ctext("authData"), cbytes(AUTH)), (ctext("x"), cint(1))),
    cmap((ctext("fmt"), ctext("none")), (ctext("fmt"), ctext("none")),
         (ctext("authData"), cbytes(AUTH))),
    cmap((ctext("fmt"), ctext("none")), (ctext("attStmt"), cmap()), (ctext("x"), cint(1))),
    attestation(AUTH) + b"\x00",
    attestation(AUTH)[:-3],
    b"\x80",
    b"",
    # A statement with a pair inside it, which a reader that skips the statement would take
    # for the outer map's pair.
    head(5, 3) + ctext("attStmt") + head(5, 1) + ctext("fmt") + ctext("none")
    + ctext("authData") + cbytes(AUTH),
])
def test_attestation_refuses_other_shapes(data):
    with pytest.raises(Refusal):
        parse_attestation_object(data)


def key_of(data: bytes) -> tuple[bytes, bytes]:
    reader = Reader(data)
    result = read_cose_key(reader)
    reader.finish("the key")
    return result


def test_cose_key_returns_both_coordinates():
    assert key_of(cose_key()) == (X, Y)


def test_an_algorithm_other_than_es256_is_refused_with_an_actionable_message():
    error = refused(lambda: key_of(cose_key(alg=-257)), "algorithm")
    for part in ("-257", "ES256", "Create the passkey"):
        assert part in error.reason


def test_an_rsa_key_is_refused_for_its_algorithm_first():
    rsa = cmap((cint(1), cint(3)), (cint(3), cint(-257)), (cint(-1), cbytes(bytes(256))),
               (cint(-2), cbytes(b"\x01\x00\x01")))
    refused(lambda: key_of(rsa), "algorithm")


KEY_IDS = ["curve-2", "key-type-3", "x-31-bytes", "y-33-bytes", "extra-label", "repeated-label",
           "repeated-label-twice", "unknown-label", "text-coordinate"]


@pytest.mark.parametrize("key", ids=KEY_IDS, argvalues=[
    cose_key(crv=2), cose_key(kty=3), cose_key(x=X[:31]), cose_key(y=Y + b"\x00"),
    cose_key(extra=[(cint(-4), cint(1))]),
    cose_key(extra=[(cint(-3), cbytes(Y))]),   # a repeated label with the same value
    cmap((cint(1), cint(2)), (cint(3), cint(-7)), (cint(-1), cint(1)), (cint(-2), cbytes(X)),
         (cint(-2), cbytes(X))),
    cmap((cint(1), cint(2)), (cint(3), cint(-7)), (cint(-1), cint(1)), (cint(-2), cbytes(X)),
         (cint(5), cbytes(Y))),
    cmap((cint(1), cint(2)), (cint(3), cint(-7)), (cint(-1), cint(1)), (cint(-2), cbytes(X)),
         (cint(-3), ctext("y"))),
])
def test_cose_key_refuses_a_wrong_shape(key):
    with pytest.raises(Refusal):
        key_of(key)


def skipped(data: bytes) -> None:
    skip_extension_map(Reader(data))


def test_the_extension_skipper_accepts_one_map_and_ignores_its_content():
    skipped(cmap((ctext("hmac-secret"), b"\xf5")))
    skipped(cmap((ctext("x"), cmap((ctext("y"), head(4, 2) + cint(1) + cbytes(b"ab"))))))
    skipped(cmap())


EXTENSION_IDS = ["array", "empty-array", "cut-short", "byte-after", "no-bytes", "indefinite",
                 "reserved-length", "too-deep"]


@pytest.mark.parametrize("data", ids=EXTENSION_IDS, argvalues=[
    head(4, 1) + cint(1),                      # an array
    head(4, 0),                                # an empty array
    cmap((ctext("a"), cint(1)))[:-1],          # cut short
    cmap() + b"\x00",                          # a byte after the map
    b"",                                       # a flag with no bytes
    b"\xbf\xff",                               # indefinite length
    head(5, 1) + b"\x1c",                      # a reserved length code
    head(5, 1) + head(6, 1) * 40 + cint(1),    # nested too deeply
])
def test_the_extension_skipper_refuses_what_is_not_one_map(data):
    with pytest.raises(Refusal):
        skipped(data)
