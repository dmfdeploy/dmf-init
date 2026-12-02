// The removal view: R1's list, R2, the commit, and a flow that a newer link replaced. A scripted
// service stands in for cases 46 to 51, and a fake authenticator for the prompt.

import assert from "node:assert/strict";
import test from "node:test";

import { mount } from "../../src/dmf_init/approval/page/main.js";
import { SESSION_MS } from "../../src/dmf_init/approval/page/result.js";
import { TEXT } from "../../src/dmf_init/approval/page/text.js";
import { fakeCredentials, makeKey } from "./support/authenticator.mjs";
import { fakePage } from "./support/dom.mjs";
import { CREDENTIAL_ID, ORIGIN, OTHER_ID, PASSKEYS, RP_ID, SESSION, newDeviceService, serveFetch } from "./support/service.mjs";
import { fromB64url } from "../../src/dmf_init/approval/page/bytes.js";
import { until } from "./support/wait.mjs";

const SECOND = "EBESExQVFhcYGRobHB0eHw";
const ANNA = "Anna's iPad, 12 Nov 2026";
const WORK = "Work laptop, 20 Nov 2026";
const LIST_LINE = "These passkeys are enrolled. Choose the one to remove.";
const R2_LINE = "Remove Anna's iPad, added 12 Nov 2026? If you remove it, it can no longer approve anything. "
  + "If it has approved a new device or an operation, it has seen the recovery keys, and removing it doesn't change them. "
  + "The next prompt asks for your screen lock.";
const REMOVED = "The passkey was removed.";
const LAST = "The last passkey can't be removed. Add a passkey first.";
const PENDING = "This change hasn't finished yet, and it may still finish. No other passkey can be added or removed "
  + "until it does. Keep this screen open and tap 'Try again'. If it still hasn't finished, ask the person who runs "
  + "the installation before you start anything new.";
const NO_PASSKEY = "No passkey was used. If you cancelled, try again. If this device has no passkey for "
  + `${RP_ID}, use a device that has one, so that you don't enroll again by mistake.`;
const OWN = "A passkey can't remove itself, so if you chose this device's own passkey, use another device.";
const BYTES = fromB64url(CREDENTIAL_ID);

const texts = (page) => page.buttons().map((b) => b.textContent);
// What a screen says, apart from its buttons.
const prose = (page) => page.app.children.filter((c) => c.tag !== "button").map((c) => c.textContent).join("");
const startScreen = (page) => /^What do you want to do\?/.test(page.app.textContent);
const held = () => { const out = {}; out.promise = new Promise((resolve) => { out.resolve = resolve; }); return out; };
const sent = (run, step) => run.stand.posts.filter((p) => p.body.step === step);
const steps = (run) => run.stand.posts.filter((p) => p.body.step === "remove-approve");
const choices = (run) => steps(run).filter((p) => p.path.endsWith("begin") && p.body.credential !== undefined);
const finishes = (run) => steps(run).filter((p) => p.path.endsWith("finish"));
const listings = (run) => steps(run).filter((p) => p.path.endsWith("begin") && p.body.credential === undefined);

/** A page at `fragment` whose requests go to a scripted service and whose prompts go to a fake authenticator. */
async function setup(service = {}, { fragment = `#${SESSION}.remove`, auth = {} } = {}) {
  const page = fakePage(fragment);
  const credentials = fakeCredentials({ origin: ORIGIN, rpId: RP_ID, credentialId: BYTES, key: await makeKey(), ...auth });
  page.win.navigator.credentials = credentials;
  const stand = newDeviceService(service);
  const seen = [];
  page.win.fetch = serveFetch(stand, seen);
  mount(page.doc, page.win, {});
  return { page, stand, seen, credentials };
}

const onList = async (service, options) => {
  const run = await setup(service, options);
  await until(() => texts(run.page).includes(ANNA), "R1's entries");
  return run;
};
const onR2 = async (service, options) => {
  const run = await onList(service, options);
  run.page.press(ANNA);
  await until(() => texts(run.page).includes("Remove"), "R2's button");
  return run;
};

// ---- the name, S and the listing ----

test("the name remove opens R1 and lists at once: one call with the session and the step alone", async () => {
  const run = await onList();
  assert.deepEqual(listings(run).map((p) => [p.path, p.body]), [["/v1/enroll/begin", { session: SESSION, step: "remove-approve" }]]);
  assert.deepEqual(texts(run.page), [ANNA, WORK]);
  assert.ok(run.page.app.textContent.startsWith(LIST_LINE));
  assert.ok(!startScreen(run.page));
});

test("S offers Remove a passkey as its fourth choice, and the choice shows R1 alone", async () => {
  const run = await setup({}, { fragment: `#${SESSION}` });
  assert.deepEqual(texts(run.page), ["Set up the first passkey", "Add a passkey on this device", "Approve a new device", "Remove a passkey"]);
  assert.equal(run.stand.posts.length, 0);
  run.page.press("Remove a passkey");
  await until(() => texts(run.page).includes(ANNA), "R1's entries");
  assert.ok(!run.page.app.textContent.includes("What do you want to do?"));
  assert.deepEqual(texts(run.page), [ANNA, WORK]);
});

test("a second tap on S's choice asks for the list no second time", async () => {
  const run = await setup({}, { fragment: `#${SESSION}` });
  const old = run.page.buttons().find((b) => b.textContent === "Remove a passkey");
  old.click();
  old.click();
  await until(() => texts(run.page).includes(ANNA), "R1's entries");
  old.click();
  assert.equal(listings(run).length, 1);
});

test("no request carries a screen name in its body, URL or headers", async () => {
  const run = await onR2();
  run.page.press("Remove");
  await until(() => run.page.app.textContent.includes(REMOVED), "the result");
  const text = JSON.stringify(run.seen);
  for (const name of ["first", "new", "approve", "remove"]) {
    assert.ok(!text.includes(`"${name}"`), name);
    assert.ok(!text.includes(`.${name}`), name);
  }
});

// ---- R1 ----

test("an entry is drawn from the label and the date with text only, in the service's order", async () => {
  const hostile = [
    { id: CREDENTIAL_ID, label: "<img src=x onerror=1>", date: "2026-11-05T00:00:00Z" },
    { id: OTHER_ID, label: "Second", date: "2026-12-01T23:59:59Z" },
  ];
  const run = await setup({ list: () => hostile });
  await until(() => texts(run.page).length === 2, "R1's entries");
  assert.deepEqual(texts(run.page), ["<img src=x onerror=1>, 5 Nov 2026", "Second, 1 Dec 2026"]);
  assert.equal(run.page.app.find((n) => n.tag === "img").length, 0);
});

test("an entry shows only the fields it has and invents no text", async () => {
  const run = await setup({ list: () => [
    { id: CREDENTIAL_ID, label: "Only a label", date: null }, { id: OTHER_ID, label: null, date: "2026-02-03T04:05:06Z" },
    { id: "AAAAAAAAAAAAAAAAAAAAAA", label: "Odd date", date: "12 Nov 2026" }] });
  await until(() => texts(run.page).length === 3, "R1's entries");
  assert.deepEqual(texts(run.page), ["Only a label", "3 Feb 2026", "Odd date"]);
});

test("the credential IDs and the labels reach no attribute, no text outside their entries and no console", async () => {
  const logged = [];
  const real = {};
  for (const name of ["log", "info", "warn", "error", "debug"]) { real[name] = console[name]; console[name] = (...a) => logged.push(a); }
  try {
    const run = await onR2();
    const everything = () => run.page.app.find(() => true);
    const attributes = JSON.stringify(everything().map((n) => n.attributes));
    assert.ok(!attributes.includes(CREDENTIAL_ID) && !attributes.includes(OTHER_ID));
    assert.ok(!attributes.includes("Anna") && !attributes.includes("2026"));
    assert.ok(!run.page.app.textContent.includes(CREDENTIAL_ID) && !run.page.app.textContent.includes(OTHER_ID));
    assert.ok(!run.page.app.textContent.includes("Work laptop"));
    run.page.press("Remove");
    await until(() => run.page.app.textContent.includes(REMOVED), "the result");
    assert.ok(!run.page.app.textContent.includes("Anna"));
    assert.ok(!JSON.stringify(everything().map((n) => n.attributes)).includes(CREDENTIAL_ID));
  } finally {
    Object.assign(console, real);
  }
  assert.deepEqual(logged, []);
});

test("one passkey in the list shows W13 and no entry, with no timer left", async () => {
  const run = await setup({ list: () => [PASSKEYS[0]] });
  await until(() => run.page.app.textContent === LAST, "W13");
  assert.deepEqual(texts(run.page), []);
  assert.equal(run.page.clock.waiting, 0);
  assert.equal(choices(run).length, 0);
});

test("a refused listing shows W12 and nothing else, and a list outside its shape is refused alike", async () => {
  for (const list of [() => "refuse", () => ({ raw: { passkeys: "x" } }), () => ({ raw: { passkeys: [] } }),
    () => ({ raw: { passkeys: [{ id: "not base64!", label: "x", date: null }, PASSKEYS[1]] } })]) {
    const run = await setup({ list });
    await until(() => run.page.app.textContent === TEXT.removeRefused, "W12");
    assert.deepEqual(texts(run.page), []);
    assert.equal(run.page.clock.waiting, 0);
  }
});

test("W12 in a removal holds the plan's words and the addition about this device's own passkey", () => {
  assert.ok(TEXT.removeRefused.startsWith("This step was refused, and the service doesn't say why: the session may have ended, "
    + "this link may be meant for a different step, the passkeys may have changed while you worked, or the record of this "
    + "change was refused."));
  assert.ok(TEXT.removeRefused.endsWith(`If this repeats, ask the person who runs the installation. ${OWN}`));
});

test("R1 ends with W2's text at the 10 minutes by the page's clock, sends nothing more and leaves no timer", async () => {
  const run = await onList();
  await run.page.clock.advance(SESSION_MS - 1);
  assert.deepEqual(texts(run.page), [ANNA, WORK]);
  const old = run.page.buttons();
  await run.page.clock.advance(1);
  assert.equal(run.page.app.textContent, TEXT.otherEnded);
  assert.equal(run.page.clock.waiting, 0);
  const count = run.stand.posts.length;
  for (const button of old) button.click();
  await run.page.clock.advance(SESSION_MS);
  assert.equal(run.stand.posts.length, count);
  assert.equal(run.page.app.textContent, TEXT.otherEnded);
});

test("R1's clock runs from the time the page read the link, and also while the list loads", async () => {
  const gate = held();
  const run = await setup({ list: () => () => gate.promise });
  await run.page.clock.advance(SESSION_MS);
  assert.equal(run.page.app.textContent, TEXT.otherEnded);
  gate.resolve(PASSKEYS);
  await run.page.clock.flush();
  assert.equal(run.page.app.textContent, TEXT.otherEnded);
  assert.deepEqual(texts(run.page), []);
});

// ---- R2 ----

test("a tap on an entry sends the session, the step and the credential ID, and shows R2 with Remove alone", async () => {
  const run = await onR2();
  assert.deepEqual(choices(run).map((p) => p.body), [{ session: SESSION, step: "remove-approve", credential: CREDENTIAL_ID }]);
  assert.equal(prose(run.page), R2_LINE);
  assert.deepEqual(texts(run.page), ["Remove"]);
  assert.equal(run.credentials.calls.get.length, 0);
  assert.equal(run.page.clock.waiting, 0);
});

test("R2 for an entry with no label or date says this passkey and invents nothing else", async () => {
  const run = await setup({ list: () => [{ id: CREDENTIAL_ID, label: null, date: null }, PASSKEYS[1]] });
  await until(() => texts(run.page).length === 2, "R1's entries");
  run.page.buttons()[0].click();
  await until(() => texts(run.page).includes("Remove"), "R2's button");
  assert.ok(run.page.app.textContent.startsWith("Remove this passkey? If you remove it"));
});

test("a second tap on an entry while the choice call is open sends one call", async () => {
  const gate = held();
  const run = await onList({ choice: () => () => gate.promise });
  const entry = run.page.buttons()[0];
  entry.click();
  entry.click();
  run.page.buttons()[1].click();
  await until(() => choices(run).length >= 1, "the choice call");
  gate.resolve("ok");
  await until(() => texts(run.page).includes("Remove"), "R2's button");
  entry.click();
  assert.equal(choices(run).length, 1);
});

test("a refused choice shows W12 alone", async () => {
  const run = await onList({ choice: () => "refuse" });
  run.page.press(ANNA);
  await until(() => run.page.app.textContent === TEXT.removeRefused, "W12");
  assert.deepEqual(texts(run.page), []);
  assert.equal(run.credentials.calls.get.length, 0);
});

test("R2 has no clock: after the 10 minutes a tap on Remove still sends the request", async () => {
  const run = await onR2();
  await run.page.clock.advance(SESSION_MS * 2);
  assert.equal(prose(run.page), R2_LINE);
  run.page.press("Remove");
  await until(() => run.page.app.textContent === REMOVED, "the result");
  assert.equal(finishes(run).length, 1);
});

test("a refusal after the 10 minutes at R2 shows W12", async () => {
  const run = await onR2({ removal: () => "refuse" });
  await run.page.clock.advance(SESSION_MS * 2);
  run.page.press("Remove");
  await until(() => run.page.app.textContent === TEXT.removeRefused, "W12");
});

// ---- the commit ----

test("Remove asks for one prompt with the offered list, then commits with the response, and says removed alone", async () => {
  const run = await onR2();
  run.page.press("Remove");
  await until(() => run.page.app.textContent === REMOVED, "the result");
  assert.equal(run.credentials.calls.get.length, 1);
  const { publicKey } = { publicKey: run.credentials.calls.get[0] };
  assert.deepEqual(publicKey.allowCredentials.map((c) => c.id), [CREDENTIAL_ID, OTHER_ID].sort().map(fromB64url));
  const [commit] = finishes(run);
  assert.equal(commit.path, "/v1/enroll/finish");
  assert.deepEqual(Object.keys(commit.body).sort(), ["response", "session", "step"]);
  assert.deepEqual(Object.keys(commit.body.response).sort(), ["authenticator_data", "client_data_json", "raw_id", "signature"]);
  assert.deepEqual(texts(run.page), []);
});

test("while the prompt is open a second tap on Remove asks for no second prompt", async () => {
  const gate = held();
  const run = await onR2({}, { auth: {} });
  const real = run.page.win.navigator.credentials.get;
  run.page.win.navigator.credentials.get = async (options) => { await gate.promise; return real(options); };
  const remove = run.page.buttons()[0];
  remove.click();
  await until(() => run.page.app.textContent.includes(TEXT.removing), "the waiting text");
  remove.click();
  remove.click();
  gate.resolve();
  await until(() => run.page.app.textContent === REMOVED, "the result");
  assert.equal(finishes(run).length, 1);
});

test("while Remove waits, the page says so", async () => {
  const gate = held();
  const run = await onR2({ removal: () => () => gate.promise });
  run.page.press("Remove");
  await until(() => run.page.app.textContent.endsWith(TEXT.removing), "the waiting text");
  assert.equal(TEXT.removing, "Removing the passkey. Keep this page open.");
  gate.resolve("done");
  await until(() => run.page.app.textContent === REMOVED, "the result");
});

test("a message that fails the device check stops before any prompt: R2 stays, no cause, no finish, Remove works again", async () => {
  const fix = { edit: (answer) => ({ ...answer, message: { ...answer.message, recipient: "A".repeat(43) } }) };
  const run = await onR2({ choice: () => fix });
  const waiting = () => run.page.app.textContent.includes(TEXT.removing);
  run.page.press("Remove");
  await until(() => !waiting(), "the waiting line to go after the failed check");
  assert.equal(run.credentials.calls.get.length, 0);
  assert.equal(finishes(run).length, 0);
  assert.equal(prose(run.page), R2_LINE);
  run.page.press("Remove"); // the button works again: it starts the check once more, and the check fails once more
  await until(() => !waiting(), "the waiting line to go after the second failed check");
  assert.equal(run.credentials.calls.get.length, 0);
  assert.equal(prose(run.page), R2_LINE);
});

test("a failed prompt shows W11 with this page's host, keeps R2 and lets Remove work again", async () => {
  for (const error of [Object.assign(new Error("x"), { name: "NotAllowedError" }), new Error("other")]) {
    let attempts = 0;
    const run = await onR2({}, { auth: { failWith: (kind) => (++attempts === 1 ? error : null) } });
    run.page.press("Remove");
    await until(() => run.page.app.textContent.includes(NO_PASSKEY), "W11");
    assert.ok(run.page.app.textContent.startsWith("Remove Anna's iPad"));
    assert.equal(finishes(run).length, 0);
    run.page.press("Remove");
    await until(() => run.page.app.textContent === REMOVED, "the result");
  }
});

test("a result that is not a platform passkey keeps its merged text at R2", async () => {
  const run = await onR2({}, { auth: { attachment: "cross-platform" } });
  run.page.press("Remove");
  await until(() => run.page.app.textContent.includes(TEXT.attachment), "the attachment text");
  assert.equal(finishes(run).length, 0);
  assert.ok(texts(run.page).includes("Remove"));
});

test("a refused finish shows W12 alone", async () => {
  const run = await onR2({ removal: () => "refuse" });
  run.page.press("Remove");
  await until(() => run.page.app.textContent === TEXT.removeRefused, "W12");
  assert.deepEqual(texts(run.page), []);
  assert.ok(!run.page.app.textContent.includes(REMOVED));
});

test("an answer that is neither done nor unknown leaves R2, shows no cause and never says removed", async () => {
  for (const raw of [{ result: "maybe" }, "done", null, {}]) {
    const run = await onR2({ removal: () => ({ raw }) });
    run.page.press("Remove");
    await until(() => finishes(run).length === 1, "the finish call");
    await run.page.clock.advance(1);
    assert.equal(prose(run.page), R2_LINE);
    assert.ok(texts(run.page).includes("Remove"));
  }
});

// ---- unknown and Try again ----

test("unknown shows W16 with Try again, which resends the kept response with no second prompt", async () => {
  const run = await onR2({ removal: (n) => (n < 3 ? "unknown" : "done") });
  run.page.press("Remove");
  await until(() => prose(run.page) === PENDING, "W16");
  assert.deepEqual(texts(run.page), ["Try again"]);
  run.page.press("Try again");
  await until(() => finishes(run).length === 2, "the second finish");
  await run.page.clock.advance(1);
  assert.equal(prose(run.page), PENDING);
  run.page.press("Try again");
  await until(() => run.page.app.textContent === REMOVED, "the result");
  assert.equal(run.credentials.calls.get.length, 1);
  assert.equal(finishes(run).length, 3);
  assert.deepEqual(finishes(run)[1].body, finishes(run)[0].body);
  assert.deepEqual(finishes(run)[2].body, finishes(run)[0].body);
});

test("the page repeats W16's call on its own never", async () => {
  const run = await onR2({ removal: () => "unknown" });
  run.page.press("Remove");
  await until(() => prose(run.page) === PENDING, "W16");
  await run.page.clock.advance(SESSION_MS * 3);
  assert.equal(finishes(run).length, 1);
  assert.equal(run.page.clock.waiting, 0);
});

test("a double tap on Try again makes one call", async () => {
  const gate = held();
  const run = await onR2({ removal: (n) => (n === 1 ? "unknown" : () => gate.promise) });
  run.page.press("Remove");
  await until(() => prose(run.page) === PENDING, "W16");
  const again = run.page.buttons()[0];
  again.click();
  again.click();
  await until(() => finishes(run).length === 2, "the retry");
  again.click();
  assert.equal(finishes(run).length, 2);
  gate.resolve("done");
  await until(() => run.page.app.textContent === REMOVED, "the result");
});

test("a refusal at the retry shows W12 alone and keeps no response to resend", async () => {
  const run = await onR2({ removal: (n) => (n === 1 ? "unknown" : "refuse") });
  run.page.press("Remove");
  await until(() => prose(run.page) === PENDING, "W16");
  const again = run.page.buttons()[0];
  again.click();
  await until(() => run.page.app.textContent === TEXT.removeRefused, "W12");
  again.click();
  assert.equal(finishes(run).length, 2);
});

// ---- a flow that a newer link replaced ----

test("a list that arrives after a newer link draws nothing and sends nothing", async () => {
  const gate = held();
  const run = await setup({ list: () => () => gate.promise });
  await until(() => listings(run).length === 1, "the listing call");
  run.page.follow(`#${SECOND}`);
  gate.resolve(PASSKEYS);
  await run.page.clock.advance(1);
  assert.ok(startScreen(run.page));
  assert.equal(run.stand.posts.length, 1);
});

test("a choice that arrives after a newer link draws nothing, sends nothing and makes no credential call", async () => {
  const gate = held();
  const run = await onList({ choice: () => () => gate.promise });
  run.page.press(ANNA);
  await until(() => choices(run).length === 1, "the choice call");
  run.page.follow(`#${SECOND}`);
  gate.resolve("ok");
  await run.page.clock.advance(1);
  assert.ok(startScreen(run.page));
  assert.equal(run.stand.posts.length, 2);
  assert.equal(run.credentials.calls.get.length, 0);
});

/** R2 with the prompt held until the test lets it go. */
async function onPrompt(service) {
  const gate = held();
  const run = await onR2(service);
  const real = run.page.win.navigator.credentials.get;
  let asking = false;
  let returned = false;
  run.page.win.navigator.credentials.get = async (options) => {
    asking = true;
    await gate.promise;
    const result = await real(options);
    returned = true;
    return result;
  };
  return { ...run, gate, asking: () => asking, returned: () => returned };
}

test("a prompt that returns after a newer link sends no finish and draws nothing", async () => {
  const run = await onPrompt();
  run.page.press("Remove");
  await until(run.asking, "the prompt");
  run.page.follow(`#${SECOND}`);
  run.gate.resolve();
  await until(run.returned, "the prompt's result");
  await run.page.clock.flush();
  assert.ok(startScreen(run.page));
  assert.equal(finishes(run).length, 0);
});

test("a finish answer that arrives after a newer link draws nothing, done included", async () => {
  const gate = held();
  const run = await onR2({ removal: () => () => gate.promise });
  run.page.press("Remove");
  await until(() => finishes(run).length === 1, "the finish call");
  run.page.follow(`#${SECOND}`);
  gate.resolve("done");
  await run.page.clock.advance(1);
  assert.ok(startScreen(run.page));
  assert.ok(!run.page.app.textContent.includes(REMOVED));
});

test("a retry answer that arrives after a newer link draws nothing", async () => {
  const gate = held();
  const run = await onR2({ removal: (n) => (n === 1 ? "unknown" : () => gate.promise) });
  run.page.press("Remove");
  await until(() => prose(run.page) === PENDING, "W16");
  run.page.press("Try again");
  await until(() => finishes(run).length === 2, "the retry");
  run.page.follow(`#${SECOND}`);
  gate.resolve("done");
  await run.page.clock.advance(1);
  assert.ok(startScreen(run.page));
});

test("a click on an entry, on Remove and on Try again after a newer link does nothing", async () => {
  const run = await onList({ removal: () => "unknown" });
  const entries = run.page.buttons();
  run.page.follow(`#${SECOND}`);
  const before = run.stand.posts.length;
  for (const entry of entries) entry.click();
  await run.page.clock.advance(1);
  assert.equal(run.stand.posts.length, before);

  const second = await onR2({ removal: () => "unknown" });
  const remove = second.page.buttons()[0];
  second.page.follow(`#${SECOND}`);
  remove.click();
  await second.page.clock.advance(1);
  assert.equal(finishes(second).length, 0);
  assert.equal(second.credentials.calls.get.length, 0);

  const third = await onR2({ removal: () => "unknown" });
  third.page.press("Remove");
  await until(() => prose(third.page) === PENDING, "W16");
  const again = third.page.buttons()[0];
  third.page.follow(`#${SECOND}`);
  again.click();
  await third.page.clock.advance(1);
  assert.equal(finishes(third).length, 1);
  assert.ok(startScreen(third.page));
});

test("W2 never shows for a replaced session while R1's clock runs", async () => {
  const run = await onList();
  run.page.follow(`#${SECOND}`);
  await run.page.clock.advance(SESSION_MS * 2);
  assert.ok(!run.page.app.textContent.includes(TEXT.otherEnded));
  assert.ok(startScreen(run.page));
  assert.equal(run.stand.posts.length, 1);
});
