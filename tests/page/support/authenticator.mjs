// A fake platform authenticator for the page's tests: it plays `navigator.credentials` with real
// ES256 keys and the byte formats a verifier reads (authenticator data, attestation `none`).
// Test code only. Options choose what a browser does: where the PRF output appears, which
// attachment and algorithm it reports, and how a call fails.

import { concat, fromB64url, sha256, toB64url, utf8 } from "../../../src/dmf_init/approval/page/bytes.js";

const cborHead = (major, value) => (value < 24 ? [major << 5 | value] : [major << 5 | 24, value]);
const cbor = {
  bytes: (raw) => concat(cborHead(2, raw.length), raw),
  text: (text) => concat(cborHead(3, text.length), utf8(text)),
  map: (...pairs) => concat(cborHead(5, pairs.length), ...pairs.flat()),
};

function derInteger(raw) {
  const first = raw.findIndex((byte) => byte !== 0);
  let value = raw.slice(first === -1 ? 31 : first);
  if (value[0] & 0x80) value = concat([0], value);
  return concat([2, value.length], value);
}

const toDer = (raw) => {
  const body = concat(derInteger(raw.subarray(0, 32)), derInteger(raw.subarray(32)));
  return concat([0x30, body.length], body);
};

/** A signing key: generated, or imported from a private JWK. Returns its SPKI and COSE bytes. */
export async function makeKey(jwk) {
  const curve = { name: "ECDSA", namedCurve: "P-256" };
  const full = jwk ?? await crypto.subtle.exportKey("jwk", (await crypto.subtle.generateKey(curve, true, ["sign"])).privateKey);
  const privateKey = await crypto.subtle.importKey("jwk", full, curve, false, ["sign"]);
  const x = fromB64url(full.x);
  const y = fromB64url(full.y);
  const spki = concat(Uint8Array.from([0x30, 0x59, 0x30, 0x13, 6, 7, 0x2a, 0x86, 0x48, 0xce, 0x3d, 2, 1, 6, 8, 0x2a,
    0x86, 0x48, 0xce, 0x3d, 3, 1, 7, 3, 0x42, 0]), [4], x, y);
  const cose = concat([0xa5, 1, 2, 3, 0x26, 0x20, 1, 0x21, 0x58, 0x20], x, [0x22, 0x58, 0x20], y);
  return { privateKey, spki, cose };
}

/**
 * `options`: `origin`, `rpId`, `credentialId` (bytes), `key` (from makeKey), `registrationPrf`
 * ("output", "enabled" or "none"), `assertionPrf` (bool), `attachment`, `algorithm`, `failWith`
 * (a function of ("create"|"get", callNumber) that returns an Error or null), `flags`.
 */
export function fakeCredentials(options) {
  const calls = { create: [], get: [] };
  const prfFor = async (salt) => sha256(concat(utf8("prf"), options.credentialId, salt));
  const clientData = (type, challenge) => utf8(JSON.stringify({
    type, challenge: toB64url(new Uint8Array(challenge)), origin: options.origin, crossOrigin: false }));
  const fail = (kind) => {
    const error = options.failWith?.(kind, calls[kind].length);
    if (error) throw error;
  };
  return {
    calls,
    async create({ publicKey }) {
      calls.create.push(publicKey);
      fail("create");
      const rpHash = await sha256(utf8(options.rpId));
      const id = options.credentialId;
      const authData = concat(rpHash, [0x45, 0, 0, 0, 0], new Uint8Array(16), [0, id.length], id, options.key.cose);
      const attestation = cbor.map([cbor.text("fmt"), cbor.text("none")], [cbor.text("attStmt"), cbor.map()],
        [cbor.text("authData"), cbor.bytes(authData)]);
      const salt = publicKey.extensions.prf.eval.first;
      const prf = { enabled: options.registrationPrf !== "none" };
      if (options.registrationPrf === "output") prf.results = { first: (await prfFor(salt)).buffer };
      return {
        rawId: id.buffer, authenticatorAttachment: "attachment" in options ? options.attachment : "platform",
        getClientExtensionResults: () => ({ prf }),
        response: {
          clientDataJSON: clientData("webauthn.create", publicKey.challenge).buffer,
          attestationObject: attestation.buffer, getPublicKeyAlgorithm: () => options.algorithm ?? -7,
          getPublicKey: () => options.key.spki.buffer,
        },
      };
    },
    async get({ publicKey }) {
      calls.get.push(publicKey);
      fail("get");
      const data = concat(await sha256(utf8(options.rpId)), [options.flags ?? 0x05, 0, 0, 0, 1]);
      const client = clientData("webauthn.get", publicKey.challenge);
      const signed = concat(data, await sha256(client));
      const raw = new Uint8Array(await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, options.key.privateKey, signed));
      const salt = publicKey.extensions.prf.eval.first;
      const prf = options.assertionPrf === false ? {} : { results: { first: (await prfFor(salt)).buffer } };
      return {
        rawId: options.credentialId.buffer, authenticatorAttachment: "attachment" in options ? options.attachment : "platform",
        getClientExtensionResults: () => ({ prf }),
        response: { clientDataJSON: client.buffer, authenticatorData: data.buffer, signature: toDer(raw).buffer },
      };
    },
  };
}
