// Stand-ins and helpers for the screens that wait for a tap before a screen-lock prompt: N1b, N2
// and A2. The sentences, buttons and wait texts are the plan's, word for word.

import { until } from "./wait.mjs";

export const N1B = {
  sentence: "This browser didn't return what the page needs when it made the passkey, so one more prompt asks for "
    + "your screen lock.",
  button: "Confirm", wait: "Confirm with your screen lock when asked.",
};
export const N2 = {
  sentence: "The next prompt asks for your screen lock to confirm the new passkey for this session.",
  button: "Confirm", wait: "Confirming. Confirm with your screen lock when asked.",
};
export const A2 = {
  sentence: "The next prompt asks for your screen lock to approve the new passkey.",
  button: "Approve", wait: "Adding the new passkey. Keep this page open.",
};

/** What `runNewDevice` returns, with its two stages. `over` replaces any part. */
export const stages = (made, over = {}) => ({
  hasOutput: true, takeOutput: async () => {}, bind: async () => made, ...over,
});

/** Run both stages of a real `runNewDevice` result in order, as one tap each. */
export async function finish(made) {
  if (!made.hasOutput) await made.takeOutput();
  return made.bind();
}

/** Wait until `sentence` is on the page. */
export const onScreen = (page, sentence) => until(() => page.app.textContent.includes(sentence), `the screen "${sentence}"`);

/** Wait for N2, then tap its "Confirm". */
export async function confirmN2(page) {
  await onScreen(page, N2.sentence);
  page.press(N2.button);
}

/** Tap "Make passkey", then "Confirm" on each screen that follows (N1b when `noOutput`, then N2). */
export async function makeAndConfirm(page, { noOutput = false } = {}) {
  page.press("Make passkey");
  if (noOutput) {
    await onScreen(page, N1B.sentence);
    page.press(N1B.button);
  }
  await onScreen(page, N2.sentence);
  page.press(N2.button);
}

/** Wait for A2, then tap its "Approve". */
export async function approveA2(page) {
  await onScreen(page, A2.sentence);
  page.press(A2.button);
}
