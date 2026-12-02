// The new device's wait for the result (decision 124, cases 68 and 72).
//
// The page asks the service whether its own passkey is enrolled, on its own and with no tap. The
// numbers live here and nowhere else. One call is in flight at a time, and no call follows the
// answer `done`, a stop, the session's 10 minutes or a newer link. The answer holds one word, and
// the page claims no more than that word.

import { PageError } from "./webauthn.js";

export const RESULT_ASK = { everyMs: 5000, maxCalls: 120 };
export const SESSION_MS = 10 * 60 * 1000;

const RESULT = "/v1/enroll/result";

/**
 * Ask once. Sends the session and the new passkey's credential ID (base64url) and nothing else.
 * Returns "done" or "not-yet". Any other answer is a `PageError("mismatch")`. A `Refused` error
 * from `env.post` passes through unchanged.
 */
export async function askResult(env, session, credentialId) {
  const answer = await env.post(RESULT, { session, credential: credentialId });
  const plain = answer !== null && typeof answer === "object" && !Array.isArray(answer);
  if (plain && Object.keys(answer).length === 1 && (answer.result === "done" || answer.result === "not-yet")) {
    return answer.result;
  }
  throw new PageError("mismatch");
}

/**
 * Ask on a timer until `onDone`, `stop()`, the session's end or a newer link. `startedAt` is the
 * page's clock (`win.performance.now()`) when it read the link. `onEnded` runs once when the 10
 * minutes pass. `onFailed(error)` runs for an answer that is neither `done` nor "not yet": the
 * page stops asking then. A refusal changes nothing: the page asks again within the bound.
 * Returns `{ stop }`.
 */
export function watchResult({ env, win, session, credentialId, isCurrent, startedAt, onDone, onEnded, onFailed }) {
  let stopped = false;
  let calls = 0;
  let pending = null;
  let ender = null;
  const left = () => SESSION_MS - (win.performance.now() - startedAt);
  const stop = () => { stopped = true; win.clearTimeout(pending); win.clearTimeout(ender); };
  const alive = () => !stopped && isCurrent();

  const end = () => {
    if (!alive()) return;
    stop();
    onEnded();
  };
  const later = () => { if (alive()) pending = win.setTimeout(ask, RESULT_ASK.everyMs); };
  const answered = (answer) => {
    if (!alive()) return;
    if (answer === "done") { stop(); onDone(); } else later();
  };
  const failed = (error) => {
    if (!alive()) return;
    if (error instanceof PageError) { stop(); onFailed(error); } else later(); // a refusal: ask again
  };
  function ask() {
    if (!alive()) return;
    if (left() <= 0) { end(); return; }
    if (calls >= RESULT_ASK.maxCalls) return; // the 10 minutes' timer ends the wait
    calls += 1;
    askResult(env, session, credentialId).then(answered, failed);
  }

  ender = win.setTimeout(end, Math.max(left(), 0));
  ask();
  return { stop };
}
