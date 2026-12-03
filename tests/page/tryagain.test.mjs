// "Try again" at A2: the approving page's second request of `enroll-approve`, and what a lost answer,
// "not finished" and a refusal lead to. The real approving flow runs on a stand-in page. A scripted
// service answers `finish` and the result call, and records each request body.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { runEnrolled } from "../../src/dmf_init/approval/page/enrolled.js";
import { concat, fromHex, sha256, toB64url, utf8 } from "../../src/dmf_init/approval/page/bytes.js";
import { deriveKeyPair, prfSalt, sealCopy } from "../../src/dmf_init/approval/page/hpke.js";
import { mount } from "../../src/dmf_init/approval/page/main.js";
import { SESSION_MS } from "../../src/dmf_init/approval/page/result.js";
import { TEXT } from "../../src/dmf_init/approval/page/text.js";
import { fakeCredentials, makeKey } from "./support/authenticator.mjs";
import { fakePage } from "./support/dom.mjs";
import { detailsOf, screenText, statusLine, statusNode, textWithoutInfo } from "./support/message.mjs";
import { newDeviceService, serveFetch } from "./support/service.mjs";
import { approveA2 } from "./support/stages.mjs";
import { until } from "./support/wait.mjs";

const fixture = JSON.parse(readFileSync(process.env.DMF_SERVICE_FIXTURE));
const SESSION = "AAECAwQFBgcICQoLDA0ODw";
const NEWER = "EBESExQVFhcYGRobHB0eHw";
const APPROVER = Uint8Array.from({ length: 16 }, (_, i) => 0x80 + i);
const SECRET = toB64url(Uint8Array.from({ length: 32 }, (_, i) => 200 - i));
const KEYS = utf8("recovery keys of the facility, held as one plaintext");
const TRY = "Try again";

const buttons = (page) => page.buttons().map((b) => b.textContent);
const status = (page) => statusLine(page);

/**
 * An approving page. `second(n, body)` answers the nth second request, and `result(n)` the nth result
 * call. Each answers "done", "unknown", "refuse", "lost" (no answer arrives) or "lost-body" (a 200 whose body read fails). A test lists the
 * answers in order, and the last one repeats. `hold` is a promise that each result call waits for, `holdSecond` one that each second request waits for, `holdRelease` one that the release request waits for, and `holdTimer` stops the page from running any timer it sets after the comparison (the clock then passes the 10 minutes with no timer firing).
 */
async function approving({ second = ["done"], result = ["not-yet"], hold, holdSecond, holdRelease, holdTimer, holdAgain } = {}) {
  const page = fakePage(`#${SESSION}.approve`);
  const prf = await sha256(concat(utf8("prf"), APPROVER, await prfSalt()));
  const copy = toB64url(await sealCopy((await deriveKeyPair(prf)).pk, APPROVER, KEYS));
  const begun = {
    message: fixture.messages["enroll-approve"].fields,
    challenge: toB64url(fromHex(fixture.messages["enroll-approve"].challenge)),
    options: [toB64url(APPROVER)], groups: [],
  };
  const stand = newDeviceService({ credential: () => fixture.evidence.ok, approve: begun });
  const seconds = []; // the body of each second request
  const checks = []; // each result call
  const releases = []; // each release request
  const reads = []; // each credential read
  const pick = (list, n) => list[Math.min(n, list.length - 1)];
  const answer = (word) => {
    if (word === "lost") throw new TypeError("offline");
    if (word === "lost-body") return { status: 200, text: async () => { throw new TypeError("reset"); }, json: async () => { throw new TypeError("reset"); } };
    if (word === "refuse") return { status: 404, json: async () => ({}) };
    return null;
  };
  const inner = serveFetch(stand);
  page.win.fetch = async (url, init) => {
    const body = JSON.parse(init.body);
    if (url.endsWith("/finish") && body.step === "enroll-approve") {
      if (!("copy" in body)) { releases.push(init.body); await holdRelease; return { status: 200, text: async () => JSON.stringify({ result: "released", copy, secret: SECRET }), json: async () => ({ result: "released", copy, secret: SECRET }) }; }
      seconds.push(init.body);
      await holdSecond;
      const word = pick(second, seconds.length - 1);
      return answer(word) ?? { status: 200, text: async () => JSON.stringify({ result: word }), json: async () => ({ result: word }) };
    }
    if (url.endsWith("/result")) {
      checks.push(body);
      await hold; // a test may hold the answer of the result calls until it lets them go
      const word = pick(result, checks.length - 1);
      return answer(word) ?? { status: 200, text: async () => JSON.stringify({ result: word }), json: async () => ({ result: word }) };
    }
    if (url.endsWith("/credential") && reads.push(url) === 2) await holdAgain; // the second credential read waits
    return inner(url, init);
  };
  page.win.navigator.credentials = fakeCredentials({ origin: fixture.origin, rpId: fixture.rp_id,
    credentialId: APPROVER, key: await makeKey(), assertionPrf: true });
  const ended = []; // the settled outcome of each `runEnrolled`
  const flows = { runEnrolled: (env, session) => {
    const run = runEnrolled(env, session);
    run.then(() => ended.push("done"), () => ended.push("ended"));
    return run;
  } };
  mount(page.doc, page.win, flows);
  await until(() => buttons(page).includes("They match"), "the comparison");
  page.press("They match");
  if (holdTimer) page.win.setTimeout = () => 0; // a timer that never runs
  await approveA2(page);
  return { page, seconds, checks, releases, reads, ended };
}

const lostScreen = (run) => until(() => status(run.page) === TEXT.noAnswer && buttons(run.page).includes(TRY), "the lost-answer text with Try again");
const tap = (run) => run.page.press(TRY);

test("a lost answer of the second request shows the lost-answer text, its detail and Try again", async () => {
  const run = await approving({ second: ["lost"] });
  await lostScreen(run);
  assert.deepEqual(detailsOf(run.page), [TEXT.noAnswerDetail]);
  assert.deepEqual(buttons(run.page), [TRY]);
  assert.equal(run.checks.length, 0);
});

test("Try again follows A2's sentence and the status node, after a lost answer of the second request", async () => {
  const run = await approving({ second: ["lost"] });
  await lostScreen(run);
  const { children } = run.page.app;
  assert.deepEqual(children.map(textWithoutInfo).filter(Boolean), [TEXT.a2Sentence, TEXT.noAnswer, TRY]);
  assert.equal(children[1].children[0], statusNode(run.page)); // the status node holds the short line first
  assert.equal(children[2], run.page.buttons()[0]);
});

test("Try again follows A2's sentence and the status node, after the answer \"not finished\"", async () => {
  const run = await approving({ second: ["unknown"] });
  await until(() => status(run.page) === TEXT.removePending && buttons(run.page).includes(TRY), "removePending's text with Try again");
  const { children } = run.page.app;
  assert.deepEqual(children.map(textWithoutInfo).filter(Boolean), [TEXT.a2Sentence, TEXT.removePending, TRY]);
  assert.equal(children[1].children[0], statusNode(run.page)); // the status node holds the short line first
  assert.equal(children[2], run.page.buttons()[0]);
});

test("a tap with \"not yet\" sends a second request whose body equals the first, and \"done\" shows the added text", async () => {
  const run = await approving({ second: ["lost", "done"], result: ["not-yet"] });
  await lostScreen(run);
  tap(run);
  await until(() => status(run.page) === TEXT.enrolled, "the added text");
  assert.equal(run.seconds.length, 2);
  assert.equal(run.seconds[1], run.seconds[0]);
  assert.equal(run.checks.length, 1);
  assert.deepEqual(buttons(run.page), []);
});

test("a tap with \"done\" shows the added text and sends no second request", async () => {
  const run = await approving({ second: ["lost"], result: ["done"] });
  await lostScreen(run);
  tap(run);
  await until(() => status(run.page) === TEXT.enrolled, "the added text");
  assert.equal(run.seconds.length, 1);
  assert.deepEqual(run.checks, [{ session: SESSION, credential: run.checks[0].credential }]);
});

test("a refused second send asks once more: \"not yet\" shows abandoned's text with no button", async () => {
  const run = await approving({ second: ["lost", "refuse"], result: ["not-yet", "not-yet"] });
  await lostScreen(run);
  tap(run);
  await until(() => status(run.page) === TEXT.abandoned, "abandoned's text");
  assert.deepEqual(detailsOf(run.page), [TEXT.abandonedDetail]);
  assert.deepEqual(buttons(run.page), []);
  assert.equal(run.seconds.length, 2);
  assert.equal(run.checks.length, 2);
  await run.page.clock.advance(SESSION_MS * 2);
  assert.equal(run.checks.length, 2); // no timer asks again
});

test("a refused second send asks once more: \"done\" shows the added text", async () => {
  const run = await approving({ second: ["lost", "refuse"], result: ["not-yet", "done"] });
  await lostScreen(run);
  tap(run);
  await until(() => status(run.page) === TEXT.enrolled, "the added text");
  assert.equal(run.checks.length, 2);
});

test("a refused second send, then a lost check, shows the lost-answer text with Try again, and the next tap only checks", async () => {
  const run = await approving({ second: ["lost", "refuse"], result: ["not-yet", "lost", "not-yet"] });
  await lostScreen(run);
  tap(run);
  await until(() => run.checks.length === 2 && buttons(run.page).includes(TRY), "Try again after the lost check");
  assert.equal(status(run.page), TEXT.noAnswer);
  tap(run);
  await until(() => status(run.page) === TEXT.abandoned, "abandoned's text");
  assert.equal(run.seconds.length, 2); // the body was dropped: nothing is sent again
  assert.equal(run.checks.length, 3);
});

test("a check with no answer keeps Try again, and the next tap checks again", async () => {
  const run = await approving({ second: ["lost"], result: ["lost", "done"] });
  await lostScreen(run);
  tap(run);
  await until(() => run.checks.length === 1 && buttons(run.page).includes(TRY), "Try again after the lost check");
  assert.equal(status(run.page), TEXT.noAnswer);
  tap(run);
  await until(() => status(run.page) === TEXT.enrolled, "the added text");
  assert.equal(run.seconds.length, 1);
});

test("a refused check shows refused's text and no button, and sends nothing more", async () => {
  const run = await approving({ second: ["lost"], result: ["refuse"] });
  await lostScreen(run);
  tap(run);
  await until(() => status(run.page) === TEXT.refused, "refused's text");
  assert.deepEqual(detailsOf(run.page), [TEXT.refusedDetail]);
  assert.deepEqual(buttons(run.page), []);
  assert.equal(run.seconds.length, 1);
  assert.equal(run.checks.length, 1);
});

test("the answer \"not finished\" shows removePending's text and Try again, and the tap keeps the body", async () => {
  const run = await approving({ second: ["unknown", "done"], result: ["not-yet"] });
  await until(() => status(run.page) === TEXT.removePending, "removePending's text");
  assert.deepEqual(detailsOf(run.page), [TEXT.removePendingDetail]);
  assert.deepEqual(buttons(run.page), [TRY]);
  tap(run);
  await until(() => status(run.page) === TEXT.enrolled, "the added text");
  assert.equal(run.seconds[1], run.seconds[0]);
});

test("a tap shows the wait text while its calls run", async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const run = await approving({ second: ["lost"], result: ["done"], hold: gate });
  await lostScreen(run);
  tap(run);
  await until(() => status(run.page) === TEXT.a2Wait, "the wait text");
  assert.deepEqual(buttons(run.page), []);
  release();
  await until(() => status(run.page) === TEXT.enrolled, "the added text");
});

test("the 10 minutes by the page's clock show otherEnded's text with no button, and the old button sends nothing", async () => {
  const run = await approving({ second: ["lost"] });
  await lostScreen(run);
  const old = run.page.buttons()[0];
  await run.page.clock.advance(SESSION_MS);
  await until(() => status(run.page) === TEXT.otherEnded, "otherEnded's text");
  assert.deepEqual(detailsOf(run.page), [TEXT.otherEndedDetail]);
  assert.deepEqual(buttons(run.page), []);
  await until(() => run.ended.length === 1, "the flow to end, which drops its body");
  assert.equal(run.page.clock.waiting, 0);
  old.click();
  assert.equal(run.seconds.length, 1);
  assert.equal(run.checks.length, 0);
});

test("a newer link ends the flow and sends nothing, and the old button does nothing", async () => {
  const run = await approving({ second: ["lost"] });
  await lostScreen(run);
  const old = run.page.buttons()[0];
  run.page.follow(`#${NEWER}`);
  await until(() => run.ended.length === 1, "the flow to end, which drops its body");
  assert.equal(run.page.clock.waiting, 0);
  old.click();
  await run.page.clock.advance(SESSION_MS * 2);
  assert.equal(run.seconds.length, 1);
  assert.equal(run.checks.length, 0);
  assert.ok(screenText(run.page).startsWith("What do you want to do?"));
});

const held = () => { const out = {}; out.promise = new Promise((resolve) => { out.resolve = resolve; }); return out; };

test("the 10 minutes pass while the first second request has no answer: otherEnded's text with no button, and a late done changes nothing", async () => {
  const gate = held();
  const run = await approving({ second: ["done"], holdSecond: gate.promise });
  await until(() => run.seconds.length === 1, "the second request to be sent");
  await run.page.clock.advance(SESSION_MS);
  await until(() => status(run.page) === TEXT.otherEnded, "otherEnded's text");
  assert.deepEqual(buttons(run.page), []);
  assert.equal(run.ended.length, 1);
  gate.resolve();
  await run.page.clock.advance(SESSION_MS);
  assert.equal(status(run.page), TEXT.otherEnded);
  assert.deepEqual(buttons(run.page), []);
});

test("the 10 minutes pass while a check has no answer: otherEnded's text with no button, no second request, and a late answer changes nothing", async () => {
  const gate = held();
  const run = await approving({ second: ["lost", "done"], result: ["not-yet"], hold: gate.promise });
  await lostScreen(run);
  tap(run);
  await until(() => status(run.page) === TEXT.a2Wait && run.checks.length === 1, "the check to be sent");
  await run.page.clock.advance(SESSION_MS);
  await until(() => status(run.page) === TEXT.otherEnded, "otherEnded's text");
  assert.deepEqual(buttons(run.page), []);
  gate.resolve();
  await run.page.clock.advance(SESSION_MS);
  assert.equal(status(run.page), TEXT.otherEnded);
  assert.equal(run.seconds.length, 1);
});

test("a newer link while a check has no answer ends the old flow, and a late answer changes nothing", async () => {
  const gate = held();
  const run = await approving({ second: ["lost", "done"], result: ["done"], hold: gate.promise });
  await lostScreen(run);
  tap(run);
  await until(() => status(run.page) === TEXT.a2Wait && run.checks.length === 1, "the check to be sent");
  run.page.follow(`#${NEWER}`);
  await until(() => run.ended.length === 1, "the old flow to end before the check answers");
  const screen = screenText(run.page);
  gate.resolve();
  await run.page.clock.advance(SESSION_MS);
  assert.equal(screenText(run.page), screen);
  assert.ok(screen.startsWith("What do you want to do?"));
  assert.equal(run.seconds.length, 1);
  assert.equal(run.page.clock.waiting, 0);
});

test("the 10 minutes have passed when the release answer arrives: no second request, otherEnded's text, no button", async () => {
  const gate = held();
  const run = await approving({ holdRelease: gate.promise });
  await until(() => run.releases.length === 1, "the release request to be sent");
  await run.page.clock.advance(SESSION_MS);
  gate.resolve();
  await until(() => status(run.page) === TEXT.otherEnded, "otherEnded's text");
  assert.deepEqual(buttons(run.page), []);
  assert.equal(run.seconds.length, 0);
  assert.equal(run.checks.length, 0);
});

test("the 10 minutes have passed before the release request would go out: no release request, otherEnded's text with its detail, no button", async () => {
  // Simulates: the clock passes the 10 minutes while the second credential read has no answer, and no timer fires.
  const gate = held();
  const run = await approving({ holdAgain: gate.promise, holdTimer: true });
  await until(() => run.reads.length === 2, "the second credential read to be sent");
  await run.page.clock.advance(SESSION_MS);
  gate.resolve();
  await until(() => status(run.page) === TEXT.otherEnded, "otherEnded's text");
  assert.deepEqual(detailsOf(run.page), [TEXT.otherEndedDetail]);
  assert.deepEqual(buttons(run.page), []);
  assert.equal(run.releases.length, 0);
});

/** Count the AES-GCM opens (the page opening this passkey's copy) while `task` runs. */
async function countingOpens(task) {
  const subtle = globalThis.crypto.subtle;
  const real = subtle.decrypt.bind(subtle);
  let opens = 0;
  subtle.decrypt = (...args) => { opens += 1; return real(...args); };
  try {
    await task();
  } finally {
    delete subtle.decrypt;
  }
  return opens;
}

test("a newer link while the release request has no answer: no copy is opened, no second request is sent, and the old flow ends", async () => {
  const gate = held();
  const run = await approving({ holdRelease: gate.promise });
  await until(() => run.releases.length === 1, "the release request to be sent");
  const opens = await countingOpens(async () => {
    run.page.follow(`#${NEWER}`);
    gate.resolve();
    await until(() => run.ended.length === 1, "the old flow to end");
  });
  assert.equal(opens, 0);
  assert.equal(run.seconds.length, 0);
  assert.ok(screenText(run.page).startsWith("What do you want to do?"));
});

test("the 10 minutes pass with no timer firing, then a tap sends no result request and shows otherEnded's text with no button", async () => {
  const run = await approving({ second: ["lost"], holdTimer: true });
  await lostScreen(run);
  await run.page.clock.advance(SESSION_MS);
  assert.equal(status(run.page), TEXT.noAnswer); // nothing ran: the page has not noticed
  tap(run);
  await until(() => status(run.page) === TEXT.otherEnded, "otherEnded's text");
  assert.deepEqual(buttons(run.page), []);
  assert.equal(run.checks.length, 0);
  assert.equal(run.seconds.length, 1);
});

test("a lost body at the second request shows the lost-answer text, its detail and Try again, and a tap sends the same body again", async () => {
  // The second request's answer is a 200 whose body read fails with a `TypeError`.
  const run = await approving({ second: ["lost-body", "done"], result: ["not-yet"] });
  await lostScreen(run);
  assert.deepEqual(detailsOf(run.page), [TEXT.noAnswerDetail]);
  assert.deepEqual(buttons(run.page), [TRY]);
  tap(run);
  await until(() => status(run.page) === TEXT.enrolled, "the added text");
  assert.equal(run.seconds.length, 2);
  assert.equal(run.seconds[1], run.seconds[0]);
});

test("a lost body at a result check shows the lost-answer text and Try again", async () => {
  // The result call's answer is a 200 whose body read fails with a `TypeError`.
  const run = await approving({ second: ["lost"], result: ["lost-body"] });
  await lostScreen(run);
  tap(run);
  await until(() => run.checks.length === 1, "the result check");
  await lostScreen(run);
  assert.deepEqual(buttons(run.page), [TRY]);
});

// Each test below moves the page clock past the 10 minutes while a call has no answer, with no timer
// running (`holdTimer`), and then lets the call settle. The page checks the clock when the call settles.
async function settlesAfterTheEnd(options, where) {
  const gate = held();
  const run = await approving({ ...options, holdTimer: true, ...(where === "second" ? { holdSecond: gate.promise } : { hold: gate.promise }) });
  if (where === "second") {
    await until(() => run.seconds.length === 1, "the second request to be sent");
  } else {
    await lostScreen(run);
    tap(run);
    await until(() => run.checks.length === 1, "the result call to be sent");
  }
  await run.page.clock.advance(SESSION_MS);
  gate.resolve();
  await until(() => status(run.page) === TEXT.otherEnded, "otherEnded's text");
  assert.deepEqual(detailsOf(run.page), [TEXT.otherEndedDetail]);
  assert.deepEqual(buttons(run.page), []);
  assert.notEqual(status(run.page), TEXT.enrolled);
  return run;
}

test("a second request that answers done after the 10 minutes, with no timer firing, ends in otherEnded's text with no button", async () => {
  await settlesAfterTheEnd({ second: ["done"] }, "second");
});

test("a second request that is refused after the 10 minutes, with no timer firing, ends in otherEnded's text with no button", async () => {
  await settlesAfterTheEnd({ second: ["refuse"] }, "second");
});

test("a second request with a lost answer after the 10 minutes, with no timer firing, ends in otherEnded's text with no button", async () => {
  await settlesAfterTheEnd({ second: ["lost"] }, "second");
});

test("a result call that answers done after the 10 minutes, with no timer firing, ends in otherEnded's text with no button", async () => {
  await settlesAfterTheEnd({ second: ["lost"], result: ["done"] }, "result");
});

test("a result call that is refused after the 10 minutes, with no timer firing, ends in otherEnded's text with no button", async () => {
  await settlesAfterTheEnd({ second: ["lost"], result: ["refuse"] }, "result");
});

test("a result call with a lost answer after the 10 minutes, with no timer firing, ends in otherEnded's text with no button", async () => {
  await settlesAfterTheEnd({ second: ["lost"], result: ["lost"] }, "result");
});
