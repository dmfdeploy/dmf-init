// The session message, as the page builds and checks it.
//
// The encoding has sorted keys, no whitespace, ASCII and exactly twelve fields, each in its
// own shape. The page never trusts bytes from the service. It rebuilds the canonical bytes from
// the fields it was sent, and the challenge it signs must be the SHA-256 of those bytes. The
// device check at `bind` works like this: the page refuses, with no WebAuthn call, unless the rebuilt
// message and the challenge fit what the page itself expects.

import { equal, fromB64url, sha256, toB64url, toHex, utf8 } from "./bytes.js";

const MAX_INTEGER = Number.MAX_SAFE_INTEGER;
const text = (shape) => (value) => typeof value === "string" && shape.test(value);
const integer = (low, high) => (value) => Number.isSafeInteger(value) && value >= low && value <= high;
const id16 = (value) => text(/^[A-Za-z0-9_-]{22}$/)(value) && toB64url(fromB64url(value)) === value;
const labels = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;

const RULES = {
  v: integer(1, 1),
  purpose: (value) => ["approve", "register", "bind", "enroll-approve", "remove-approve", "unseal"].includes(value),
  session: id16,
  epoch: id16,
  entry: text(/^[a-z0-9-]{1,64}$/),
  policy_sha256: text(/^[0-9a-f]{64}$/),
  request_digest: text(/^[0-9a-f]{64}$/),
  rp_id: (value) => typeof value === "string" && value.length <= 253 && value.split(".").every((l) => labels.test(l)),
  registry_version: integer(0, MAX_INTEGER),
  recipient: (value) => value === "" || (text(/^[A-Za-z0-9_-]{43}$/)(value) && toB64url(fromB64url(value)) === value),
  nonce: id16,
  expires_at: integer(0, MAX_INTEGER),
};

const canonical = (value) => JSON.stringify(value, (_, inner) => (
  inner !== null && typeof inner === "object" && !Array.isArray(inner)
    ? Object.fromEntries(Object.keys(inner).sort().map((key) => [key, inner[key]]))
    : inner));

/** The canonical bytes of the fields, or an Error if any field is outside its shape. */
export function encode(fields) {
  const names = Object.keys(fields ?? {});
  if (names.length !== Object.keys(RULES).length || !names.every((name) => name in RULES)) {
    throw new Error("the message must hold exactly the twelve fields");
  }
  for (const [name, rule] of Object.entries(RULES)) {
    if (!rule(fields[name])) throw new Error(`the ${name} field is outside its shape`);
  }
  return utf8(canonical(fields));
}

export async function challengeOf(fields) {
  return sha256(encode(fields));
}

/** The `request_digest` of a purpose that names one credential. */
export async function credentialDigest(entry, credentialId) {
  const hash = toHex(await sha256(credentialId));
  return toHex(await sha256(utf8(canonical({ entry, params: { credential_sha256: hash } }))));
}

/** The `request_digest` of a purpose that takes no parameters. */
export const plainDigest = async (entry) => toHex(await sha256(utf8(canonical({ entry, params: {} }))));

/**
 * The device check. `expect` holds what the page knows for itself: `purpose`, `rpId`, `session`,
 * and, when it has them, `registryVersion`, `recipient` and `digest`. Without a `digest`, the
 * check expects the one that names `credentialId`. A value that `expect` leaves out isn't
 * compared. Throws before any WebAuthn call if the message or the challenge doesn't fit.
 */
export async function deviceCheck(fields, challenge, expect) {
  const rebuilt = encode(fields);
  const wanted = {
    purpose: expect.purpose, entry: expect.purpose, policy_sha256: "0".repeat(64), rp_id: expect.rpId, session: expect.session,
    registry_version: expect.registryVersion, recipient: expect.recipient,
    request_digest: expect.digest ?? await credentialDigest(expect.purpose, expect.credentialId),
  };
  for (const [name, value] of Object.entries(wanted)) {
    if (value !== undefined && fields[name] !== value) throw new Error(`the ${name} isn't the one the page expects`);
  }
  if (!equal(fromB64url(challenge), await sha256(rebuilt))) throw new Error("the challenge isn't the message's hash");
}
