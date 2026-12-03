// The new device's side of an enrollment: `register`, the PRF output, `bind`, the fingerprint.
//
// One flow serves a first enrollment (with the installer's code) and a later one. The PRF output
// comes from the registration when it is there. Otherwise the page asks for one assertion after
// `register` has passed and before `bind`, on its own screen, and takes the output from it. That
// assertion is never sent to the service. With no 32-byte output, the pending passkey is
// discarded, the page says so and makes no `bind` call (case 35). Before it calls WebAuthn for
// `bind`, the page runs G3's device check on the message and challenge the service sent. The
// fingerprint is computed from this device's own registration result and the session it opened,
// and it is shown for the administrator to compare (decisions 98, 109 and 110).

import { RegisterRefused, asBinding, postRefusing } from "./errortext.js";
import { fromB64url, toB64url } from "./bytes.js";
import { fingerprint } from "./fingerprint.js";
import { deviceCheck, encode, challengeOf } from "./message.js";
import { checkLabel } from "./label.js";
import { PageError, assertion, register } from "./webauthn.js";
import { deriveKeyPair, keyDigest, prfSalt } from "./hpke.js";

const ENROLL = { begin: "/v1/enroll/begin", finish: "/v1/enroll/finish" };

async function checkRegisterOffer(offer, env, session) {
  const { message, challenge } = offer;
  const fits = message.purpose === "register" && message.rp_id === env.rpId && message.session === session
    && toB64url(await challengeOf(message)) === challenge;
  if (!fits) throw new PageError("mismatch");
  encode(message);
}

/** One request of the register step: a refusal gets W3. */
const registerPost = (env, path, body) => postRefusing(env, path, body, () => new RegisterRefused("refused"));

/** True only for the service's whole `in-use` answer: the one key `label`, with the word `in-use`. */
const isInUse = (answer) => answer !== null && typeof answer === "object"
  && Object.keys(answer).length === 1 && answer.label === "in-use";

/** The excluded list of a register answer as bytes, or undefined when the answer has none. */
function excludedList(begun) {
  if (!("exclude" in begun)) return undefined;
  if (!Array.isArray(begun.exclude)) throw new PageError("mismatch");
  try {
    return begun.exclude.map(fromB64url);
  } catch {
    throw new PageError("mismatch");
  }
}

/** The one assertion that gives the output when the registration gave none. Nothing is sent. */
async function assertedOutput(env, registered, salt) {
  const taken = await assertion({
    credentials: env.credentials, now: env.now, rpId: env.rpId, salt,
    challenge: crypto.getRandomValues(new Uint8Array(32)), allowed: [registered.credentialId],
  });
  if (!taken.prf) throw new PageError("missingOutput");
  return taken.prf;
}

/**
 * Run the new device's steps up to the end of `register`. `env` holds `post`, `credentials`, `now`
 * and `rpId`. `code` is the installer's code for a first enrollment, or empty. `label` is the name
 * for the new passkey: a name outside the rule stops the flow before `begin`, and a name in use
 * stops it after `begin`. Each screen-lock prompt after that waits for its own call (decision 126).
 * Returns `{ hasOutput, takeOutput, bind }`. `hasOutput` is true when the registration gave the
 * output. `takeOutput` is N1b's stage: one assertion for it, sent nowhere. `bind` is N2's stage and
 * returns `{ fingerprint, credentialId }`: the fingerprint text, and the new passkey's credential
 * ID (base64url) for the result call. The ID stays in memory and is shown nowhere. A call of
 * `takeOutput` or `bind` that fails at its prompt can be made again: `bind` keeps the offer that
 * passed its device check, because the service refuses a second `begin` for this step.
 */
export async function runNewDevice(env, session, code, label) {
  const name = checkLabel(label);
  const salt = await prfSalt();
  const begun = await registerPost(env, ENROLL.begin, { session, step: "register", label: name, ...(code ? { code } : {}) });
  if (isInUse(begun)) throw new PageError("labelInUse"); // no passkey is made for a name in use (decision 147)
  await checkRegisterOffer(begun, env, session);
  const exclude = excludedList(begun);
  const registered = await register({
    credentials: env.credentials, now: env.now, rpId: env.rpId, salt, label: name, exclude,
    challenge: fromB64url(begun.challenge),
  });
  await registerPost(env, ENROLL.finish, { session, step: "register", label: name, response: registered.response });
  let output = registered.prf;
  let checked = null; // the bind offer, once it has passed the device check
  return {
    hasOutput: Boolean(output),
    takeOutput: async () => { output = await assertedOutput(env, registered, salt); },
    bind: async () => {
      if (!checked) {
        const pair = await deriveKeyPair(output);
        const offer = await env.post(ENROLL.begin, { session, step: "bind", pk: toB64url(pair.pk) });
        await asBinding(async () => deviceCheck(offer.message, offer.challenge, {
          purpose: "bind", rpId: env.rpId, session, registryVersion: begun.message.registry_version,
          credentialId: registered.credentialId, recipient: await keyDigest(pair.pk),
        }));
        checked = offer;
      }
      const signed = await assertion({
        credentials: env.credentials, now: env.now, rpId: env.rpId, salt,
        challenge: fromB64url(checked.challenge), allowed: [registered.credentialId],
      });
      await env.post(ENROLL.finish, { session, step: "bind", response: signed.response });
      return {
        fingerprint: await fingerprint(registered.credentialId, registered.point, session),
        credentialId: toB64url(registered.credentialId),
      };
    },
  };
}
