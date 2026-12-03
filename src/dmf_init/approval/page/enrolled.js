// The enrolled device's side of a later enrollment, up to the copy.
//
// Order: fetch the pending credential once and keep it; show its fingerprint (computed from the
// kept credential ID, COSE key and session) and wait for the administrator to confirm that it
// matches the new device's; run G3's four checks on the kept values; begin `enroll-approve` and run
// the device check on its message; ask for the assertion; fetch again and refuse any changed value (decision
// 109). Nothing before the confirmation signs or sends anything but the read.
//
// The assertion goes to the service in the first request of `enroll-approve`. The service answers
// with this passkey's own copy and a one-time secret. The page opens that copy with this
// assertion's PRF output, seals the same keys to the new passkey's key, and sends the second
// request with the new copy and the secret. The secret and the opened keys live in memory only,
// and the page drops them after the second request or after any refusal. A refused second request
// ends the enrollment, because the secret is spent.

import { fromB64url, toB64url } from "./bytes.js";
import { checkBinding, readEvidence, sameCredential } from "./bindcheck.js";
import { fingerprint } from "./fingerprint.js";
import { deviceCheck } from "./message.js";
import { deriveKeyPair, openCopy, prfSalt, sealCopy } from "./hpke.js";
import { asBinding, isPromptFailure, isRefusal, postRefusing } from "./errortext.js";
import { PageError, assertion } from "./webauthn.js";

const ENROLL = {
  credential: "/v1/enroll/credential", begin: "/v1/enroll/begin", finish: "/v1/enroll/finish",
};

/** A request of the approving device: a refusal gets W12. */
const send = (env, path, body) => postRefusing(env, path, body, () => new PageError("refused"));

/**
 * Release this passkey's copy, make the new passkey's copy and post it. `taken` is the
 * assertion. `group` is the optional claim for the new passkey. The secret and the opened keys
 * stay in this function: both are cleared before it returns or throws.
 */
async function releaseAndSeal(env, session, kept, taken, group) {
  const held = { secret: null, keys: null };
  try {
    const released = await send(env, ENROLL.finish, {
      session, step: "enroll-approve", response: taken.response });
    if (released.result !== "released") throw new Error("the service didn't release the copy");
    held.secret = released.secret;
    const own = await deriveKeyPair(taken.prf);
    held.keys = await openCopy(own, fromB64url(taken.response.raw_id), fromB64url(released.copy));
    const made = await sealCopy(kept.pk, kept.credentialId, held.keys);
    try {
      const done = await env.post(ENROLL.finish, {
        session, step: "enroll-approve", registry_version: kept.version, copy: toB64url(made),
        secret: held.secret, ...(group ? { group } : {}),
      });
      if (done.result !== "done") throw new Error("the service didn't finish the enrollment");
    } catch (error) {
      if (isRefusal(error)) throw new PageError("abandoned");
      throw error;
    }
  } finally {
    held.keys?.fill(0);
    held.keys = held.secret = null;
  }
}

/** The approving device's assertion. No passkey at its prompt is W11 with the later-enrollment sentence. */
async function approvingAssertion(env, begun) {
  try {
    return await assertion({
      credentials: env.credentials, now: env.now, rpId: env.rpId, salt: await prfSalt(),
      challenge: fromB64url(begun.challenge), allowed: begun.options.map(fromB64url),
    });
  } catch (error) {
    if (error instanceof PageError && (error.key === "noPrompt" || error.key === "cancelled")) {
      throw new PageError("approveNoPasskey", error.errorName);
    }
    throw error;
  }
}

/**
 * `env` holds `post`, `credentials`, `now`, `rpId`, `origin` and `confirm`, which shows the
 * fingerprint and resolves true when the administrator says it matches, `approve`, which resolves
 * when the administrator taps "Approve" (its argument is the error of a failed prompt to show), and optionally `group`
 * (`"new"` or an existing group the service listed), and `waitForCredential`, which makes the first
 * `credential` call. Returns `{ groups }`.
 */
export async function runEnrolled(env, session) {
  // The first call may repeat while the new device finishes its steps: `env.waitForCredential`
  // takes the place of `env.post` for it. Every later call goes straight to `env.post`.
  const firstCall = env.waitForCredential ?? env.post;
  const first = await firstCall(ENROLL.credential, { session });
  // A failed check of the service's values is W10. Up to here the page has sent only the
  // credential read, which may repeat.
  const kept = await asBinding(() => readEvidence(first));
  const shown = await fingerprint(kept.credentialId, kept.point, session);
  if (!(await env.confirm(shown))) throw new PageError("differ");
  // The kept values are checked before anything is begun, against the registry version they
  // were bound at. `begin` must then offer that same version, which the device check pins.
  await asBinding(() => checkBinding(kept, { rpId: env.rpId, origin: env.origin, session, currentVersion: kept.version }));
  await env.approve(); // A2: no `begin` and no prompt before the tap
  const begun = await send(env, ENROLL.begin, { session, step: "enroll-approve" });
  await asBinding(() => deviceCheck(begun.message, begun.challenge, {
    purpose: "enroll-approve", rpId: env.rpId, session, registryVersion: kept.version,
    credentialId: kept.credentialId, recipient: kept.message.recipient,
  }));
  // A failed prompt shows its text and waits for a tap. The checked offer stays: the service refuses a second `begin`.
  let taken = null;
  while (!taken) {
    try {
      taken = await approvingAssertion(env, begun);
    } catch (error) {
      if (!isPromptFailure(error)) throw error;
      await env.approve(error);
    }
  }
  if (!taken.prf) throw new PageError("missingOutput");
  const again = await send(env, ENROLL.credential, { session });
  await asBinding(() => sameCredential(kept, readEvidence(again)));
  await releaseAndSeal(env, session, kept, taken, env.group);
  return { groups: begun.groups };
}
