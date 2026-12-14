// The unlock flow of the page: the enrolled device's tap that lets the service open the secret store.
//
// Order: begin, check the offered message, ask for the assertion, post it and get this passkey's
// copy back, open the copy with the assertion's PRF output, and post the package that it holds.
// The package is sealed to the service's key, so the page forwards it unread. The service
// answers with one word. A refusal or a lost answer ends the flow: the service refuses a second
// `begin`, so the person starts again from the console.

import { NoAnswer } from "./api.js";
import { fromB64url, toB64url } from "./bytes.js";
import { asBinding, isPromptFailure, isRefusal } from "./errortext.js";
import { deriveKeyPair, openCopy, prfSalt } from "./hpke.js";
import { deviceCheck, plainDigest } from "./message.js";
import { PageError, assertion } from "./webauthn.js";

const UNSEAL = { begin: "/v1/unseal/begin", finish: "/v1/unseal/finish", submit: "/v1/unseal/submit" };

/** The text key for each word that the service answers. */
export const ANSWER_TEXT = {
  unsealed: "unsealed", "already-unsealed": "alreadyUnsealed", sealed: "stillSealed",
  refused: "storeRefused", unknown: "unsealUnknown",
};

/** A request of the flow: a refusal and a lost answer each get their own text. */
async function send(env, path, body) {
  try {
    return await env.post(path, body);
  } catch (error) {
    if (error instanceof NoAnswer) throw new PageError("unsealNoAnswer");
    throw isRefusal(error) ? new PageError("unsealRefused") : error;
  }
}

/** The answer's word, or a `mismatch` for any other shape. */
function wordOf(answer) {
  const plain = answer !== null && typeof answer === "object" && !Array.isArray(answer);
  if (plain && Object.keys(answer).length === 1 && Object.hasOwn(ANSWER_TEXT, answer.result)) return answer.result;
  throw new PageError("mismatch");
}

/**
 * `env` holds `post`, `credentials`, `now`, `rpId` and `approve`, which resolves at the tap on "Unlock"
 * after a failed prompt (its argument is the failure to show). Returns the service's word.
 */
export async function runUnseal(env, session) {
  const begun = await send(env, UNSEAL.begin, { session });
  await asBinding(async () => deviceCheck(begun.message, begun.challenge, {
    purpose: "unseal", rpId: env.rpId, session, digest: await plainDigest("unseal"),
  }));
  let taken = null;
  while (!taken) {
    try {
      taken = await assertion({
        credentials: env.credentials, now: env.now, rpId: env.rpId, salt: await prfSalt(),
        challenge: fromB64url(begun.challenge), allowed: begun.options.map(fromB64url),
      });
    } catch (error) {
      if (!isPromptFailure(error)) throw error;
      await env.approve(error);
    }
  }
  if (!taken.prf) throw new PageError("missingOutput");
  const released = await send(env, UNSEAL.finish, { session, response: taken.response });
  if (typeof released?.copy !== "string") throw new PageError("mismatch");
  const opened = await openCopy(await deriveKeyPair(taken.prf), fromB64url(taken.response.raw_id), fromB64url(released.copy));
  try {
    return wordOf(await send(env, UNSEAL.submit, { session, package: toB64url(opened) }));
  } finally {
    opened.fill(0);
  }
}
