// The copy format: its frozen key, suite and layout, built on WebCrypto and nothing else.
//
// The PRF output (32 bytes) gives the private key by RFC 9180 `DeriveKeyPair` for KEM 0x0020.
// A copy is HPKE base mode, DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, AES-256-GCM, one seal at
// sequence 0, with `info` "dmf-copy-v1" and the associated data 0x01 followed by the credential
// ID. The layout is 0x01, `enc` (32 bytes), then the ciphertext and tag. The HKDF steps are
// written out with HMAC so that the extract and expand halves can be used apart, as the RFC does.

import { concat, sha256, toB64url, utf8 } from "./bytes.js";

const KEM_SUITE = concat(utf8("KEM"), [0, 0x20]);
const COPY_VERSION = 1;
const COPY_LENGTHS = [50, 4096];
// Bytes a copy adds to its plaintext: the version byte, `enc` and the AES-GCM tag.
const COPY_OVERHEAD = 1 + 32 + 16;
const MAX_PLAINTEXT = COPY_LENGTHS[1] - COPY_OVERHEAD;
const PKCS8_X25519 = Uint8Array.from([0x30, 0x2e, 2, 1, 0, 0x30, 5, 6, 3, 0x2b, 0x65, 0x6e, 4, 0x22, 4, 0x20]);
const BASE_POINT = Uint8Array.from([9, ...new Array(31).fill(0)]);
const INFO = utf8("dmf-copy-v1");

// An empty HKDF salt is HashLen zero bytes (RFC 5869), and WebCrypto refuses an empty HMAC key.
const hmac = async (key, data) => {
  const imported = await crypto.subtle.importKey("raw", key.length ? key : new Uint8Array(32), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", imported, data));
};

const labeledExtract = (suite, salt, label, ikm) =>
  hmac(salt, concat(utf8("HPKE-v1"), suite, utf8(label), ikm));

/** `LabeledExpand` for at most 32 bytes: one HMAC block. */
const labeledExpand = async (suite, prk, label, info, length) => {
  const labeled = concat([length >> 8, length & 255], utf8("HPKE-v1"), suite, utf8(label), info);
  return (await hmac(prk, concat(labeled, [1]))).subarray(0, length);
};

export const prfSalt = () => sha256(utf8("dmf-copy-prf-v1"));

const x25519 = async (secret, publicKey) => {
  const bits = await crypto.subtle.deriveBits({ name: "X25519", public: publicKey }, secret, 256);
  return new Uint8Array(bits);
};
const publicKeyOf = (raw) => crypto.subtle.importKey("raw", raw, { name: "X25519" }, false, []);
const secretKeyOf = (raw) => crypto.subtle.importKey(
  "pkcs8", concat(PKCS8_X25519, raw), { name: "X25519" }, false, ["deriveBits"]);

/** The 32 bytes of `sk` for a PRF output. */
export async function deriveSecret(prfOutput) {
  if (prfOutput.length !== 32) throw new Error("the PRF output must be exactly 32 bytes");
  const prk = await labeledExtract(KEM_SUITE, new Uint8Array(0), "dkp_prk", prfOutput);
  return labeledExpand(KEM_SUITE, prk, "sk", new Uint8Array(0), 32);
}

/** `sk` as a key that can only derive bits, with its 32-byte public key `pk`. */
export async function deriveKeyPair(prfOutput) {
  const raw = await deriveSecret(prfOutput);
  const secret = await secretKeyOf(raw);
  return { secret, pk: await x25519(secret, await publicKeyOf(BASE_POINT)) };
}

export const keyDigest = (pk) => sha256(pk).then(toB64url);

/** The KEM's `ExtractAndExpand`: the shared secret of a Diffie-Hellman output. */
export async function kemSecret(dh, enc, pkR) {
  if (dh.every((byte) => byte === 0)) throw new Error("the shared secret is all zero");
  const prk = await labeledExtract(KEM_SUITE, new Uint8Array(0), "eae_prk", dh);
  return labeledExpand(KEM_SUITE, prk, "shared_secret", concat(enc, pkR), 32);
}

/** The key schedule of RFC 9180, base mode. The AEAD is a parameter so a published vector runs. */
export async function keySchedule(sharedSecret, info, aead = { id: 2, keyLength: 32 }) {
  const suite = concat(utf8("HPKE"), [0, 0x20, 0, 1, 0, aead.id]);
  const none = new Uint8Array(0);
  const context = concat([0], await labeledExtract(suite, none, "psk_id_hash", none),
    await labeledExtract(suite, none, "info_hash", info));
  const secret = await labeledExtract(suite, sharedSecret, "secret", none);
  return {
    key: await labeledExpand(suite, secret, "key", context, aead.keyLength),
    nonce: await labeledExpand(suite, secret, "base_nonce", context, 12),
  };
}

const aeadKey = (raw) => crypto.subtle.importKey("raw", raw, { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
export const copyAad = (credentialId) => concat([COPY_VERSION], credentialId);

/** The KEM's `Encap` with a given ephemeral `sk`: the `enc` and the shared secret. */
export async function encapsulate(ephemeral, pkR) {
  const eph = await secretKeyOf(ephemeral);
  const enc = await x25519(eph, await publicKeyOf(BASE_POINT));
  const dh = await x25519(eph, await publicKeyOf(pkR));
  return { enc, shared: await kemSecret(dh, enc, pkR) };
}

/**
 * The copy of `plaintext` for `pk`. `ephemeral` (32 bytes of the ephemeral `sk`) is for test
 * vectors only: a real seal draws a fresh one from the random source.
 */
export async function sealCopy(pk, credentialId, plaintext, ephemeral) {
  if (pk.length !== 32 || plaintext.length === 0) throw new Error("a copy needs a 32-byte key and a plaintext");
  if (plaintext.length > MAX_PLAINTEXT) throw new Error(`a copy holds at most ${MAX_PLAINTEXT} bytes of plaintext`);
  const { enc, shared } = await encapsulate(ephemeral ?? crypto.getRandomValues(new Uint8Array(32)), pk);
  const { key, nonce } = await keySchedule(shared, INFO);
  const params = { name: "AES-GCM", iv: nonce, additionalData: copyAad(credentialId) };
  const sealed = new Uint8Array(await crypto.subtle.encrypt(params, await aeadKey(key), plaintext));
  return concat([COPY_VERSION], enc, sealed);
}

/** The plaintext of a copy. A version or length outside the format's is refused before decryption. */
export async function openCopy(pair, credentialId, copy) {
  if (copy[0] !== COPY_VERSION || copy.length < COPY_LENGTHS[0] || copy.length > COPY_LENGTHS[1]) {
    throw new Error("the copy has another version or length");
  }
  const enc = copy.subarray(1, 33);
  const dh = await x25519(pair.secret, await publicKeyOf(enc));
  const { key, nonce } = await keySchedule(await kemSecret(dh, enc, pair.pk), INFO);
  const params = { name: "AES-GCM", iv: nonce, additionalData: copyAad(credentialId) };
  return new Uint8Array(await crypto.subtle.decrypt(params, await aeadKey(key), copy.subarray(33)));
}
