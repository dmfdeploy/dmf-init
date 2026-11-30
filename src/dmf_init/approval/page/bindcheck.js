// The encrypting side's four checks before it makes a copy (G3, "What makes the binding
// meaningful"), and the check that a later enrollment's credential is the one confirmed.
//
// The page takes a pending credential's values from the service once and keeps them. A copy is
// made only after all four checks pass: the key digest, the `bind` message, the challenge with
// the user-verified flag and the signature under the confirmed COSE key, and the registry
// version. Every refusal throws, so the caller makes no copy and signs nothing.

import { concat, equal, fromB64url, sha256, toB64url, utf8 } from "./bytes.js";
import { pointFromCose } from "./fingerprint.js";
import { credentialDigest, encode } from "./message.js";

const FLAG_UP = 0x01;
const FLAG_UV = 0x04;

/** Convert an ASN.1 DER ECDSA signature to the 64 bytes that WebCrypto verifies. */
export function rawSignature(der) {
  const fail = () => { throw new Error("the signature isn't a DER pair of integers"); };
  if (der[0] !== 0x30 || der[1] !== der.length - 2 || der[1] > 0x7f) fail();
  const out = new Uint8Array(64);
  let at = 2;
  for (const half of [0, 32]) {
    const length = der[at + 1];
    if (der[at] !== 2 || !length || at + 2 + length > der.length) fail();
    const value = der.subarray(at + 2, at + 2 + length);
    const digits = value[0] === 0 ? value.subarray(1) : value;
    if (digits.length > 32 || (value[0] === 0 && !(value[1] & 0x80))) fail();
    out.set(digits, half + 32 - digits.length);
    at += 2 + length;
  }
  if (at !== der.length) fail();
  return out;
}

/** The evidence of one pending credential, decoded. Throws on any field out of form. */
export function readEvidence(raw) {
  const point = pointFromCose(fromB64url(raw.cose_key));
  if (!equal(point, fromB64url(raw.public_key))) throw new Error("the public key isn't the COSE key's");
  const bind = raw.bind;
  return {
    session: raw.session, version: raw.registry_version, point, pk: fromB64url(raw.pk),
    credentialId: fromB64url(raw.credential_id), message: bind.message,
    authData: fromB64url(bind.authenticator_data), clientData: fromB64url(bind.client_data_json),
    signature: fromB64url(bind.signature),
  };
}

async function checkClientData(evidence, expect) {
  const data = JSON.parse(new TextDecoder().decode(evidence.clientData));
  const challenge = toB64url(await sha256(encode(evidence.message)));
  const ok = data.type === "webauthn.get" && data.challenge === challenge
    && data.origin === expect.origin && (data.crossOrigin ?? false) === false && !("topOrigin" in data);
  if (!ok) throw new Error("the bind client data isn't this message's");
}

async function checkSignature(evidence, expect) {
  const auth = evidence.authData;
  const rpHash = await sha256(utf8(expect.rpId));
  if (auth.length < 37 || !equal(auth.subarray(0, 32), rpHash)) throw new Error("the RP ID hash isn't the page's");
  if ((auth[32] & (FLAG_UP | FLAG_UV)) !== (FLAG_UP | FLAG_UV)) throw new Error("the bind wasn't user-verified");
  const key = await crypto.subtle.importKey(
    "raw", evidence.point, { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
  const signed = concat(auth, await sha256(evidence.clientData));
  const valid = await crypto.subtle.verify(
    { name: "ECDSA", hash: "SHA-256" }, key, rawSignature(evidence.signature), signed);
  if (!valid) throw new Error("the bind signature doesn't verify under the confirmed key");
}

/**
 * G3's four checks. `evidence` comes from `readEvidence`. `expect` holds `rpId`, `origin`,
 * `session` and `currentVersion`, the service's registry version when the copy is made.
 */
export async function checkBinding(evidence, expect) {
  const { message } = evidence;
  if (evidence.session !== expect.session) throw new Error("the evidence is for another session");
  if (evidence.pk.length !== 32 || toB64url(await sha256(evidence.pk)) !== message.recipient) {
    throw new Error("the key digest isn't the bind message's recipient"); // check 1
  }
  const wanted = {
    purpose: "bind", entry: "bind", policy_sha256: "0".repeat(64), rp_id: expect.rpId,
    session: expect.session, request_digest: await credentialDigest("bind", evidence.credentialId),
  };
  for (const [name, value] of Object.entries(wanted)) {
    if (message[name] !== value) throw new Error(`the bind message's ${name} doesn't fit`); // check 2
  }
  await checkClientData(evidence, expect); // check 3
  await checkSignature(evidence, expect);
  if (message.registry_version !== expect.currentVersion || evidence.version !== expect.currentVersion) {
    throw new Error("the bind was made against another registry version"); // check 4
  }
}

/**
 * Refuse a credential that differs from the one kept at the first fetch: a later enrollment
 * makes no copy if the service presents any other credential ID, key, `pk` or `bind` evidence.
 */
export function sameCredential(kept, again) {
  const same = kept.session === again.session && kept.version === again.version
    && equal(kept.credentialId, again.credentialId) && equal(kept.point, again.point)
    && equal(kept.pk, again.pk) && equal(kept.authData, again.authData)
    && equal(kept.clientData, again.clientData) && equal(kept.signature, again.signature)
    && equal(encode(kept.message), encode(again.message));
  if (!same) throw new Error("the service presented another credential for this enrollment");
}
