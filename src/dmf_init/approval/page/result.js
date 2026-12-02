// The new device's wait for the result (decision 124, cases 68 and 72).
//
// The page asks the service whether its own passkey is enrolled, on its own and with no tap. The
// numbers live here and nowhere else. One call is in flight at a time, and no call follows the
// answer `done`, a stop, the session's 10 minutes or a newer link. The answer holds one word, and
// the page claims no more than that word.

import { PageError } from "./webauthn.js";

export const RESULT_ASK = { everyMs: 5000, maxCalls: 120 };
export const SESSION_MS = 10 * 60 * 1000;
export const WAIT_HINT_MS = 60 * 1000; // after this long without an answer, a waiting screen says so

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
 * minutes pass. `budget` counts the calls and may be shared, so a session's calls stay within the
 * bound whatever starts. A refusal, and an answer that is neither `done` nor "not yet", change nothing:
 * after the bind the page holds no answer from the server that nothing was changed, so it shows
 * no text for them and asks again within the bound. Returns `{ stop }`.
 *
 * The approving screen's first call reuses this timer. It passes `call`, which makes the request,
 * and `finished`, which says whether an answer ends the wait. `onDone` receives that answer.
 */
export function watchResult({
  env, win, session, credentialId, isCurrent, startedAt, onDone, onEnded, budget = { calls: 0 },
  call = () => askResult(env, session, credentialId), finished = (answer) => answer === "done",
}) {
  let stopped = false;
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
  // An answer or a refusal that arrives after the 10 minutes ends the wait, whatever it says.
  const settled = (next) => (value) => {
    if (!alive()) return;
    if (left() <= 0) { end(); return; }
    next(value);
  };
  const later = () => { pending = win.setTimeout(ask, RESULT_ASK.everyMs); };
  const answered = (answer) => {
    if (finished(answer)) { stop(); onDone(answer); } else later();
  };
  function ask() {
    if (!alive()) return;
    if (left() <= 0) { end(); return; }
    if (budget.calls >= RESULT_ASK.maxCalls) return; // the 10 minutes' timer ends the wait
    budget.calls += 1;
    call().then(settled(answered), settled(later));
  }

  ender = win.setTimeout(end, Math.max(left(), 0));
  ask();
  return { stop };
}
