// The result call (decision 124, cases 68 and 72): the one function that asks once, and the
// timer that asks again. The scripted service answers; a controllable clock stands in for time.

import assert from "node:assert/strict";
import test from "node:test";

import { Refused } from "../../src/dmf_init/approval/page/api.js";
import { RESULT_ASK, SESSION_MS, askResult, watchResult } from "../../src/dmf_init/approval/page/result.js";
import { PageError } from "../../src/dmf_init/approval/page/webauthn.js";
import { fakeClock } from "./support/dom.mjs";
import { CREDENTIAL_ID, SESSION, newDeviceService } from "./support/service.mjs";
import { until } from "./support/wait.mjs";

const CREDENTIAL = CREDENTIAL_ID;

test("askResult sends the session and the credential ID and no other field", async () => {
  const service = newDeviceService({ result: () => "done" });
  assert.equal(await askResult({ post: service.post }, SESSION, CREDENTIAL), "done");
  assert.deepEqual(service.posts, [{ path: "/v1/enroll/result", body: { session: SESSION, credential: CREDENTIAL } }]);
});

test("askResult returns not-yet for that answer", async () => {
  const service = newDeviceService({ result: () => "not-yet" });
  assert.equal(await askResult({ post: service.post }, SESSION, CREDENTIAL), "not-yet");
});

test("any other answer shape is a mismatch", async () => {
  const shapes = [{}, [], null, "done", 7, { result: "Done" }, { result: "maybe" }, { result: "done", more: 1 },
    { result: ["done"] }, { answer: "done" }];
  for (const raw of shapes) {
    const service = newDeviceService({ result: () => ({ raw }) });
    await assert.rejects(askResult({ post: service.post }, SESSION, CREDENTIAL),
      (error) => error instanceof PageError && error.key === "mismatch", JSON.stringify(raw));
  }
});

test("a refusal passes through askResult unchanged", async () => {
  const service = newDeviceService({ result: () => "refuse" });
  await assert.rejects(askResult({ post: service.post }, SESSION, CREDENTIAL), (error) => error instanceof Refused);
});

function watching(options = {}) {
  const clock = fakeClock();
  const service = newDeviceService({ result: options.result });
  const events = [];
  const watch = watchResult({
    env: { post: service.post }, win: clock, session: SESSION, credentialId: CREDENTIAL, startedAt: 0,
    isCurrent: options.isCurrent ?? (() => true),
    onDone: () => events.push("done"), onEnded: () => events.push("ended"),
  });
  const calls = () => service.posts.length;
  return { clock, service, events, watch, calls };
}

test("the first call is made at once and the next ones are RESULT_ASK.everyMs apart", async () => {
  const { clock, calls } = watching();
  await until(() => calls() === 1, "the first call");
  await clock.advance(RESULT_ASK.everyMs - 1);
  assert.equal(calls(), 1);
  await clock.advance(1);
  assert.equal(calls(), 2);
  await clock.advance(RESULT_ASK.everyMs);
  assert.equal(calls(), 3);
});

test("over a whole session the page makes RESULT_ASK.maxCalls calls and no more", async () => {
  const { clock, calls, events } = watching();
  await clock.advance(SESSION_MS - 1);
  assert.equal(calls(), RESULT_ASK.maxCalls);
  await clock.advance(1);
  await clock.advance(SESSION_MS);
  assert.equal(calls(), RESULT_ASK.maxCalls);
  assert.deepEqual(events, ["ended"]);
});

test("the call bound stops the asking before the 10 minutes, and the 10 minutes still end the wait", async () => {
  const kept = RESULT_ASK.maxCalls;
  RESULT_ASK.maxCalls = 3;
  try {
    const { clock, calls, events } = watching();
    await clock.advance(SESSION_MS - 1);
    assert.equal(calls(), 3);
    assert.deepEqual(events, []);
    await clock.advance(1);
    assert.deepEqual(events, ["ended"]);
    assert.equal(calls(), 3);
  } finally {
    RESULT_ASK.maxCalls = kept;
  }
});

test("the answer done stops the asking and is reported once", async () => {
  const { clock, calls, events } = watching({ result: (n) => (n === 3 ? "done" : "not-yet") });
  await clock.advance(SESSION_MS * 2);
  assert.equal(calls(), 3);
  assert.deepEqual(events, ["done"]);
  assert.equal(clock.waiting, 0);
});

test("only one call is in flight at a time", async () => {
  const held = {};
  held.promise = new Promise((resolve) => { held.resolve = resolve; });
  const { clock, calls } = watching({ result: (n) => (n === 1 ? () => held.promise : "not-yet") });
  await clock.advance(RESULT_ASK.everyMs * 10);
  assert.equal(calls(), 1);
  held.resolve("not-yet");
  await until(() => clock.waiting === 2, "the next call to be armed");
  await clock.advance(RESULT_ASK.everyMs);
  assert.equal(calls(), 2);
});

test("a refusal changes nothing: the page asks again within the bound", async () => {
  const { clock, calls, events } = watching({ result: (n) => (n < 4 ? "refuse" : "done") });
  await clock.advance(RESULT_ASK.everyMs * 5);
  assert.equal(calls(), 4);
  assert.deepEqual(events, ["done"]);
});

test("an answer outside the two words is handled like a refusal: nothing is reported and the page asks again", async () => {
  const { clock, calls, events } = watching({ result: (n) => (n < 4 ? { raw: { result: "maybe" } } : "done") });
  await clock.advance(RESULT_ASK.everyMs * 5);
  assert.equal(calls(), 4);
  assert.deepEqual(events, ["done"]);
});

test("an answer outside the two words, kept up, is asked again until the bound and then the 10 minutes end the wait", async () => {
  const { clock, calls, events } = watching({ result: () => ({ raw: [] }) });
  await clock.advance(SESSION_MS - 1);
  assert.equal(calls(), RESULT_ASK.maxCalls);
  await clock.advance(1);
  assert.deepEqual(events, ["ended"]);
});

test("stop ends the asking, even for a call in flight", async () => {
  const held = {};
  held.promise = new Promise((resolve) => { held.resolve = resolve; });
  const { clock, calls, events, watch } = watching({ result: (n) => (n === 1 ? () => held.promise : "not-yet") });
  await until(() => calls() === 1, "the first call");
  watch.stop();
  held.resolve("done");
  await clock.advance(SESSION_MS * 2);
  assert.equal(calls(), 1);
  assert.deepEqual(events, []);
});

test("a replaced session makes no call, reports nothing and leaves no timer to fire", async () => {
  let current = true;
  const { clock, calls, events } = watching({ isCurrent: () => current });
  await until(() => calls() === 1, "the first call");
  current = false;
  await clock.advance(SESSION_MS * 2);
  assert.equal(calls(), 1);
  assert.deepEqual(events, []);
});

// A call in flight when the page's clock passes the session's end, and an answer that arrives before
// the expiry timer runs. The clock moves with no timer firing, as a busy page or a slept tab would.
function lateAnswer(answerFor) {
  let now = 0;
  const clock = fakeClock();
  const win = { ...clock, performance: { now: () => now }, setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout };
  const held = {};
  held.promise = new Promise((resolve) => { held.resolve = resolve; });
  const service = newDeviceService({ result: (n) => (n === 1 ? () => held.promise : "not-yet") });
  const events = [];
  watchResult({
    env: { post: service.post }, win, session: SESSION, credentialId: CREDENTIAL, startedAt: 0, isCurrent: () => true,
    onDone: () => events.push("done"), onEnded: () => events.push("ended"),
  });
  return { clock, service, events, finish: async () => {
    await until(() => service.posts.length === 1, "the first call");
    now = SESSION_MS + 1;
    held.resolve(answerFor);
    await clock.flush();
  } };
}

for (const [name, answer] of [["done", "done"], ["not-yet", "not-yet"], ["a refusal", "refuse"]]) {
  test(`an answer (${name}) that arrives after the 10 minutes ends the wait and asks no more`, async () => {
    const { clock, service, events, finish } = lateAnswer(answer);
    await finish();
    assert.deepEqual(events, ["ended"]);
    await clock.advance(SESSION_MS * 2);
    assert.equal(service.posts.length, 1);
    assert.deepEqual(events, ["ended"]);
  });
}
