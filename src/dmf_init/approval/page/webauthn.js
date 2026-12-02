// The page's WebAuthn calls and what it refuses (decisions 104 and 106, cases 35 and 36).
//
// Registration asks for a passkey on this device only: `platform` attachment, the
// `client-device` hint, user verification, ES256 alone and attestation `none`. Assertion steers
// with `internal` transports. All of that is advisory, so the page also refuses a result that
// doesn't report `platform`, an algorithm other than ES256, and a device without the PRF
// feature. A call that fails shows one plain message, never a bare error name.

import { toB64url } from "./bytes.js";
import { pointFromSpki } from "./fingerprint.js";

export class PageError extends Error {
  constructor(key, errorName = null) {
    super(key);
    this.key = key; // a key of TEXT
    // The name of the browser's error, kept so the page and its tests can tell one error from
    // another. Nothing shows it, logs it, stores it or sends it.
    this.errorName = errorName;
  }
}

const NO_PROMPT_MS = 1000; // a `NotAllowedError` within this time gets the words for "nothing happened" (W8)
const TIMEOUT_MS = 120000;

/**
 * The message key for a failed call. `elapsed` is the milliseconds the call took. `listed` is
 * true when the call sent an excluded list. Only then is `InvalidStateError` the list's error
 * (W17, case 74); with no list it is any other failure.
 */
export function describeFailure(error, elapsed, listed = false) {
  if (error instanceof PageError) return error.key;
  if (listed && error?.name === "InvalidStateError") return "secondPasskey";
  if (error?.name === "NotAllowedError") return elapsed < NO_PROMPT_MS ? "noPrompt" : "cancelled";
  return "failed";
}

async function guarded(now, call, listed = false) {
  const start = now();
  try {
    return await call();
  } catch (error) {
    const name = typeof error?.name === "string" ? error.name : null;
    throw new PageError(describeFailure(error, now() - start, listed), name);
  }
}

const bytesOf = (buffer) => new Uint8Array(buffer);

/** The 32-byte PRF output of a result, or null. */
function prfOutput(result) {
  const first = result.getClientExtensionResults().prf?.results?.first;
  return first && first.byteLength === 32 ? bytesOf(first) : null;
}

function requirePlatform(result) {
  if (result.authenticatorAttachment !== "platform") throw new PageError("attachment");
}

const steer = { hints: ["client-device"], timeout: TIMEOUT_MS };

/**
 * Make a passkey on this device. Returns the values the service and the fingerprint need.
 * `label` is the name to show for the passkey. `exclude`, when given, is a list of credential
 * IDs (bytes) that the page passes to the create call unchanged, in order (decision 134).
 */
export async function register({ credentials, now, rpId, challenge, salt, label, exclude }) {
  const publicKey = {
    ...steer, rp: { id: rpId, name: "DMF approval" }, challenge,
    user: { id: crypto.getRandomValues(new Uint8Array(16)), name: label, displayName: label },
    pubKeyCredParams: [{ type: "public-key", alg: -7 }],
    authenticatorSelection: { authenticatorAttachment: "platform", residentKey: "required", userVerification: "required" },
    attestation: "none", extensions: { prf: { eval: { first: salt } } },
    ...(exclude ? { excludeCredentials: exclude.map((id) => ({ type: "public-key", id })) } : {}),
  };
  const result = await guarded(now, () => credentials.create({ publicKey }), Boolean(exclude));
  requirePlatform(result);
  const prf = result.getClientExtensionResults().prf;
  if (!prf?.enabled && !prf?.results) throw new PageError("noPrf");
  if (result.response.getPublicKeyAlgorithm() !== -7) throw new PageError("algorithm");
  let point;
  try {
    point = pointFromSpki(bytesOf(result.response.getPublicKey()));
  } catch {
    throw new PageError("algorithm");
  }
  return {
    credentialId: bytesOf(result.rawId), point, prf: prfOutput(result),
    response: {
      raw_id: toB64url(bytesOf(result.rawId)),
      client_data_json: toB64url(bytesOf(result.response.clientDataJSON)),
      attestation_object: toB64url(bytesOf(result.response.attestationObject)),
    },
  };
}

/** An assertion of `challenge` by one of `allowed`, with the PRF input. */
export async function assertion({ credentials, now, rpId, challenge, allowed, salt }) {
  const publicKey = {
    ...steer, rpId, challenge, userVerification: "required",
    allowCredentials: allowed.map((id) => ({ type: "public-key", id, transports: ["internal"] })),
    extensions: { prf: { eval: { first: salt } } },
  };
  const result = await guarded(now, () => credentials.get({ publicKey }));
  requirePlatform(result);
  return {
    prf: prfOutput(result),
    response: {
      raw_id: toB64url(bytesOf(result.rawId)),
      client_data_json: toB64url(bytesOf(result.response.clientDataJSON)),
      authenticator_data: toB64url(bytesOf(result.response.authenticatorData)),
      signature: toB64url(bytesOf(result.response.signature)),
    },
  };
}
