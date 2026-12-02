// A1's first call, `credential`. The new device may not have finished its steps yet, and the
// service refuses the call until it has (the plan's "A refusal at A1 can't be told apart"). So a
// refusal is no error here: the page asks again, on the result call's timer and within its bound
// (`RESULT_ASK`, `SESSION_MS` and the session's shared call budget), until the details arrive or
// the session's 10 minutes pass. The wait never settles when a newer link replaces the session.

import { WAIT_HINT_MS, watchResult } from "./result.js";
import { TEXT } from "./text.js";
import { PageError } from "./webauthn.js";

/** `screens` is the session's `Screens`. Resolves with the service's answer, or rejects at the 10 minutes. */
export function waitForDetails(screens, path, body) {
  const { win, env, status } = screens;
  return new Promise((resolve, reject) => {
    screens.show(TEXT.waitDetails);
    const hint = win.setTimeout(() => screens.show(TEXT.stillWaiting), WAIT_HINT_MS);
    const end = (settle, value) => { win.clearTimeout(hint); settle(value); };
    watchResult({
      env, win, session: screens.session, startedAt: screens.startedAt,
      isCurrent: screens.isCurrent, budget: screens.budget,
      call: () => env.post(path, body), finished: () => true,
      onDone: (answer) => { status.textContent = ""; end(resolve, answer); },
      onEnded: () => end(reject, new PageError("otherEnded")),
    });
  });
}
