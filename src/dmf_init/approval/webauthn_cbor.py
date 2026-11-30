"""A small, strict CBOR reader for the few shapes that a WebAuthn ceremony may carry.

The verifier (`webauthn_verify`) trusts only bytes that it parses itself. G6 in the build plan
("Registration and PRF evidence") allows three shapes: the attestation object, the COSE
public key, and an extension-data map that the verifier skips without reading. This module
reads those and refuses everything else. It accepts definite lengths only, so an indefinite
length, a reserved length code and a truncated item are refusals.
"""

from __future__ import annotations

MAX_DEPTH = 16
MAX_KEY_LABELS = 16


class Refusal(Exception):
    """The verifier refuses a ceremony. `code` names the failed check, `reason` says why.

    The reason is written for an administrator, for the record and the log. The public
    listener maps every refusal to the same uniform response and never shows the reason.
    """

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(f"{code}: {reason}")
        self.code = code
        self.reason = reason


class Reader:
    """A cursor over bytes. Every read refuses when the input is too short."""

    def __init__(self, data: bytes, pos: int = 0) -> None:
        self.data = data
        self.pos = pos

    def take(self, count: int) -> bytes:
        if count < 0 or self.pos + count > len(self.data):
            raise Refusal("truncated", "the data ends before a field is complete")
        chunk = self.data[self.pos : self.pos + count]
        self.pos += count
        return chunk

    def at_end(self) -> bool:
        return self.pos == len(self.data)

    def finish(self, what: str) -> None:
        if not self.at_end():
            raise Refusal("trailing-bytes", f"{what} has bytes after its last field")

    def head(self) -> tuple[int, int]:
        """Return the major type and the argument of the next item's head."""
        first = self.take(1)[0]
        major, info = first >> 5, first & 31
        if info < 24:
            return major, info
        if info > 27:
            raise Refusal("cbor", "an indefinite or reserved length is not allowed")
        return major, int.from_bytes(self.take(1 << (info - 24)), "big")

    def expect(self, major: int, what: str) -> int:
        found, argument = self.head()
        if found != major:
            raise Refusal("cbor", f"{what} has the wrong CBOR type")
        return argument

    def text(self, what: str) -> str:
        raw = self.take(self.expect(3, what))
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raise Refusal("cbor", f"{what} is not valid UTF-8") from None

    def skip(self, depth: int = 0) -> None:
        """Step over one item of any type without reading its content."""
        if depth > MAX_DEPTH:
            raise Refusal("cbor", "the data is nested too deeply")
        major, argument = self.head()
        if major in (2, 3):
            self.take(argument)
        elif major in (4, 5):
            for _ in range(argument * (major - 3)):
                self.skip(depth + 1)
        elif major == 6:
            self.skip(depth + 1)


def parse_attestation_object(data: bytes) -> bytes:
    """Return `authData` of an attestation object with `fmt` `none` and an empty `attStmt`."""
    reader = Reader(data)
    if reader.expect(5, "the attestation object") != 3:
        raise Refusal("attestation", "the attestation object needs exactly fmt, attStmt, authData")
    seen: set[str] = set()
    auth_data = b""
    for _ in range(3):
        name = reader.text("an attestation key")
        if name in seen:
            raise Refusal("attestation", f"the attestation object repeats {name}")
        seen.add(name)
        if name == "fmt":
            if reader.text("fmt") != "none":
                raise Refusal("attestation", "only attestation format none is accepted")
        elif name == "attStmt":
            if reader.expect(5, "attStmt") != 0:
                raise Refusal("attestation", "the attestation statement must be empty")
        elif name == "authData":
            auth_data = reader.take(reader.expect(2, "authData"))
        else:
            raise Refusal("attestation", f"the attestation object has an unknown key {name}")
    reader.finish("the attestation object")
    return auth_data


def _label_value(reader: Reader) -> int | bytes:
    major, argument = reader.head()
    if major == 0:
        return argument
    if major == 1:
        return -1 - argument
    if major == 2:
        return reader.take(argument)
    raise Refusal("cose-key", "a key value is neither an integer nor a byte string")


def read_cose_key(reader: Reader) -> tuple[bytes, bytes]:
    """Read an ES256 COSE key from the reader and return its `x` and `y` coordinates."""
    count = reader.expect(5, "the public key")
    if count > MAX_KEY_LABELS:
        raise Refusal("cose-key", "the public key has too many labels")
    key: dict[int, int | bytes] = {}
    for _ in range(count):
        label = _label_value(reader)
        if type(label) is not int or label in key:
            raise Refusal("cose-key", "a public key label repeats or is not an integer")
        key[label] = _label_value(reader)
    algorithm = key.get(3)
    if algorithm != -7:
        raise Refusal(
            "algorithm",
            f"the passkey uses COSE algorithm {algorithm}, and dmfdeploy accepts only ES256 "
            "(-7). Create the passkey on a device that supports ES256.",
        )
    if key.get(1) != 2 or key.get(-1) != 1:
        raise Refusal("cose-key", "the key is not an EC2 key on curve P-256")
    x, y = key.get(-2), key.get(-3)
    if set(key) != {1, 3, -1, -2, -3} or not (type(x) is bytes and type(y) is bytes):
        raise Refusal("cose-key", "the key must have exactly the labels 1, 3, -1, -2 and -3")
    if len(x) != 32 or len(y) != 32:
        raise Refusal("cose-key", "a key coordinate is not 32 bytes")
    return x, y


def skip_extension_map(reader: Reader) -> None:
    """Step over the extension data: one CBOR map with nothing after it, read for nothing."""
    for _ in range(2 * reader.expect(5, "the extension data")):
        reader.skip(1)
    reader.finish("the extension data")
