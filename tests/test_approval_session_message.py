"""D1: positive vectors, boundaries, request digests and challenges.

Every expected value is a literal. The messages come from a bytes template written
here, and the digests and challenges from hashlib in a script outside the repository.
"""

from __future__ import annotations

import pytest

from dmf_init.approval import session_message as sm

SESSION = b"AAECAwQFBgcICQoLDA0ODw"
EPOCH = b"EBESExQVFhcYGRobHB0eHw"
NONCE = b"QEFCQ0RFRkdISUpLTE1OTw"
RECIPIENT = b"ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8"
POLICY = b"2e08fe196b5610e6cc585c171e375395478243551b2be2bdf393d92a86b0a5d7"
DIGEST = b"0c7646cd3862b7a8707a759db02dc3d5e003b5579de0ecaa092f8818197f7d3e"
TOP = b"9007199254740991"

# The worked example from the build plan, byte for byte.
PLAN_MESSAGE = (
    b'{"entry":"ops-admin-password-rotation","epoch":"EBESExQVFhcYGRobHB0eHw",'
    b'"expires_at":1790000000,"nonce":"QEFCQ0RFRkdISUpLTE1OTw",'
    b'"policy_sha256":"2e08fe196b5610e6cc585c171e375395478243551b2be2bdf393d92a86b0a5d7",'
    b'"purpose":"approve","recipient":"ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8",'
    b'"registry_version":3,'
    b'"request_digest":"0c7646cd3862b7a8707a759db02dc3d5e003b5579de0ecaa092f8818197f7d3e",'
    b'"rp_id":"approve.dmf.example.com","session":"AAECAwQFBgcICQoLDA0ODw","v":1}'
)

TEMPLATE = (
    b'{"entry":"%(entry)s","epoch":"%(epoch)s","expires_at":%(expires_at)s,'
    b'"nonce":"%(nonce)s","policy_sha256":"%(policy)s","purpose":"%(purpose)s",'
    b'"recipient":"%(recipient)s","registry_version":%(registry_version)s,'
    b'"request_digest":"%(digest)s","rp_id":"%(rp_id)s","session":"%(session)s","v":1}'
)


def build(**overrides: bytes) -> bytes:
    """A valid message from a template, with some fields replaced."""
    fields = {
        "entry": b"ops-admin-password-rotation", "epoch": EPOCH, "expires_at": b"1790000000",
        "nonce": NONCE, "policy": POLICY, "purpose": b"approve", "recipient": RECIPIENT,
        "registry_version": b"3", "digest": DIGEST, "rp_id": b"approve.dmf.example.com",
        "session": SESSION,
    }
    fields.update(overrides)
    return TEMPLATE % {name.encode(): value for name, value in fields.items()}


def test_template_reproduces_the_plan_example() -> None:
    assert build() == PLAN_MESSAGE


PLAN_FIELDS = {
    "entry": "ops-admin-password-rotation", "epoch": EPOCH.decode(), "expires_at": 1790000000,
    "nonce": NONCE.decode(), "policy_sha256": POLICY.decode(), "purpose": "approve",
    "recipient": RECIPIENT.decode(), "registry_version": 3, "request_digest": DIGEST.decode(),
    "rp_id": "approve.dmf.example.com", "session": SESSION.decode(), "v": 1,
}


def test_plan_example_encodes_decodes_and_hashes() -> None:
    assert sm.encode(PLAN_FIELDS) == PLAN_MESSAGE
    assert sm.decode(PLAN_MESSAGE) == PLAN_FIELDS
    assert sm.challenge(PLAN_MESSAGE).hex() == (
        "653d2b43716d4586a54da322b2e709d33e8940d6388f163d13cd02e477da1a63"
    )
    assert sm.challenge_base64url(PLAN_MESSAGE) == "ZT0rQ3FtRYalTaMisucJ0z6JQNY4jxY9E80C5HfaGmM"


def test_plan_example_request_digest() -> None:
    assert sm.request_digest("ops-admin-password-rotation", {"password_length": 32}) == (
        "0c7646cd3862b7a8707a759db02dc3d5e003b5579de0ecaa092f8818197f7d3e"
    )


# (message, challenge hex, challenge base64url) for the other four purposes.
OTHER_PURPOSES = {
    "register": (
        build(entry=b"register-approval-device", purpose=b"register", recipient=b"",
              registry_version=b"0", expires_at=b"0",
              digest=b"9146da09e984aa6e0101b9e1370667789e73d8bd70680cf916efef27a1070cf0"),
        "a849009638453b03f1a5b9ac842998c85c34d9a32c5ec305b756695502a0c19b",
        "qEkAljhFOwPxpbmshCmYyFw02aMsXsMFt1ZpVQKgwZs",
    ),
    "bind": (
        build(entry=b"bind-device", purpose=b"bind", registry_version=b"7", rp_id=b"a.b.c",
              digest=b"449e9f28f0ff3e1da566b7205368f0278fe1e74c4bbcc390d30e464f73b36bc1"),
        "81505793c1294173b95ae6dcf38e166ff68b14a3dd109da003820ef807b2bdc2",
        "gVBXk8EpQXO5Wubc844Wb_aLFKPdEJ2gA4IO-AeyvcI",
    ),
    "enroll-approve": (
        build(entry=b"enroll-device", purpose=b"enroll-approve", registry_version=TOP,
              expires_at=TOP, rp_id=b"x",
              digest=b"22efd0189cd6a5dea287dc5220287006de972bbb0783024a5c52a6dda579b967"),
        "477c3baa4a8049daee9892788f7d95c020503a1339d862f5b029315a1d289521",
        "R3w7qkqASdrumJJ4j32VwCBQOhM52GL1sCkxWh0olSE",
    ),
    "remove-approve": (
        build(entry=b"remove-device", purpose=b"remove-approve", registry_version=b"12",
              rp_id=b"remove.dmf.example.org",
              digest=b"1c4648bbef4cb17fab47395a21a69593991aab677f37a95293194a47ace10a8e"),
        "47642e108ad05c28474021e571d2fa2aacc200559d32ef15bf7c9527729ac144",
        "R2QuEIrQXChHQCHlcdL6KqzCAFWdMu8Vv3yVJ3KawUQ",
    ),
}


@pytest.mark.parametrize("purpose", OTHER_PURPOSES)
def test_positive_vector_for_each_other_purpose(purpose: str) -> None:
    message, challenge_hex, challenge_b64 = OTHER_PURPOSES[purpose]
    fields = sm.decode(message)
    assert fields["purpose"] == purpose
    assert sm.encode(fields) == message
    assert sm.challenge(message).hex() == challenge_hex
    assert sm.challenge_base64url(message) == challenge_b64


def test_the_empty_recipient_decodes_to_an_empty_string() -> None:
    assert sm.decode(OTHER_PURPOSES["register"][0])["recipient"] == ""


# Boundaries: the largest valid value is accepted and one over is refused.
def _accepted(message: bytes) -> None:
    assert sm.encode(sm.decode(message)) == message


def _refused(message: bytes) -> None:
    with pytest.raises(sm.SessionMessageRefused):
        sm.decode(message)


LABELS_253 = b".".join([b"a" * 63, b"b" * 63, b"c" * 63, b"d" * 61])


@pytest.mark.parametrize(
    ("good", "bad"),
    [
        (build(entry=b"e" * 64), build(entry=b"e" * 65)),
        (build(registry_version=TOP), build(registry_version=b"9007199254740992")),
        (build(expires_at=TOP), build(expires_at=b"9007199254740992")),
        (build(registry_version=b"0"), build(registry_version=b"-1")),
        (build(expires_at=b"0"), build(expires_at=b"-1")),
        (build(rp_id=b"a" * 63), build(rp_id=b"a" * 64)),
        (build(rp_id=LABELS_253), build(rp_id=LABELS_253 + b"d")),
        (build(rp_id=b"a-b.c"), build(rp_id=b"-ab.c")),
        (build(rp_id=b"ab.c"), build(rp_id=b"ab-.c")),
        (build(rp_id=b"ab.c"), build(rp_id=b"ab.c.")),
        (build(rp_id=b"ab.c"), build(rp_id=b"ab..c")),
        (build(session=SESSION), build(session=SESSION + b"A")),
        (build(session=SESSION), build(session=SESSION[:-1])),
        (build(recipient=RECIPIENT), build(recipient=RECIPIENT + b"A")),
        (build(recipient=RECIPIENT), build(recipient=RECIPIENT[:-1])),
        (build(nonce=NONCE), build(nonce=NONCE + b"A")),
        (build(epoch=EPOCH), build(epoch=EPOCH + b"A")),
        (build(policy=POLICY), build(policy=POLICY + b"0")),
        (build(digest=DIGEST), build(digest=DIGEST[:-1])),
    ],
)
def test_boundary_pair(good: bytes, bad: bytes) -> None:
    _accepted(good)
    _refused(bad)


def test_the_longest_valid_message_is_765_bytes_and_is_accepted() -> None:
    longest = build(
        entry=b"e" * 64, registry_version=TOP, expires_at=TOP, rp_id=LABELS_253,
        policy=b"f" * 64, digest=b"f" * 64, purpose=b"enroll-approve",
    )
    assert len(longest) == 765
    _accepted(longest)


def test_the_size_limit_sits_at_1024_bytes() -> None:
    padded_1024 = build() + b" " * (1024 - len(build()))
    padded_1025 = build() + b" " * (1025 - len(build()))
    assert (len(padded_1024), len(padded_1025)) == (1024, 1025)
    _refused(padded_1024)  # within the limit, refused as not canonical
    _refused(padded_1025)  # over the limit


# Request digest.
DIGESTS = [
    ("e", {}, "a028ce8544a4115a723e806f81876fc25087831bb9a10b3d4711c3e868394f00"),
    ("e", {"b": "x", "a": 1},
     "d4b8544bd793fef56c226ad4f6b95571be00972c7c6de21453657d903fe2728a"),
    ("e", {f"p{i:02d}": i for i in range(32)},
     "3b927a310e91f01cfe5851625ad46a9d4fc577d0950c45d9602af8e72758867d"),
    ("e", {"n" * 64: 1}, "c571dcd399f5543df8469d8dc50a9834a5cb1ddef2b755ed1423d1e923989b57"),
    ("e", {"k": "v" * 256}, "d3acea69141e9104d003da94f312a82fd1301adaaa64ad0bdee73936a3102d6c"),
    ("e", {"k": 2**53 - 1}, "74b2604892e42a53b014043a7f83ebb521e23b6684cbc3f4d6957a10ea6abf27"),
]


@pytest.mark.parametrize(("entry", "params", "expected"), DIGESTS)
def test_request_digest_vectors(entry: str, params: dict, expected: str) -> None:
    assert sm.request_digest(entry, params) == expected


DIGEST_REFUSALS = {
    "33 names": ("e", {f"p{i:02d}": i for i in range(33)}),
    "name of 65": ("e", {"n" * 65: 1}),
    "empty name": ("e", {"": 1}),
    "uppercase name": ("e", {"Name": 1}),
    "hyphen in name": ("e", {"a-b": 1}),
    "space in name": ("e", {"a b": 1}),
    "integer name": ("e", {1: 1}),
    "value of 257": ("e", {"k": "v" * 257}),
    "empty value": ("e", {"k": ""}),
    "space in value": ("e", {"k": "a b"}),
    "slash in value": ("e", {"k": "a/b"}),
    "integer 2^53": ("e", {"k": 2**53}),
    "negative integer": ("e", {"k": -1}),
    "boolean value": ("e", {"k": True}),
    "float value": ("e", {"k": 1.0}),
    "null value": ("e", {"k": None}),
    "list value": ("e", {"k": ["a"]}),
    "params as list": ("e", ["k"]),
    "params as null": ("e", None),
    "empty entry": ("", {}),
    "uppercase entry": ("E", {}),
    "entry of 65": ("e" * 65, {}),
    "underscore in entry": ("a_b", {}),
    "entry as null": (None, {}),
}


@pytest.mark.parametrize("name", DIGEST_REFUSALS)
def test_request_digest_refusals(name: str) -> None:
    entry, params = DIGEST_REFUSALS[name]
    with pytest.raises(sm.SessionMessageRefused):
        sm.request_digest(entry, params)  # type: ignore[arg-type]


def test_challenge_refuses_bytes_that_are_not_a_canonical_message() -> None:
    with pytest.raises(sm.SessionMessageRefused):
        sm.challenge(b"hello")
    with pytest.raises(sm.SessionMessageRefused):
        sm.challenge_base64url(PLAN_MESSAGE + b" ")
