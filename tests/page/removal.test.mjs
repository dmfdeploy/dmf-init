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
import { fromB64url, toB64url, utf8 } from "../../src/dmf_init/approval/page/bytes.js";
import { until } from "./support/wait.mjs";

const SECOND = "EBESExQVFhcYGRobHB0eHw";
const ANNA = "Anna's iPad, 12 Nov 2026";
const WORK = "Work laptop, 20 Nov 2026";
const LIST_LINE = "These passkeys are enrolled. Choose the one to remove.";
const R2_LINE = "Remove Anna's iPad, added 12 Nov 2026? If you remove it, it can no longer approve anything. "
  + "If it has approved a new device or an operation, it has seen the recovery keys, and removing it doesn't change them. "
  + "The next prompt asks for your screen lock.";
const KEEP_TWO = "Keep at least two passkeys, so a lost device or account doesn't lock you out.";
const WARNING_LINE = `⚠ Recommended: ${KEEP_TWO}`;
const W18 = "This page didn't remove the passkey.";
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
const warnings = (page) => page.app.find((n) => n.attributes.class === "warning");
const startScreen = (page) => /^What do you want to do\?/.test(page.app.textContent);
const held = () => { const out = {}; out.promise = new Promise((resolve, reject) => { out.resolve = resolve; out.reject = reject; }); return out; };
const sent = (run, step) => run.stand.posts.filter((p) => p.body.step === step);
const steps = (run) => run.stand.posts.filter((p) => p.body.step === "remove-approve");
const choices = (run) => steps(run).filter((p) => p.path.endsWith("begin") && p.body.credential !== undefined);
const finishes = (run) => steps(run).filter((p) => p.path.endsWith("finish"));
const listings = (run) => steps(run).filter((p) => p.path.endsWith("begin") && p.body.credential === undefined);

/** A page at `fragment` whose requests go to a scripted service and whose prompts go to a fake authenticator. */
async function setup(service = {}, { fragment = `#${SESSION}.remove`, auth = {}, wrap = (fetch) => fetch } = {}) {
  const page = fakePage(fragment);
  const credentials = fakeCredentials({ origin: ORIGIN, rpId: RP_ID, credentialId: BYTES, key: await makeKey(), ...auth });
  page.win.navigator.credentials = credentials;
  const stand = newDeviceService(service);
  const seen = [];
  page.win.fetch = wrap(serveFetch(stand, seen));
  const removal = mount(page.doc, page.win, {})().removal;
  // How often each continuation of the page ran. A test waits on these instead of on event-loop turns.
  const ran = { choose: 0, remove: 0, retry: 0, settle: 0, failed: 0, replaced: 0 };
  for (const name of Object.keys(ran)) {
    const real = removal[name].bind(removal);
    removal[name] = (...args) => { const out = real(...args); ran[name] += 1; return out; };
  }
  return { page, stand, seen, credentials, removal, ran };
}
/** Wait until the page's `name` step ran again after `before`. */
const landed = (run, name, before) => until(() => run.ran[name] > before, `the page to take a late ${name}`);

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

/** Every key and every string value of `value`, at any depth. */
const strings = (value) => {
  if (typeof value === "string") return [value];
  if (value === null || typeof value !== "object") return [];
  return Object.entries(value).flatMap(([key, inner]) => (Array.isArray(value) ? [] : [key]).concat(strings(inner)));
};

test("no request carries a screen name in its URL, any body key or value, or any header", async () => {
  const run = await onR2();
  run.page.press("Remove");
  await until(() => run.page.app.textContent.includes(REMOVED), "the result");
  assert.equal(run.seen.length, 3); // the listing, the choice and the commit
  for (const { url, headers, body } of run.seen) {
    const { step, ...rest } = JSON.parse(body);
    assert.equal(step, "remove-approve"); // the one place that the step's name may appear
    const target = new URL(url, ORIGIN);
    for (const text of [target.pathname, target.search, target.hash, ...strings(rest), ...strings(headers)]) {
      for (const name of ["first", "new", "approve", "remove"]) {
        // A whole word, so that base64url bytes can't match by chance.
        assert.ok(!new RegExp(`(^|[^a-z0-9])${name}([^a-z0-9]|$)`, "i").test(text), `${name} in ${text.slice(0, 40)}`);
      }
    }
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

test("an entry with no label shows No label in its place, and an entry with a label shows no extra text", async () => {
  const run = await setup({ list: () => [
    { id: CREDENTIAL_ID, label: "Only a label", date: null }, { id: OTHER_ID, label: null, date: "2026-02-03T04:05:06Z" },
    { id: "AAAAAAAAAAAAAAAAAAAAAA", label: "Odd date", date: "12 Nov 2026" }] });
  await until(() => texts(run.page).length === 3, "R1's entries");
  assert.deepEqual(texts(run.page), ["Only a label", "No label, 3 Feb 2026", "Odd date"]);
});

const ALIKE = "Some passkeys here read the same. This page can't remove those, because it can't show which is which.";
const plainTexts = (page) => page.app.children.filter((c) => c.tag === "p" && c.textContent !== "").map((c) => c.textContent);
const noCredentialSent = (run) => assert.deepEqual(choices(run), []);

test("two entries with no label and no date, and one with an empty label, read the same: no button for the pair, the sentence once", async () => {
  const run = await setup({ list: () => [{ id: CREDENTIAL_ID, label: null, date: null }, { id: OTHER_ID, label: "", date: null }] });
  await until(() => plainTexts(run.page).includes(ALIKE), "R1's sentence");
  assert.deepEqual(texts(run.page), []);
  assert.deepEqual(plainTexts(run.page), [LIST_LINE, "No label", "No label", ALIKE]);
  run.page.app.find((n) => n.tag === "p").forEach((n) => assert.equal(n.listeners?.click ?? undefined, undefined));
  noCredentialSent(run);
});

test("a pair that reads the same next to a third entry that differs: the third keeps its button and reaches R2, the pair have none", async () => {
  const run = await setup({ list: () => [
    { id: OTHER_ID, label: null, date: null }, PASSKEYS[0], { id: "AAAAAAAAAAAAAAAAAAAAAA", label: null, date: null }] });
  await until(() => plainTexts(run.page).includes(ALIKE), "R1's sentence");
  assert.deepEqual(texts(run.page), [ANNA]);
  assert.deepEqual(plainTexts(run.page).filter((t) => t === ALIKE), [ALIKE]);
  assert.deepEqual(plainTexts(run.page).filter((t) => t === "No label"), ["No label", "No label"]);
  run.page.press(ANNA);
  await until(() => texts(run.page).includes("Remove"), "R2's button");
  assert.deepEqual(choices(run).map((p) => p.body.credential), [CREDENTIAL_ID]);
});

test("a list of three entries that read the same shows no button and the sentence once", async () => {
  const same = { label: "Phone", date: "2026-11-05T00:00:00Z" };
  const run = await setup({ list: () => [{ id: CREDENTIAL_ID, ...same }, { id: OTHER_ID, ...same }, { id: "AAAAAAAAAAAAAAAAAAAAAA", ...same }] });
  await until(() => plainTexts(run.page).includes(ALIKE), "R1's sentence");
  assert.deepEqual(texts(run.page), []);
  assert.deepEqual(plainTexts(run.page), [LIST_LINE, "Phone, 5 Nov 2026", "Phone, 5 Nov 2026", "Phone, 5 Nov 2026", ALIKE]);
  noCredentialSent(run);
});

test("two labels that differ only in a run of spaces, a browser draws them the same: no button for the pair, the sentence once", async () => {
  const date = "2026-11-05T00:00:00Z";
  const run = await setup({ list: () => [{ id: CREDENTIAL_ID, label: "Work laptop", date }, { id: OTHER_ID, label: "Work  laptop", date }] });
  await until(() => plainTexts(run.page).includes(ALIKE), "R1's sentence");
  assert.deepEqual(texts(run.page), []);
  assert.deepEqual(plainTexts(run.page).filter((t) => t === ALIKE), [ALIKE]);
  noCredentialSent(run);
});

test("one entry with no label next to labelled entries keeps its button, and no sentence shows", async () => {
  const run = await setup({ list: () => [{ id: CREDENTIAL_ID, label: null, date: "2026-02-03T04:05:06Z" }, { id: OTHER_ID, label: "Work", date: null }] });
  await until(() => texts(run.page).length === 2, "R1's entries");
  assert.deepEqual(texts(run.page), ["No label, 3 Feb 2026", "Work"]);
  assert.ok(!plainTexts(run.page).includes(ALIKE));
});

// Everything a person's passkeys could tell: IDs, labels, and each date as the service writes it and as the page draws it.
const SECRETS = [CREDENTIAL_ID, OTHER_ID, "Anna's iPad", "Work laptop", "2026-11-12T09:30:00Z", "12 Nov 2026",
  "2026-11-20T18:05:00Z", "20 Nov 2026"];
const ENTRIES = [["Anna's iPad", "12 Nov 2026"], ["Work laptop", "20 Nov 2026"]];

/** The direct text of a node that the scan reads: its own text and its string children. */
const directText = (node) => [node.own, ...node.children.filter((c) => typeof c === "string")].join("");

/** Each place that a secret shows: in any attribute (name or value), or in text that `allow(node)` doesn't list. */
const leaks = (page, allow = () => []) => page.app.find(() => true).flatMap((node) => {
  const attributes = JSON.stringify(node.attributes);
  const text = directText(node);
  return SECRETS.filter((secret) => attributes.includes(secret) || (text.includes(secret) && !allow(node).includes(secret)))
    .map((secret) => `${node.tag} shows ${secret}`);
});
// R1: a button, or the plain text of an entry that reads like another, may show its own entry's label and date, and only when its whole direct text equals the entry's shown string exactly. R2: its sentence may show the chosen entry's.
const ownEntry = (node) => (["button", "p"].includes(node.tag) ? ENTRIES.find(([label, date]) => directText(node) === `${label}, ${date}`) ?? [] : []);
const chosenEntry = (node) => (node.tag === "p" && node.own.startsWith("Remove ") ? ENTRIES[0] : []);

test("the entry allowance covers only a node whose whole direct text equals an entry's shown string", () => {
  const node = (tag, own) => ({ tag, own, attributes: {}, children: [] });
  const page = (...nodes) => ({ app: { find: () => nodes } });
  const row = "Anna's iPad, 12 Nov 2026";
  assert.deepEqual(leaks(page(node("p", row)), ownEntry), []);
  assert.deepEqual(leaks(page(node("p", `${row} (extra)`)), ownEntry), ["p shows Anna's iPad", "p shows 12 Nov 2026"]);
  assert.deepEqual(leaks(page(node("p", "Anna's iPad again, on 12 Nov 2026")), ownEntry), ["p shows Anna's iPad", "p shows 12 Nov 2026"]);
  assert.deepEqual(leaks(page(node("button", `${row} (extra)`)), ownEntry), ["button shows Anna's iPad", "button shows 12 Nov 2026"]);
  const withChild = (tag, own, child) => ({ tag, own, attributes: {}, children: [child] });
  assert.deepEqual(leaks(page(withChild("p", row, "Anna's iPad")), ownEntry), ["p shows Anna's iPad", "p shows 12 Nov 2026"]);
  assert.deepEqual(leaks(page(withChild("p", row, "12 Nov 2026")), ownEntry), ["p shows Anna's iPad", "p shows 12 Nov 2026"]);
  // A second node with the exact row text can't be told from the real row: the helper only sees a node's text.
});

test("the IDs, labels and dates reach no attribute, no text outside their allowed place and no console, on R1, R2 and each later screen", async () => {
  const logged = [];
  const real = {};
  for (const name of ["log", "info", "warn", "error", "debug"]) { real[name] = console[name]; console[name] = (...a) => logged.push(a); }
  try {
    const run = await onList();
    assert.deepEqual(leaks(run.page, ownEntry), []);
    assert.equal(run.page.buttons().length, 2); // each entry's own text is drawn, so the scan has something to allow
    run.page.press(ANNA);
    await until(() => texts(run.page).includes("Remove"), "R2's button");
    assert.deepEqual(leaks(run.page, chosenEntry), []);
    run.page.press("Remove");
    await until(() => run.page.app.textContent === REMOVED, "the result");
    assert.deepEqual(leaks(run.page), []);

    const later = [["W12", { removal: () => "refuse" }, TEXT.removeRefused], ["W16", { removal: () => "unknown" }, null]];
    for (const [name, service, text] of later) {
      const second = await onR2(service);
      second.page.press("Remove");
      await until(() => (text ? second.page.app.textContent === text : prose(second.page) === PENDING), name);
      assert.deepEqual(leaks(second.page), [], name);
    }
    const twins = await setup({ list: () => [PASSKEYS[0], { id: OTHER_ID, label: "Anna's iPad", date: "2026-11-12T09:30:00Z" }, PASSKEYS[1]] });
    await until(() => plainTexts(twins.page).includes(ALIKE), "the look-alike pair");
    assert.deepEqual(leaks(twins.page, ownEntry), [], "look-alike pair");
    const last = await setup({ list: () => [PASSKEYS[0]] });
    await until(() => last.page.app.textContent === LAST, "W13");
    assert.deepEqual(leaks(last.page), [], "W13");
    const ended = await onList();
    await ended.page.clock.advance(SESSION_MS);
    assert.equal(ended.page.app.textContent, TEXT.otherEnded);
    assert.deepEqual(leaks(ended.page), [], "W2");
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
  await landed(run, "replaced", 0);
  assert.equal(run.page.app.textContent, TEXT.otherEnded);
  assert.deepEqual(texts(run.page), []);
});

// ---- R2 ----

test("a tap on an entry sends the session, the step and the credential ID, and shows R2 with Remove alone", async () => {
  const run = await onR2();
  assert.deepEqual(choices(run).map((p) => p.body), [{ session: SESSION, step: "remove-approve", credential: CREDENTIAL_ID }]);
  assert.equal(prose(run.page), R2_LINE + WARNING_LINE);
  assert.deepEqual(texts(run.page), ["Remove"]);
  assert.equal(run.credentials.calls.get.length, 0);
  assert.equal(run.page.clock.waiting, 0);
});

const r2For = async (entry) => {
  const run = await setup({ list: () => [entry, PASSKEYS[1]] });
  await until(() => texts(run.page).length === 2, "R1's entries");
  run.page.buttons()[0].click();
  await until(() => texts(run.page).includes("Remove"), "R2's button");
  return run;
};

test("R2 for an entry with no label and no date names the passkey with no label and invents nothing else", async () => {
  const run = await r2For({ id: CREDENTIAL_ID, label: null, date: null });
  assert.ok(run.page.app.textContent.startsWith("Remove the passkey with no label? If you remove it"));
});

test("R2 for an entry with no label and a date adds the date to the passkey with no label", async () => {
  const run = await r2For({ id: CREDENTIAL_ID, label: null, date: "2026-11-12T09:30:00Z" });
  assert.ok(run.page.app.textContent.startsWith("Remove the passkey with no label, added 12 Nov 2026? If you remove it"));
});

test("a button with no label still matches its own entry, and no ID or position shows on R1 or R2", async () => {
  const entry = { id: CREDENTIAL_ID, label: null, date: "2026-11-12T09:30:00Z" };
  // R1: each button may show its own entry's text, and the "No label" button its own date.
  const own = (node) => (node.tag === "button" ? (directText(node) === "No label, 12 Nov 2026" ? ["12 Nov 2026"] : ownEntry(node)) : []);
  const list = await setup({ list: () => [entry, PASSKEYS[1]] });
  await until(() => texts(list.page).length === 2, "R1's entries");
  assert.equal(texts(list.page)[0], "No label, 12 Nov 2026"); // no ID and no position
  assert.deepEqual(leaks(list.page, own), []);
  const r2 = await r2For(entry);
  assert.deepEqual(leaks(r2.page, (node) => (node.tag === "p" && node.own.startsWith("Remove ") ? ["12 Nov 2026"] : [])), []);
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
  assert.equal(prose(run.page), R2_LINE + WARNING_LINE);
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

test("a message that fails the device check shows W18 alone: no prompt, no finish, no button", async () => {
  const fix = { edit: (answer) => ({ ...answer, message: { ...answer.message, recipient: "A".repeat(43) } }) };
  const run = await onR2({ choice: () => fix });
  run.page.press("Remove");
  await until(() => run.page.app.textContent === W18, "W18");
  assert.equal(run.credentials.calls.get.length, 0);
  assert.equal(finishes(run).length, 0);
  assert.deepEqual(texts(run.page), []);
  assert.equal(warnings(run.page).length, 0);
});

test("a plain error before the prompt, from a credential ID that isn't base64url, shows W18 alone", async () => {
  const run = await onR2();
  run.removal.chosen = { ...run.removal.chosen, id: "not base64url!" };
  run.page.press("Remove");
  await until(() => run.page.app.textContent === W18, "W18");
  assert.equal(run.credentials.calls.get.length, 0);
  assert.equal(finishes(run).length, 0);
  assert.deepEqual(texts(run.page), []);
});

test("a plain error while the page reads a result that the stand-in's prompt returned does not show W18: R2 stays and Remove works again", async () => {
  const run = await onR2();
  const real = run.page.win.navigator.credentials.get;
  let unreadable = true;
  run.page.win.navigator.credentials.get = async (options) => {
    const result = await real(options);
    if (!unreadable) return result;
    unreadable = false;
    return new Proxy(result, { get: (target, name) => (name === "getClientExtensionResults" ? () => { throw new Error("unreadable"); } : target[name]) });
  };
  run.page.press("Remove");
  await until(() => run.ran.failed > 0, "the failure");
  assert.equal(run.credentials.calls.get.length, 1);
  assert.notEqual(run.page.app.textContent, W18);
  assert.ok(texts(run.page).includes("Remove"));
  assert.equal(finishes(run).length, 0);
  run.page.press("Remove");
  await until(() => run.page.app.textContent === REMOVED, "the result");
  assert.equal(run.credentials.calls.get.length, 2);
  assert.equal(finishes(run).length, 1);
});

// ---- R2's second-passkey warning (case 78) ----

test("a list of two entries shows the warning once under R2's sentence, before Remove", async () => {
  const run = await onR2();
  assert.equal(warnings(run.page).length, 1);
  assert.equal(warnings(run.page)[0].textContent, WARNING_LINE);
  assert.deepEqual(run.page.app.children.map((c) => c.textContent).filter(Boolean), [R2_LINE, WARNING_LINE, "Remove"]);
});

test("a list of three entries shows no warning at R2", async () => {
  const three = [...PASSKEYS, { id: toB64url(new Uint8Array(16).fill(7)), label: "Desk key", date: "2026-11-25T08:00:00Z" }];
  const run = await setup({ list: () => three });
  await until(() => texts(run.page).includes(ANNA), "R1's entries");
  run.page.press(ANNA);
  await until(() => texts(run.page).includes("Remove"), "R2's button");
  assert.equal(warnings(run.page).length, 0);
  assert.equal(prose(run.page), R2_LINE);
});

test("a list of one entry shows W13 and no R2 warning", async () => {
  const run = await setup({ list: () => [PASSKEYS[0]] });
  await until(() => run.page.app.textContent === LAST, "W13");
  assert.equal(warnings(run.page).length, 0);
});

test("after a removal no warning shows", async () => {
  const run = await onR2();
  assert.equal(warnings(run.page).length, 1);
  run.page.press("Remove");
  await until(() => run.page.app.textContent === REMOVED, "the result");
  assert.equal(warnings(run.page).length, 0);
});

test("the warning at R2 never blocks Remove: it stays through a failed prompt and the next tap removes", async () => {
  let attempts = 0;
  const cancelled = Object.assign(new Error("x"), { name: "NotAllowedError" });
  const run = await onR2({}, { auth: { failWith: () => (++attempts === 1 ? cancelled : null) } });
  run.page.press("Remove");
  await until(() => run.page.app.textContent.includes(NO_PASSKEY), "W11");
  assert.equal(warnings(run.page).length, 1);
  run.page.press("Remove");
  await until(() => run.page.app.textContent === REMOVED, "the result");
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

test("a 200 finish answer with no recognized result shows W16 with Try again alone, and Try again with done says removed after one prompt", async () => {
  for (const raw of [{}, { result: "maybe" }, "done", null]) {
    const run = await onR2({ removal: (n) => (n === 1 ? { raw } : "done") });
    run.page.press("Remove");
    await until(() => prose(run.page) === PENDING, "W16");
    assert.deepEqual(texts(run.page), ["Try again"]);
    run.page.press("Try again");
    await until(() => run.page.app.textContent === REMOVED, "the result");
    assert.equal(run.credentials.calls.get.length, 1, JSON.stringify(raw));
    assert.equal(finishes(run).length, 2);
    assert.deepEqual(finishes(run)[1].body, finishes(run)[0].body);
  }
});

// ---- unknown and Try again ----

test("unknown shows W16 with Try again, which resends the kept response with no second prompt", async () => {
  const run = await onR2({ removal: (n) => (n < 3 ? "unknown" : "done") });
  run.page.press("Remove");
  await until(() => prose(run.page) === PENDING, "W16");
  assert.deepEqual(texts(run.page), ["Try again"]);
  run.page.press("Try again");
  await until(() => run.ran.settle === 2, "the page to take the second answer");
  assert.equal(prose(run.page), PENDING);
  run.page.press("Try again");
  await until(() => run.page.app.textContent === REMOVED, "the result");
  assert.equal(run.credentials.calls.get.length, 1);
  assert.equal(finishes(run).length, 3);
  assert.deepEqual(finishes(run)[1].body, finishes(run)[0].body);
  assert.deepEqual(finishes(run)[2].body, finishes(run)[0].body);
});

test("a 200 answer with no recognized result on Try again leaves W16 with a Try again that works", async () => {
  for (const raw of [{}, { result: "maybe" }, null]) {
    const run = await onR2({ removal: (n) => (n === 1 ? "unknown" : n === 2 ? { raw } : "done") });
    run.page.press("Remove");
    await until(() => prose(run.page) === PENDING, "W16");
    run.page.press("Try again");
    await until(() => run.ran.settle === 2, "the page to take the retry answer");
    assert.equal(prose(run.page), PENDING, JSON.stringify(raw));
    assert.deepEqual(texts(run.page), ["Try again"]);
    run.page.press("Try again");
    await until(() => run.page.app.textContent === REMOVED, "the result");
    assert.equal(run.credentials.calls.get.length, 1);
    assert.equal(finishes(run).length, 3);
  }
});

test("a 200 finish answer with a body that can't be parsed shows W16, and Try again resends the kept response", async () => {
  // The real `createApi` runs on a fake fetch whose first `finish` answer is a 200 with a broken body.
  let broken = true;
  const wrap = (fetch) => async (url, init) => {
    const response = await fetch(url, init);
    if (!url.endsWith("/finish") || !broken) return response;
    broken = false;
    return { status: 200, json: async () => JSON.parse("{\"result\": ") };
  };
  const run = await onR2({ removal: () => "done" }, { wrap });
  run.page.press("Remove");
  await until(() => prose(run.page) === PENDING, "W16");
  assert.deepEqual(texts(run.page), ["Try again"]);
  run.page.press("Try again");
  await until(() => run.page.app.textContent === REMOVED, "the result");
  assert.equal(run.credentials.calls.get.length, 1);
  assert.equal(finishes(run).length, 2);
  assert.deepEqual(finishes(run)[1].body, finishes(run)[0].body);
});

test("a network failure on finish shows W16, and Try again resends the kept response, also after a second network failure", async () => {
  // The real `createApi` runs on a fake fetch whose first two `finish` calls reject, as a lost connection does.
  let lost = 2;
  const bodies = [];
  const wrap = (fetch) => async (url, init) => {
    if (url.endsWith("/finish")) bodies.push(init.body);
    if (url.endsWith("/finish") && lost > 0) { lost -= 1; throw new TypeError("network"); }
    return fetch(url, init);
  };
  const run = await onR2({ removal: () => "done" }, { wrap });
  run.page.press("Remove");
  await until(() => prose(run.page) === PENDING, "W16");
  assert.deepEqual(texts(run.page), ["Try again"]);
  run.page.press("Try again");
  await until(() => run.ran.settle === 2, "the second failure");
  assert.equal(prose(run.page), PENDING);
  assert.deepEqual(texts(run.page), ["Try again"]);
  run.page.press("Try again");
  await until(() => run.page.app.textContent === REMOVED, "the result");
  assert.equal(run.credentials.calls.get.length, 1);
  assert.equal(bodies.length, 3);
  assert.deepEqual(bodies, [bodies[0], bodies[0], bodies[0]]);
  assert.equal(finishes(run).length, 1);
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

// ---- an answer that the page can't read, before anything is committed ----

/** A fake fetch whose answer to the call that `match` picks is `answer`; every other call goes on. */
const answering = (match, answer) => (fetch) => async (url, init) => (match(JSON.parse(init.body)) ? answer() : fetch(url, init));
const isListing = (body) => body.credential === undefined;
const isChoice = (body) => body.credential !== undefined;
const notJson = () => ({ status: 200, json: async () => JSON.parse("{\"passkeys\": ") });

test("a 200 listing answer whose body isn't JSON shows W12 and no button", async () => {
  const run = await setup({}, { wrap: answering(isListing, notJson) });
  await until(() => run.page.app.textContent === TEXT.removeRefused, "W12");
  assert.deepEqual(texts(run.page), []);
  assert.equal(run.page.clock.waiting, 0);
});

test("a 200 choice answer whose body isn't JSON shows W12 and no Remove", async () => {
  const run = await onList({}, { wrap: answering(isChoice, notJson) });
  run.page.press(ANNA);
  await until(() => run.page.app.textContent === TEXT.removeRefused, "W12");
  assert.ok(!texts(run.page).includes("Remove"));
  assert.deepEqual(texts(run.page), []);
  assert.equal(run.page.clock.waiting, 0);
  assert.equal(run.credentials.calls.get.length, 0);
});

test("an error that isn't a refusal, thrown from the listing call of a current flow, shows W12", async () => {
  const unreadable = () => ({ get status() { throw new TypeError("no status"); } });
  const run = await setup({}, { wrap: answering(isListing, unreadable) });
  await until(() => run.page.app.textContent === TEXT.removeRefused, "W12");
  assert.deepEqual(texts(run.page), []);
  assert.equal(run.page.clock.waiting, 0);
});

// ---- a flow that a newer link replaced ----

// What a flow holds. A replaced flow holds no answer, and a late call that returns changes none of it.
const state = (r) => JSON.stringify([r.phase, r.busy, r.begun, r.chosen, r.response]);
const empty = (run) => assert.deepEqual([run.removal.begun, run.removal.chosen, run.removal.response], [null, null, null]);
const NON_WORD = { raw: { result: "maybe" } };

test("a list that arrives after a newer link draws nothing, sends nothing and moves nothing", async () => {
  const gate = held();
  const run = await setup({ list: () => () => gate.promise });
  await until(() => listings(run).length === 1, "the listing call");
  const before = run.ran.replaced;
  run.page.follow(`#${SECOND}`);
  const kept = state(run.removal);
  gate.resolve(PASSKEYS);
  await landed(run, "replaced", before);
  assert.ok(startScreen(run.page));
  assert.equal(run.stand.posts.length, 1);
  assert.equal(state(run.removal), kept);
  assert.equal(run.removal.phase, "loading");
});

test("a choice that arrives after a newer link draws nothing, keeps nothing and makes no credential call", async () => {
  const gate = held();
  const run = await onList({ choice: () => () => gate.promise });
  run.page.press(ANNA);
  await until(() => choices(run).length === 1, "the choice call");
  const before = run.ran.replaced;
  run.page.follow(`#${SECOND}`);
  gate.resolve("ok");
  await landed(run, "replaced", before);
  assert.ok(startScreen(run.page));
  assert.equal(run.stand.posts.length, 2);
  assert.equal(run.credentials.calls.get.length, 0);
  empty(run);
  assert.equal(run.removal.phase, "choosing");
});

/** R2 with the prompt held until the test lets it go. */
async function onPrompt(service) {
  const gate = held();
  const run = await onR2(service);
  const real = run.page.win.navigator.credentials.get;
  let asking = false;
  run.page.win.navigator.credentials.get = async (options) => {
    asking = true;
    await gate.promise;
    return real(options);
  };
  return { ...run, gate, asking: () => asking };
}

test("a prompt that returns after a newer link sends no finish, draws nothing and keeps nothing", async () => {
  const run = await onPrompt();
  run.page.press("Remove");
  await until(run.asking, "the prompt");
  const before = run.ran.failed;
  run.page.follow(`#${SECOND}`);
  const kept = state(run.removal);
  run.gate.resolve();
  await landed(run, "failed", before);
  assert.ok(startScreen(run.page));
  assert.equal(finishes(run).length, 0);
  empty(run);
  assert.equal(state(run.removal), kept);
});

test("a finish answer that arrives after a newer link draws nothing, keeps no response and changes nothing, whatever it says", async () => {
  for (const late of ["done", "unknown", NON_WORD]) {
    const gate = held();
    const run = await onR2({ removal: () => () => gate.promise });
    run.page.press("Remove");
    await until(() => finishes(run).length === 1, "the finish call");
    assert.notEqual(run.removal.response, null); // the call is open, so the response is kept
    const before = run.ran.settle;
    run.page.follow(`#${SECOND}`);
    empty(run);
    const kept = state(run.removal);
    gate.resolve(late);
    await landed(run, "settle", before);
    assert.ok(startScreen(run.page));
    assert.ok(!run.page.app.textContent.includes(REMOVED));
    assert.equal(state(run.removal), kept, JSON.stringify(late));
    assert.equal(finishes(run).length, 1);
  }
});

test("a newer link while W16 shows drops the kept response at once, with no click", async () => {
  const run = await onR2({ removal: () => "unknown" });
  run.page.press("Remove");
  await until(() => prose(run.page) === PENDING, "W16");
  assert.notEqual(run.removal.response, null);
  const again = run.page.buttons()[0];
  run.page.follow(`#${SECOND}`);
  empty(run);
  again.click(); // the old button does nothing
  assert.equal(run.ran.retry, 0);
  assert.equal(finishes(run).length, 1);
});

/**
 * Hold the check at its last awaited step, the digest of the PRF salt, until the test lets it go or
 * fails it. Returns the gate, a way to know the check reached the hold, and a restore.
 */
function holdCheck(run) {
  const subtle = globalThis.crypto.subtle;
  const real = subtle.digest.bind(subtle);
  const salt = utf8("dmf-copy-prf-v1");
  const out = { gate: held(), reached: false, restore: () => { delete subtle.digest; } };
  subtle.digest = async (name, data) => {
    const bytes = new Uint8Array(data);
    if (bytes.length === salt.length && bytes.every((b, i) => b === salt[i])) {
      out.reached = true;
      await out.gate.promise;
    }
    return real(name, data);
  };
  // The promise of the tap's `remove` call, so a test waits for the flow to end.
  const original = run.removal.remove.bind(run.removal);
  out.ended = null;
  run.removal.remove = (...args) => { out.ended = original(...args); return out.ended; };
  return out;
}

const replacedDuringCheck = async (settle) => {
  const run = await onR2();
  const hold = holdCheck(run);
  try {
    run.page.press("Remove");
    await until(() => hold.reached, "the check to reach its hold");
    run.page.follow(`#${SECOND}`);
    empty(run);
    const kept = state(run.removal);
    const posts = run.stand.posts.length;
    // The page's own entry to the credential API. The guard in `env` refuses a call from a replaced flow,
    // but the flow must not try one.
    const { credentials } = run.removal.s.env;
    const attempt = credentials.get;
    let attempts = 0;
    credentials.get = (...args) => { attempts += 1; return attempt(...args); };
    settle(hold.gate);
    await hold.ended;
    assert.equal(attempts, 0);
    assert.ok(startScreen(run.page));
    assert.ok(!run.page.app.textContent.includes(W18));
    assert.equal(run.credentials.calls.get.length, 0);
    assert.equal(finishes(run).length, 0);
    assert.equal(run.stand.posts.length, posts);
    assert.equal(run.removal.response, null);
    assert.equal(state(run.removal), kept);
  } finally {
    hold.restore();
  }
};

test("a check that finishes after a newer link makes no credential call, sends no finish, draws nothing and keeps nothing", async () => {
  await replacedDuringCheck((gate) => gate.resolve());
});

test("a check that fails after a newer link shows no W18, makes no credential call, sends no finish and keeps nothing", async () => {
  await replacedDuringCheck((gate) => gate.reject(new Error("digest failed")));
});

test("a retry answer that arrives after a newer link draws nothing, keeps no response and changes nothing, whatever it says", async () => {
  for (const late of ["done", "unknown", NON_WORD]) {
    const gate = held();
    const run = await onR2({ removal: (n) => (n === 1 ? "unknown" : () => gate.promise) });
    run.page.press("Remove");
    await until(() => prose(run.page) === PENDING, "W16");
    run.page.press("Try again");
    await until(() => finishes(run).length === 2, "the retry");
    assert.notEqual(run.removal.response, null);
    const before = run.ran.settle;
    run.page.follow(`#${SECOND}`);
    empty(run);
    const kept = state(run.removal);
    gate.resolve(late);
    await landed(run, "settle", before);
    assert.ok(startScreen(run.page));
    assert.equal(state(run.removal), kept, JSON.stringify(late));
    assert.equal(finishes(run).length, 2);
  }
});

test("a click on an entry, on Remove and on Try again after a newer link starts nothing", async () => {
  const run = await onList({ removal: () => "unknown" });
  const entries = run.page.buttons();
  run.page.follow(`#${SECOND}`);
  const before = run.stand.posts.length;
  for (const entry of entries) entry.click();
  assert.equal(run.ran.choose, 0);
  assert.equal(run.stand.posts.length, before);

  const second = await onR2({ removal: () => "unknown" });
  const remove = second.page.buttons()[0];
  second.page.follow(`#${SECOND}`);
  remove.click();
  assert.equal(second.ran.remove, 0);
  assert.equal(finishes(second).length, 0);
  assert.equal(second.credentials.calls.get.length, 0);

  const third = await onR2({ removal: () => "unknown" });
  third.page.press("Remove");
  await until(() => prose(third.page) === PENDING, "W16");
  const again = third.page.buttons()[0];
  third.page.follow(`#${SECOND}`);
  again.click();
  assert.equal(third.ran.retry, 0);
  assert.equal(finishes(third).length, 1);
  assert.ok(startScreen(third.page));
});

test("a newer link leaves no timer of the old flow, while R1 shows and while the list is in flight", async () => {
  const shown = await onList();
  assert.equal(shown.page.clock.waiting, 1);
  shown.page.follow(`#${SECOND}`);
  assert.equal(shown.page.clock.waiting, 0);
  const gate = held();
  const loading = await setup({ list: () => () => gate.promise });
  await until(() => listings(loading).length === 1, "the listing call");
  assert.equal(loading.page.clock.waiting, 1);
  loading.page.follow(`#${SECOND}`);
  assert.equal(loading.page.clock.waiting, 0);
  gate.resolve(PASSKEYS);
  await until(() => loading.ran.replaced > 0, "the page to take the late list");
  assert.equal(loading.page.clock.waiting, 0);
});

test("W2 never shows for a replaced session while R1's clock runs", async () => {
  const run = await onList();
  run.page.follow(`#${SECOND}`);
  await run.page.clock.advance(SESSION_MS * 2);
  assert.ok(!run.page.app.textContent.includes(TEXT.otherEnded));
  assert.ok(startScreen(run.page));
  assert.equal(run.stand.posts.length, 1);
});
