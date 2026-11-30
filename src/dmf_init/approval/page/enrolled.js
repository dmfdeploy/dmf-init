// The enrolled device's side of a later enrollment, up to the copy.
//
// Order: fetch the pending credential once and keep it; show its fingerprint (computed from the
// kept credential ID, COSE key and session) and wait for the administrator to confirm that it
// matches the new device's; run G3's four checks on the kept values; begin `enroll-approve` and run
// the device check on its message; ask for the assertion; fetch again and refuse any changed value (decision
// 109). Nothing before the confirmation signs or sends anything but the read.
//
// KNOWN GAP, marked here only: the last step, opening this passkey's own copy and sealing the
// recovery keys to the new key, needs the service to release that copy after the assertion. No
// route does that yet, so `releaseAndSeal` stops with a plain message and makes no copy.

import { fromB64url } from "./bytes.js";
import { checkBinding, readEvidence, sameCredential } from "./bindcheck.js";
import { fingerprint } from "./fingerprint.js";
import { deviceCheck } from "./message.js";
import { prfSalt } from "./hpke.js";
import { PageError, assertion } from "./webauthn.js";

const ENROLL = { credential: "/v1/enroll/credential", begin: "/v1/enroll/begin" };

/** The gap: no route releases the enrolled passkey's own copy, so no copy is made. */
function releaseAndSeal() {
  throw new PageError("parked");
}

/**
 * `env` holds `post`, `credentials`, `now`, `rpId`, `origin` and `confirm`, which shows the
 * fingerprint and resolves true when the administrator says it matches. Returns `{ groups }`.
 */
export async function runEnrolled(env, session) {
  const kept = readEvidence(await env.post(ENROLL.credential, { session }));
  const shown = await fingerprint(kept.credentialId, kept.point, session);
  if (!(await env.confirm(shown))) throw new PageError("declined");
  // The kept values are checked before anything is begun, against the registry version they
  // were bound at. `begin` must then offer that same version, which the device check pins.
  await checkBinding(kept, { rpId: env.rpId, origin: env.origin, session, currentVersion: kept.version });
  const begun = await env.post(ENROLL.begin, { session, step: "enroll-approve" });
  await deviceCheck(begun.message, begun.challenge, {
    purpose: "enroll-approve", rpId: env.rpId, session, registryVersion: kept.version,
    credentialId: kept.credentialId, recipient: kept.message.recipient,
  });
  const taken = await assertion({
    credentials: env.credentials, now: env.now, rpId: env.rpId, salt: await prfSalt(),
    challenge: fromB64url(begun.challenge), allowed: begun.options.map(fromB64url),
  });
  if (!taken.prf) throw new PageError("missingOutput");
  sameCredential(kept, readEvidence(await env.post(ENROLL.credential, { session })));
  releaseAndSeal();
  return { groups: begun.groups };
}
