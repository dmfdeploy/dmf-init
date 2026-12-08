// The enrolled device's side of a later enrollment, up to the copy.
//
// Order: fetch the pending credential once and keep it; show its fingerprint (computed from the
// kept credential ID, COSE key and session) and wait for the administrator to confirm that it
// matches the new device's; run the four checks of `checkBinding` on the kept values; begin `enroll-approve` and run
// the device check on its message; ask for the assertion; fetch again and refuse any changed value.
// Nothing before the confirmation signs or sends anything but the read.
//
// The assertion goes to the service in the first request of `enroll-approve`. The service answers
// with this passkey's own copy and a one-time secret. The page opens that copy with this
// assertion's PRF output, seals the same keys to the new passkey's key, and sends the second
// request with the new copy and the secret. The page wipes the opened keys as soon as it has sealed
// the new copy. It keeps the secret and the second request's body in memory only, until `done`, a
// refused second send, the session's 10 minutes by its own clock or a newer link ends the flow.
//
// The page checks at each step (`env.over`): before the release request, after the release answer, after the seal, before each
// second send and before each result call. If the 10 minutes have passed or a newer link replaced
// the session, it wipes what it holds and sends nothing. From the second send on, `env.within` also
// races each request against that end, so a call in flight ends the flow at once, and a late answer
// changes nothing.
//
// A lost answer or "not finished" waits for a tap (`env.tryAgain`). The tap asks the result call
// first, and sends the same body again only after "not yet". A refused second send spends the
// secret: the page drops the body and the secret, and asks the result call once more.

import { fromB64url, toB64url } from "./bytes.js";
import { checkBinding, readEvidence, sameCredential } from "./bindcheck.js";
import { fingerprint } from "./fingerprint.js";
import { deviceCheck } from "./message.js";
import { deriveKeyPair, openCopy, prfSalt, sealCopy } from "./hpke.js";
import { NoAnswer, Refused } from "./api.js";
import { asBinding, isPromptFailure, isRefusal, postRefusing } from "./errortext.js";
import { askResult } from "./result.js";
import { PageError, assertion } from "./webauthn.js";

const ENROLL = {
  credential: "/v1/enroll/credential", begin: "/v1/enroll/begin", finish: "/v1/enroll/finish",
};

/** A request of the approving device: a refusal gets W12. */
const send = (env, path, body) => postRefusing(env, path, body, () => new PageError("refused"));

/** `call` raced against the end of the session's 10 minutes and a newer link, when the page gives `env.within`. */
const within = (env, call) => (env.within ? env.within(call) : call);

/** Stop at a step boundary, before the second send, when the session's 10 minutes have passed or a newer link replaced it. */
const over = (env) => { const end = env.over?.(); if (end) throw end; };

/** The second request. A refusal is `abandoned`, "not finished" is `removePending`, and a lost answer stays a `NoAnswer`. */
async function sendCopy(env, body) {
  try {
    over(env);
    const answer = await within(env, env.post(ENROLL.finish, body));
    if (answer.result === "done") return;
    throw answer.result === "unknown" ? new PageError("removePending") : new Error("the service didn't finish the enrollment");
  } catch (error) {
    throw isRefusal(error) ? new PageError("abandoned") : error;
  }
}

/** A failure after which a tap can try again: a lost answer, or "not finished". */
const open = (error) => error instanceof NoAnswer || (error instanceof PageError && error.key === "removePending");

/** Ask the result call once. A refusal or a lost answer comes back as a value, and any other error throws. */
const asked = (check) => check().catch((error) => { if (error instanceof Refused) return error; throw error; });

/** The secret is spent. Drop it and the body, and ask once: `done` is success, a lost answer waits for a tap that only checks, and the rest is `abandoned`. */
async function afterRefusal(held, check) {
  held.body = held.secret = null;
  const answer = await asked(check);
  if (answer === "done") return null;
  return answer instanceof NoAnswer ? answer : new PageError("abandoned");
}

/** Send the kept body. Returns null after `done`, or the failure to show. */
async function sendKept(env, held, check) {
  try {
    await sendCopy(env, held.body);
    return null;
  } catch (error) {
    if (open(error)) return error;
    if (error instanceof PageError && error.key === "abandoned") return afterRefusal(held, check);
    throw error;
  }
}

/** A tap on "Try again": check first, send the kept body only after "not yet". At most two result calls. */
async function tap(env, held, check) {
  const answer = await asked(check);
  if (answer === "done") return null;
  if (answer === "not-yet" && held.body) return sendKept(env, held, check);
  if (answer instanceof NoAnswer) return answer;
  if (answer instanceof Refused && held.body) return new PageError("refused");
  return new PageError("abandoned");
}

/** Send the second request, then wait for a tap after each lost answer or "not finished" until the result is known. */
async function finishCopy(env, session, kept, held) {
  const check = async () => {
    over(env); // no result request once the 10 minutes have passed or a newer link replaced the session
    return within(env, askResult(env, session, toB64url(kept.credentialId)));
  };
  let failure = await sendKept(env, held, check);
  while (failure) {
    if (!env.tryAgain || !open(failure)) throw failure;
    await within(env, env.tryAgain(failure));
    failure = await tap(env, held, check);
  }
}

/**
 * Release this passkey's copy, make the new passkey's copy and post it. `taken` is the
 * assertion. `group` is the optional claim for the new passkey. The secret, the opened keys and
 * the second request's body stay in this function: all are cleared before it returns or throws.
 */
async function releaseAndSeal(env, session, kept, taken, group) {
  const held = { secret: null, keys: null, body: null };
  try {
    over(env); // no release request once the 10 minutes have passed or a newer link replaced the session
    const released = await send(env, ENROLL.finish, {
      session, step: "enroll-approve", response: taken.response });
    if (released.result !== "released") throw new Error("the service didn't release the copy");
    held.secret = released.secret;
    over(env);
    const own = await deriveKeyPair(taken.prf);
    held.keys = await openCopy(own, fromB64url(taken.response.raw_id), fromB64url(released.copy));
    const made = await sealCopy(kept.pk, kept.credentialId, held.keys);
    held.keys.fill(0); // sealed: no retry needs the opened keys
    over(env);
    held.body = {
      session, step: "enroll-approve", registry_version: kept.version, copy: toB64url(made),
      secret: held.secret, ...(group ? { group } : {}),
    };
    await finishCopy(env, session, kept, held);
  } finally {
    held.keys?.fill(0);
    held.keys = held.secret = held.body = null;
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
 * (`"new"` or an existing group the service listed), `waitForCredential`, which makes the first
 * `credential` call, and optionally `over`, which returns the error that ends the flow at a step boundary (or nothing), `within`, which races a call against the end of the session (it rejects with the end's error), and `tryAgain`, which resolves at a tap on "Try again" (its argument
 * is the failure to show). Returns `{ groups }`.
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
