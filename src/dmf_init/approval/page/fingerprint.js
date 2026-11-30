// The fingerprint the administrator compares on two devices.
//
// The rule is G9's. The input is the credential ID's length (two bytes, big-endian), the
// credential ID, the 65-byte uncompressed P-256 point, and the 16 bytes of the 22-character
// session ID, in that order. The text is the base32 of the first 10 bytes of the SHA-256 of
// the input, in four groups of four characters (decision 110). A key comes from a COSE key
// (what the service presents) or from the SPKI of `getPublicKey()` (what a new device holds),
// and each reader accepts one exact form, so both routes give the same 65 bytes.

import { concat, fromB64url, sha256 } from "./bytes.js";

const COSE_HEAD = Uint8Array.from([0xa5, 0x01, 0x02, 0x03, 0x26, 0x20, 0x01, 0x21, 0x58, 0x20]);
const COSE_Y_LABEL = Uint8Array.from([0x22, 0x58, 0x20]);
// DER of an uncompressed P-256 key: SEQUENCE, id-ecPublicKey, prime256v1, BIT STRING, 0x00.
const SPKI_HEAD = Uint8Array.from([
  0x30, 0x59, 0x30, 0x13, 0x06, 0x07, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x02, 0x01, 0x06, 0x08, 0x2a,
  0x86, 0x48, 0xce, 0x3d, 0x03, 0x01, 0x07, 0x03, 0x42, 0x00,
]);
const ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

const startsWith = (bytes, head) => head.every((value, index) => bytes[index] === value);

/** The 65-byte point of an ES256 COSE key in its canonical 77-byte form. */
export function pointFromCose(cose) {
  const yAt = COSE_HEAD.length + 32;
  if (cose.length !== 77 || !startsWith(cose, COSE_HEAD) || !startsWith(cose.subarray(yAt), COSE_Y_LABEL)) {
    throw new Error("not a canonical ES256 COSE key");
  }
  return concat([4], cose.subarray(COSE_HEAD.length, yAt), cose.subarray(yAt + 3));
}

/** The 65-byte point of a 91-byte P-256 SPKI. */
export function pointFromSpki(spki) {
  if (spki.length !== 91 || !startsWith(spki, SPKI_HEAD) || spki[26] !== 4) {
    throw new Error("not a P-256 public key");
  }
  return spki.slice(26);
}

export function sessionBytes(sessionId) {
  const raw = fromB64url(sessionId);
  if (sessionId.length !== 22 || raw.length !== 16) throw new Error("a session ID is 22 characters");
  return raw;
}

export function fingerprintInput(credentialId, point, sessionId) {
  if (point.length !== 65 || point[0] !== 4) throw new Error("the key is an uncompressed point");
  const size = Uint8Array.from([credentialId.length >> 8, credentialId.length & 255]);
  return concat(size, credentialId, point, sessionBytes(sessionId));
}

function base32(bytes) {
  let bits = 0;
  let value = 0;
  let text = "";
  for (const byte of bytes) {
    value = (value << 8) | byte;
    bits += 8;
    for (; bits >= 5; bits -= 5) text += ALPHABET[(value >> (bits - 5)) & 31];
    value &= (1 << bits) - 1;
  }
  return text;
}

export async function fingerprint(credentialId, point, sessionId) {
  const digest = await sha256(fingerprintInput(credentialId, point, sessionId));
  return base32(digest.subarray(0, 10)).match(/.{4}/g).join(" ");
}
