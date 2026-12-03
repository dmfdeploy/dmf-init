"""The seal of the first copy against G3's literals, RFC 9180 A.1 and the page's own code.

Every expected value is a literal from G3 ("Vectors") or RFC 9180 appendix A.1.1. The opener
below is written from the RFC and shares no code with the module under test.
"""

import hashlib
import hmac
import shutil
import subprocess
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from enroll_support import b64url
from test_page_js import MIN_NODE, node_version

from dmf_init.approval import copy_seal, enrollment
from dmf_init.approval.copy_seal import SealError, _encapsulate, _kem_secret, _key_schedule, _seal

PAGE = Path(__file__).parent.parent / "src" / "dmf_init" / "approval" / "page"
PK = bytes.fromhex("b1f1b840de7a3241b02748cf9b05b74dc8c5e8451298738817bd76aa8ebe8c2b")
SK = bytes.fromhex("91f7a467df4ef97053ec2a47b6e619f632df9547bb009fd0bcc747909f1b7bd4")
CREDENTIAL = bytes(range(0x40, 0x50))
EPHEMERAL = bytes(range(0x60, 0x80))
PLAINTEXT = b"dmf-copy-vector-plaintext"
COPY = bytes.fromhex(
    "01675dd574ed7789310b3d2e7681f3790b466c773b1521fecf36577958371ea52f"
    "a91ae49d1fe676aba0a2cd6f981e29e1462c20cab01323ca5ddcf6790d75efb4"
    "52835f4dfd22522648")
INFO = b"dmf-copy-v1"
# RFC 9180 appendix A.1.1 (DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, AES-128-GCM).
A1_PK_R = bytes.fromhex("3948cfe0ad1ddb695d780e59077195da6c56506b027329794ab02bca80815c4d")
A1_SK_E = bytes.fromhex("52c4a758a802cd8b936eceea314432798d5baf2d7e9235dc084ab1b9cfa2f736")
A1_PK_E = bytes.fromhex("37fda3567bdbd628e88668c3c8d7e97d1d1253b6d4ea6d44c150f741f1bf4431")
A1_SHARED = bytes.fromhex("fe0e18c9f024ce43799ae393c7e8fe8fce9d218875e8227b0187c04e7d2ea1fc")
A1_INFO = bytes.fromhex("4f6465206f6e2061204772656369616e2055726e")
A1_KEY = bytes.fromhex("4531685d41d65f03dc48f6b8302c05b0")
A1_NONCE = bytes.fromhex("56d890e5accaaf011cff4b7d")


# ---- an opener written from RFC 9180, apart from the module ----

def _hkdf_extract(salt, ikm):
    return hmac.new(salt or bytes(32), ikm, hashlib.sha256).digest()


def _hkdf_expand(prk, info, length):
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:length]


def _labeled(suite, label, data):
    return b"HPKE-v1" + suite + label + data


def _open(sk, credential_id, copy):
    """RFC 9180 `SetupBaseR` and `Open` at sequence 0 for the G3 suite. Raises on any fault."""
    assert copy[0] == 1 and 50 <= len(copy) <= 4096
    enc, body = copy[1:33], copy[33:]
    private = X25519PrivateKey.from_private_bytes(sk)
    pk = private.public_key().public_bytes_raw()
    dh = private.exchange(X25519PublicKey.from_public_bytes(enc))
    kem = b"KEM\x00\x20"
    shared = _hkdf_expand(
        _hkdf_extract(b"", _labeled(kem, b"eae_prk", dh)),
        (32).to_bytes(2, "big") + _labeled(kem, b"shared_secret", enc + pk), 32)
    suite = b"HPKE\x00\x20\x00\x01\x00\x02"
    psk_id_hash = _hkdf_extract(b"", _labeled(suite, b"psk_id_hash", b""))
    info_hash = _hkdf_extract(b"", _labeled(suite, b"info_hash", INFO))
    context = b"\x00" + psk_id_hash + info_hash
    secret = _hkdf_extract(shared, _labeled(suite, b"secret", b""))

    def expand(label, length):
        info = length.to_bytes(2, "big") + _labeled(suite, label, context)
        return _hkdf_expand(secret, info, length)

    return AESGCM(expand(b"key", 32)).decrypt(expand(b"base_nonce", 12), body,
                                              b"\x01" + credential_id)


# ---- the vectors ----

def test_seal_of_the_plan_inputs_is_the_plan_copy():
    assert _seal(PK, CREDENTIAL, PLAINTEXT, EPHEMERAL) == COPY


def test_encapsulate_matches_rfc_9180_a1():
    enc, shared = _encapsulate(A1_SK_E, A1_PK_R)
    assert enc == A1_PK_E
    assert shared == A1_SHARED


def test_key_schedule_matches_rfc_9180_a1():
    assert _key_schedule(A1_SHARED, A1_INFO, aead_id=1, key_length=16) == (A1_KEY, A1_NONCE)


def test_independent_opener_opens_the_plan_copy():
    assert _open(SK, CREDENTIAL, COPY) == PLAINTEXT


def test_an_altered_copy_fails_to_open():
    def flip(at):
        return COPY[:at] + bytes([COPY[at] ^ 1]) + COPY[at + 1:]

    for at in (0, 1, 40, len(COPY) - 1):
        with pytest.raises((AssertionError, InvalidTag)):
            _open(SK, CREDENTIAL, flip(at))
    with pytest.raises(InvalidTag):
        _open(SK, CREDENTIAL, COPY[:-1])
    with pytest.raises(InvalidTag):
        _open(SK, CREDENTIAL, COPY + b"\x00")
    with pytest.raises(InvalidTag):
        _open(SK, bytes(range(0x41, 0x51)), COPY)


def test_page_opens_a_python_copy():
    node = shutil.which("node")
    assert node, "Node 22.12 or later is required to run the page's tests"
    assert node_version(node) >= MIN_NODE, "Node 22.12 or later is required"
    script = f"""
      import {{ fromHex, toHex }} from "{(PAGE / "bytes.js").as_uri()}";
      import * as hpke from "{(PAGE / "hpke.js").as_uri()}";
      const prf = Uint8Array.from({{ length: 32 }}, (_, i) => i);
      const credential = Uint8Array.from({{ length: 16 }}, (_, i) => 0x40 + i);
      const pair = await hpke.deriveKeyPair(prf);
      const plain = await hpke.openCopy(pair, credential, fromHex(process.argv[1]));
      process.stdout.write(new TextDecoder().decode(plain));
    """
    copy = copy_seal.seal_copy(PK, CREDENTIAL, PLAINTEXT)
    run = subprocess.run([node, "--input-type=module", "-e", script, copy.hex()],
                         capture_output=True, text=True)
    assert run.returncode == 0, run.stderr[-2000:]
    assert run.stdout == PLAINTEXT.decode()


# ---- bounds and refusals ----

def test_longest_plaintext_gives_the_longest_copy():
    plaintext = bytes([5]) * 4047
    copy = copy_seal.seal_copy(PK, CREDENTIAL, plaintext)
    assert len(copy) == 4096
    assert _open(SK, CREDENTIAL, copy) == plaintext


LIMITS = "a copy needs a 32-byte key and a plaintext of 1 to the limit"
UNUSABLE = "the key is not a usable public key"


@pytest.mark.parametrize("pk, plaintext, text", [
    pytest.param(PK, bytes([7]) * 4048, LIMITS, id="plaintext-over-the-limit"),
    pytest.param(PK, b"", LIMITS, id="empty-plaintext"),
    pytest.param(bytes(range(1, 32)), PLAINTEXT, LIMITS, id="key-of-31-bytes"),
    pytest.param(bytes(range(1, 34)), PLAINTEXT, LIMITS, id="key-of-33-bytes"),
    pytest.param(bytes(32), PLAINTEXT, UNUSABLE, id="all-zero-key"),
])
def test_refusals(pk, plaintext, text, caplog, capfd):
    caplog.set_level("DEBUG")
    with pytest.raises(SealError) as refused:
        copy_seal.seal_copy(pk, CREDENTIAL, plaintext)
    assert str(refused.value) == text
    assert refused.value.__cause__ is None
    assert refused.value.__suppress_context__ or refused.value.__context__ is None
    _holds_no_input(refused.value, pk, plaintext, CREDENTIAL)
    assert caplog.records == []
    assert capfd.readouterr() == ("", "")


def test_all_zero_dh_is_refused(caplog, capfd):
    caplog.set_level("DEBUG")
    enc = bytes(range(0xC0, 0xE0))
    with pytest.raises(SealError) as refused:
        _kem_secret(bytes(32), enc, PK)
    assert str(refused.value) == "the shared secret is all zero"
    _holds_no_input(refused.value, enc, PK)
    assert caplog.records == []
    assert capfd.readouterr() == ("", "")


def _holds_no_input(error, *inputs):
    text = str(error)
    for value in filter(None, inputs):  # an empty input has no bytes to leak
        assert value.hex() not in text
        assert value.decode("latin-1") not in text


def test_two_seals_differ():
    assert copy_seal.seal_copy(PK, CREDENTIAL, PLAINTEXT) != copy_seal.seal_copy(
        PK, CREDENTIAL, PLAINTEXT)


def test_a_sealed_copy_passes_the_service_check():
    copy = copy_seal.seal_copy(PK, CREDENTIAL, PLAINTEXT)
    text = b64url(copy)
    assert enrollment.check_copy(text) == text
    assert copy_seal.COPY_VERSION == enrollment.COPY_VERSION
    assert len(copy_seal.seal_copy(PK, CREDENTIAL, bytes(copy_seal.MAX_PLAINTEXT))) == max(
        enrollment.COPY_LENGTHS)
