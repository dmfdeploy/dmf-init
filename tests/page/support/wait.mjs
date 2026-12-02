// A wait for a named condition, by time. It polls every millisecond of real time and gives up only
// when the limit passes, with a message that names what the test waited for. No wait here counts
// turns of the event loop.

/** Resolve when `condition()` is true. Reject with a message naming `what` after `limitMs`. */
export async function until(condition, what, limitMs = 10000) {
  const deadline = Date.now() + limitMs;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error(`still waiting after ${limitMs} ms for: ${what}`);
    await new Promise((resolve) => setTimeout(resolve, 1));
  }
}
