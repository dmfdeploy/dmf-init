// The page's own view: the screen that a link's name opens, the start screen, the code screen,
// the passkey's name screen, the wait for the result and its end, and a flow that a newer link
// replaced. The two roles are scripted; a controllable clock and a scripted service stand in for
// time and for the service.

import assert from "node:assert/strict";
import test from "node:test";

import { mount, readLink } from "../../src/dmf_init/approval/page/main.js";
import { RESULT_ASK, SESSION_MS } from "../../src/dmf_init/approval/page/result.js";
import { TEXT } from "../../src/dmf_init/approval/page/text.js";
import { fakePage } from "./support/dom.mjs";
import { CREDENTIAL_ID, newDeviceService, serveFetch } from "./support/service.mjs";
import { until } from "./support/wait.mjs";

const FIRST = "AAECAwQFBgcICQoLDA0ODw";
const SECOND = "EBESExQVFhcYGRobHB0eHw";
const CHARACTERS = "P24O MYH5 FW4E RT4P";
const CREDENTIAL = CREDENTIAL_ID;
const MAKE = "Make passkey";

// W2's text for the new device, and W9's, as the plan words them.
const ENDED = "This session has ended, and this page can't tell whether the passkey was added. Look at the "
  + "approving device, or at the installer at a first enrollment. If it says the passkey was added, you are "
  + "done. If it says the change hasn't finished, follow its text and don't start a new session.";
const DIFFER = "If the 16 characters differ, cancel here and on the other device, and don't confirm there. "
  + "Someone else may have made a passkey.";

const approver = (groups) => ({
  runEnrolled: async (env) => { assert.equal(await env.confirm(CHARACTERS), true); return { groups }; },
});
const newDevice = () => ({ runNewDevice: async () => ({ fingerprint: CHARACTERS, credentialId: CREDENTIAL }) });
const texts = (page) => page.buttons().map((b) => b.textContent);
const fields = (page) => page.app.find((n) => n.tag === "input");
const ids = (page, id) => page.app.find((n) => n.attributes.id === id);
const startScreen = (page) => /^What do you want to do\?/.test(page.app.textContent);
const onN3 = (page) => texts(page).includes("Cancel");
const confirming = (page) => texts(page).includes("They match");

/** A page at `fragment` whose requests go to a scripted service. Returns the page and its records. */
function serve(fragment, service = {}, flows = newDevice()) {
  const page = fakePage(fragment);
  const stand = newDeviceService(service);
  const seen = [];
  page.win.fetch = serveFetch(stand, seen);
  mount(page.doc, page.win, flows);
  const asked = () => stand.posts.filter((p) => p.path === "/v1/enroll/result");
  return { page, stand, seen, asked };
}

/** A later enrollment's new device, after "Make passkey": on N3 with its first call made. */
async function onWait(service, fragment = `#${FIRST}.new`) {
  const run = serve(fragment, service);
  run.page.press(MAKE);
  await until(() => onN3(run.page) && run.asked().length >= 1, "N3 shown and the first result call made");
  return run;
}

const held = () => { const out = {}; out.promise = new Promise((resolve) => { out.resolve = resolve; }); return out; };

// ---- the link's form ----

test("readLink reads a session ID alone, or followed by a dot and one of the four names", () => {
  assert.deepEqual(readLink(`#${FIRST}`), { session: FIRST, name: null });
  for (const name of ["first", "new", "approve", "remove"]) {
    assert.deepEqual(readLink(`#${FIRST}.${name}`), { session: FIRST, name });
  }
});

test("a name outside the four, or in another form, is no name", () => {
  for (const tail of [".", ".other", ".First", ".approve.new", ".new ", ".new/", ".new?x", ".%6Eew"]) {
    assert.deepEqual(readLink(`#${FIRST}${tail}`), { session: FIRST, name: null }, tail);
  }
});

test("a fragment with no readable 22-character ID first has no link", () => {
  for (const fragment of ["", "#", `#${FIRST.slice(1)}`, `#${FIRST}A`, `#.new`, `#new.${FIRST}`, `#${FIRST}new`,
    `#${FIRST.slice(1)}!.new`]) {
    assert.equal(readLink(fragment), null, fragment);
  }
});

// ---- what each name opens (case 71) ----

test("a link opened in a tab that shows the page replaces the missing-link message", () => {
  const page = fakePage("");
  mount(page.doc, page.win, {});
  assert.equal(page.app.textContent, TEXT.noLink);
  page.follow(`#${FIRST}`);
  assert.notEqual(page.app.textContent, TEXT.noLink);
  assert.equal(page.buttons().length, 3);
});

test("a link with a name but no session ID shows the missing-link message", () => {
  const page = fakePage("#new");
  mount(page.doc, page.win, {});
  assert.equal(page.app.textContent, TEXT.noLink);
});

test("first opens P1: the code prompt, a code field of 8 characters and Continue", () => {
  const page = fakePage(`#${FIRST}.first`);
  mount(page.doc, page.win, {});
  const [prompt] = page.app.find((n) => n.tag === "label");
  assert.equal(prompt.textContent, "Enter the code that the installer shows.");
  assert.equal(fields(page).length, 1);
  assert.equal(fields(page)[0].attributes.maxlength, "8");
  assert.deepEqual(texts(page), ["Continue"]);
});

test("new opens N1: the name field with its proposal and the button Make passkey", () => {
  const page = fakePage(`#${FIRST}.new`);
  mount(page.doc, page.win, {});
  assert.deepEqual(texts(page), [MAKE]);
  assert.equal(ids(page, "label").length, 1);
  assert.equal(ids(page, "code").length, 0);
});

test("approve opens A1 and starts the approving flow at once, with no button to press first", async () => {
  const page = fakePage(`#${FIRST}.approve`);
  const seen = [];
  mount(page.doc, page.win, { runEnrolled: async (env, session) => {
    seen.push(session);
    await env.confirm(CHARACTERS);
    return { groups: [] };
  } });
  await until(() => confirming(page), "A1's confirmation buttons");
  assert.deepEqual(seen, [FIRST]);
  assert.deepEqual(texts(page), ["They match", "They differ, cancel"]);
});

test("remove opens the start screen, and so do no name and an unreadable name", () => {
  for (const tail of [".remove", "", ".other", "."]) {
    const page = fakePage(`#${FIRST}${tail}`);
    mount(page.doc, page.win, {});
    assert.match(page.app.textContent, /^What do you want to do\?/, tail);
    assert.deepEqual(texts(page), ["Set up the first passkey", "Add a passkey on this device", "Approve a new device"], tail);
  }
});

// ---- the start screen ----

test("S offers three choices and no removal, and a choice shows its screen alone", async () => {
  const page = fakePage(`#${FIRST}`);
  mount(page.doc, page.win, approver([]));
  assert.ok(!page.app.textContent.includes("Remove"));
  page.press("Set up the first passkey");
  assert.deepEqual(texts(page), ["Continue"]);
  assert.ok(!page.app.textContent.includes("What do you want to do?"));
  page.follow(`#${FIRST}`);
  page.press("Add a passkey on this device");
  assert.deepEqual(texts(page), [MAKE]);
  page.follow(`#${FIRST}`);
  page.press("Approve a new device");
  await until(() => confirming(page), "A1's confirmation buttons");
  assert.deepEqual(texts(page), ["They match", "They differ, cancel"]);
});

test("the button that adds a passkey on this device is named Make passkey on N1", () => {
  const page = fakePage(`#${FIRST}.new`);
  mount(page.doc, page.win, {});
  assert.ok(!texts(page).includes("Add a passkey on this device"));
  assert.ok(texts(page).includes(MAKE));
});

// ---- P1 and N1 ----

test("Continue keeps the code, clears the field, sends nothing and opens N1", () => {
  const { page, seen } = serve(`#${FIRST}.first`);
  const [field] = fields(page);
  field.value = " abcd2345 ";
  page.press("Continue");
  assert.equal(field.value, "");
  assert.deepEqual(texts(page), [MAKE]);
  assert.deepEqual(seen, []);
});

test("Continue with an empty field sends nothing, stays on P1 and opens no N1", async () => {
  for (const typed of ["", "   "]) {
    const { page, seen } = serve(`#${FIRST}.first`);
    const [field] = fields(page);
    field.value = typed;
    page.press("Continue");
    await page.clock.advance(RESULT_ASK.everyMs);
    assert.deepEqual(texts(page), ["Continue"], JSON.stringify(typed));
    assert.equal(ids(page, "label").length, 0);
    assert.equal(fields(page).length, 1);
    assert.deepEqual(seen, []);
  }
});

test("after an empty Continue a non-empty code opens N1 as a first enrollment", async () => {
  const { page } = serve(`#${FIRST}.first`);
  const [field] = fields(page);
  page.press("Continue");
  field.value = "abcd2345";
  page.press("Continue");
  assert.deepEqual(texts(page), [MAKE]);
  page.press(MAKE);
  await until(() => onN3(page), "N3 at a first enrollment");
  assert.equal(ids(page, "fingerprint")[0].textContent.startsWith("Check that the installer"), true);
});

test("a first enrollment sends the code once, and a later one sends none", async () => {
  const codes = [];
  const flows = { runNewDevice: async (_env, _session, code) => { codes.push(code); return { fingerprint: CHARACTERS, credentialId: CREDENTIAL }; } };
  const first = fakePage(`#${FIRST}.first`);
  first.win.fetch = serveFetch(newDeviceService());
  mount(first.doc, first.win, flows);
  fields(first)[0].value = "abcd2345";
  first.press("Continue");
  first.press(MAKE);
  await until(() => onN3(first), "N3 at a first enrollment");
  const later = fakePage(`#${FIRST}.new`);
  later.win.fetch = serveFetch(newDeviceService());
  mount(later.doc, later.win, flows);
  later.press(MAKE);
  await until(() => onN3(later), "N3 at a later enrollment");
  assert.deepEqual(codes, ["ABCD2345", ""]);
});

// ---- N3: the wait ----

test("N3 asks the new device's question, names the approving device and offers Cancel", async () => {
  const { page } = await onWait();
  assert.equal(ids(page, "fingerprint")[0].textContent, `Check that the approving device shows these 16 characters: ${CHARACTERS}.`);
  assert.ok(page.app.textContent.includes("Approve on the other device. A session lasts 10 minutes."));
  assert.equal(TEXT.waiting, "Approve on the other device. A session lasts 10 minutes.");
  assert.deepEqual(texts(page), ["Cancel"]);
  assert.ok(!page.app.textContent.includes("Step"));
});

test("at a first enrollment N3 names the installer", async () => {
  const run = serve(`#${FIRST}.first`);
  fields(run.page)[0].value = "abcd2345";
  run.page.press("Continue");
  run.page.press(MAKE);
  await until(() => onN3(run.page), "N3 at a first enrollment");
  assert.equal(ids(run.page, "fingerprint")[0].textContent, `Check that the installer shows these 16 characters: ${CHARACTERS}.`);
});

test("the page asks for the result on its own, with its credential ID and nothing else", async () => {
  const { page, asked } = await onWait();
  assert.equal(asked().length, 1);
  assert.deepEqual(asked()[0].body, { session: FIRST, credential: CREDENTIAL });
  await page.clock.advance(RESULT_ASK.everyMs);
  assert.equal(asked().length, 2);
});

test("the answer not-yet leaves N3 as it was", async () => {
  const { page } = await onWait();
  const before = page.app.textContent;
  await page.clock.advance(RESULT_ASK.everyMs * 3);
  assert.equal(page.app.textContent, before);
  assert.deepEqual(texts(page), ["Cancel"]);
});

test("the answer done shows N4's message alone: no button, no characters, no field, no warning", async () => {
  const { page, asked } = await onWait({ result: (n) => (n === 2 ? "done" : "not-yet") });
  await page.clock.advance(RESULT_ASK.everyMs);
  assert.equal(page.app.textContent, "This passkey is enrolled. It can approve from now on.");
  assert.equal(page.buttons().length, 0);
  assert.equal(fields(page).length, 0);
  assert.equal(ids(page, "fingerprint").length, 0);
  assert.equal(page.app.find((n) => n.attributes.class === "warning").length, 0);
  await page.clock.advance(SESSION_MS);
  assert.equal(asked().length, 2);
});

test("a refused result call leaves N3 unchanged, shows no cause and the page asks again", async () => {
  const { page, asked } = await onWait({ result: (n) => (n < 3 ? "refuse" : "not-yet") });
  const before = page.app.textContent;
  await page.clock.advance(RESULT_ASK.everyMs * 3);
  assert.equal(page.app.textContent, before);
  assert.ok(asked().length >= 4);
  for (const text of [TEXT.link, TEXT.mismatch, "Nothing was", "start again", "Start again"]) {
    assert.ok(!page.app.textContent.includes(text), text);
  }
  assert.deepEqual(texts(page), ["Cancel"]);
});

test("an answer that is neither done nor not-yet is handled like a refusal: N3 unchanged, no text, asks again", async () => {
  const raw = { raw: { result: "maybe" } };
  const { page, asked } = await onWait({ result: (n) => (n < 4 ? raw : "not-yet") });
  const before = page.app.textContent;
  await page.clock.advance(RESULT_ASK.everyMs * 3);
  await until(() => asked().length >= 4, "the fourth result call");
  assert.equal(page.app.textContent, before);
  for (const text of [TEXT.link, TEXT.mismatch, "Nothing was", "start again", "Start again"]) {
    assert.ok(!page.app.textContent.includes(text), text);
  }
  assert.deepEqual(texts(page), ["Cancel"]);
  assert.ok(ids(page, "fingerprint").length === 1);
});

test("the credential ID shows in no text and no attribute of the page", async () => {
  const { page } = await onWait();
  await page.clock.advance(RESULT_ASK.everyMs * 2);
  const everything = page.app.find(() => true).map((n) => JSON.stringify([n.textContent, n.attributes, n.value])).join("");
  assert.ok(!everything.includes(CREDENTIAL));
});

// ---- Cancel ----

test("Cancel stops the asking, sends nothing, removes itself and shows W9 with the characters still shown", async () => {
  const { page, asked, seen } = await onWait();
  const sent = seen.length;
  page.press("Cancel");
  assert.ok(page.app.textContent.endsWith(DIFFER));
  assert.equal(page.buttons().length, 0);
  assert.ok(page.app.textContent.includes(CHARACTERS));
  assert.ok(!page.app.textContent.includes("Nothing was changed"));
  await page.clock.advance(SESSION_MS * 2);
  assert.equal(asked().length, 1);
  assert.equal(seen.length, sent);
});

test("Cancel makes no credential call", async () => {
  const { page } = await onWait();
  let called = 0;
  page.win.navigator.credentials = { create: () => { called += 1; }, get: () => { called += 1; } };
  page.press("Cancel");
  await page.clock.advance(SESSION_MS);
  assert.equal(called, 0);
});

test("an answer in flight when Cancel is pressed draws nothing", async () => {
  const wait = held();
  const { page, asked } = await onWait({ result: (n) => (n === 1 ? () => wait.promise : "not-yet") });
  page.press("Cancel");
  const after = page.app.textContent;
  wait.resolve("done");
  await page.clock.advance(RESULT_ASK.everyMs * 2);
  await until(() => page.app.textContent.endsWith(DIFFER), "W9's text still shown");
  assert.equal(page.app.textContent, after);
  assert.equal(asked().length, 1);
});

// ---- the 10 minutes ----

test("when the 10 minutes pass on N3 the page shows W2's text and no button, and stops asking", async () => {
  const { page, asked } = await onWait();
  await page.clock.advance(SESSION_MS - 1);
  assert.deepEqual(texts(page), ["Cancel"]);
  await page.clock.advance(1);
  assert.ok(page.app.textContent.endsWith(ENDED));
  assert.equal(TEXT.ended, ENDED);
  assert.equal(page.buttons().length, 0);
  await page.clock.advance(SESSION_MS);
  assert.equal(asked().length, RESULT_ASK.maxCalls);
});

test("after the call bound the page stays on N3, Cancel works, and W2 shows at the 10 minutes", async () => {
  const kept = RESULT_ASK.maxCalls;
  RESULT_ASK.maxCalls = 2;
  try {
    const { page, asked } = await onWait();
    await page.clock.advance(RESULT_ASK.everyMs * 5);
    assert.equal(asked().length, 2);
    assert.deepEqual(texts(page), ["Cancel"]);
    await page.clock.advance(SESSION_MS);
    assert.ok(page.app.textContent.endsWith(ENDED));
  } finally {
    RESULT_ASK.maxCalls = kept;
  }
});

test("Cancel still works after the call bound", async () => {
  const kept = RESULT_ASK.maxCalls;
  RESULT_ASK.maxCalls = 1;
  try {
    const { page } = await onWait();
    await page.clock.advance(RESULT_ASK.everyMs * 2);
    page.press("Cancel");
    assert.ok(page.app.textContent.endsWith(DIFFER));
  } finally {
    RESULT_ASK.maxCalls = kept;
  }
});

test("the page's clock starts when it reads the link, not when N3 shows", async () => {
  const run = serve(`#${FIRST}.new`);
  await run.page.clock.advance(SESSION_MS - 1000);
  run.page.press(MAKE);
  await until(() => onN3(run.page), "N3");
  assert.deepEqual(texts(run.page), ["Cancel"]);
  await run.page.clock.advance(1000);
  assert.ok(run.page.app.textContent.endsWith(ENDED));
});

// ---- no call carries a name (case 66) ----

test("no request carries a screen name, and the fragment leaves the address bar", async () => {
  for (const name of ["first", "new", "approve", "remove"]) {
    const run = serve(`#${FIRST}.${name}`, { result: (n) => (n < 2 ? "not-yet" : "done") });
    if (name === "first") { fields(run.page)[0].value = "abcd2345"; run.page.press("Continue"); }
    if (name === "first" || name === "new") { run.page.press(MAKE); await run.page.clock.advance(RESULT_ASK.everyMs); }
    assert.equal(run.page.win.location.hash, "", name);
    assert.equal(run.page.win.location.path, "/", name);
    if (name === "first" || name === "new") assert.ok(run.seen.length >= 2, name);
    const text = JSON.stringify(run.seen);
    assert.ok(!text.includes(`.${name}`), name);
    for (const word of ["first", "new", "approve", "remove"]) assert.ok(!text.toLowerCase().includes(`"${word}"`), word);
  }
});

// ---- the approving device and what it shows ----

test("a second link starts the flow for the second session", async () => {
  const page = fakePage(`#${FIRST}.approve`);
  const seen = [];
  mount(page.doc, page.win, { runEnrolled: async (_env, session) => { seen.push(session); return { groups: [] }; },
    runNewDevice: async () => "X" });
  page.follow(`#${SECOND}.approve`);
  await until(() => seen.length === 2, "the second session's flow to start");
  assert.deepEqual(seen, [FIRST, SECOND]);
  assert.equal(page.win.location.hash, ""); // the fragment leaves the address again
});

test("the second-passkey warning says Recommended once, with its icon", async () => {
  const page = fakePage(`#${FIRST}.approve`);
  mount(page.doc, page.win, approver([]));
  await until(() => confirming(page), "A1's confirmation buttons");
  page.press("They match");
  await until(() => page.app.find((n) => n.attributes.class === "warning").length === 1, "the warning");
  const [warning] = page.app.find((n) => n.attributes.class === "warning");
  assert.equal(warning.textContent.match(/Recommended/g).length, 1);
  assert.match(warning.textContent, /^⚠ Recommended: Add a second passkey/);
});

test("after the new passkey was added the approver's page has no buttons and no fingerprint", async () => {
  const page = fakePage(`#${FIRST}.approve`);
  mount(page.doc, page.win, approver([]));
  await until(() => confirming(page), "A1's confirmation buttons");
  assert.ok(ids(page, "fingerprint").length === 1);
  page.press("They match");
  await until(() => page.app.textContent.includes(TEXT.enrolled), "A3's message");
  assert.match(page.app.textContent, new RegExp(TEXT.enrolled));
  assert.equal(page.buttons().length, 0);
  assert.equal(ids(page, "fingerprint").length, 0);
  assert.equal(fields(page).length, 0);
});

// ---- a flow that a newer link replaced sends nothing more ----

const withNetwork = (page) => {
  const sent = [];
  page.win.fetch = async (path) => { sent.push(path); return { status: 200, json: async () => ({}) }; };
  return sent;
};

test("an approver whose assertion returns after a newer link sends no release and no commit", async () => {
  const page = fakePage(`#${FIRST}.approve`);
  const sent = withNetwork(page);
  const prompt = held();
  let asking = false;
  let ended = false;
  page.win.navigator.credentials = { get: () => { asking = true; return prompt.promise; } };
  mount(page.doc, page.win, { runEnrolled: async (env) => {
    try {
      await env.credentials.get({});
      await env.post("/finish", {});
      return { groups: [] };
    } finally {
      ended = true;
    }
  } });
  await until(() => asking, "the assertion call");
  page.follow(`#${SECOND}`);
  prompt.resolve({});
  await until(() => ended, "the replaced flow to end");
  assert.ok(startScreen(page));
  assert.deepEqual(sent, []);
});

test("a new device replaced during its create call sends no finish request", async () => {
  const page = fakePage(`#${FIRST}.new`);
  const sent = withNetwork(page);
  const prompt = held();
  let creating = false;
  let ended = false;
  page.win.navigator.credentials = { create: () => { creating = true; return prompt.promise; } };
  mount(page.doc, page.win, { runNewDevice: async (env) => {
    try {
      await env.post("/begin", {});
      await env.credentials.create({});
      await env.post("/finish", {});
      return { fingerprint: CHARACTERS, credentialId: CREDENTIAL };
    } finally {
      ended = true;
    }
  } });
  page.press(MAKE);
  await until(() => creating, "the create call");
  page.follow(`#${SECOND}`);
  prompt.resolve({});
  await until(() => ended, "the replaced flow to end");
  assert.ok(startScreen(page));
  assert.deepEqual(sent, ["/begin"]);
});

test("a flow that no newer link replaced still runs to the end", async () => {
  const page = fakePage(`#${FIRST}.approve`);
  const sent = withNetwork(page);
  page.win.navigator.credentials = { get: async () => ({}) };
  mount(page.doc, page.win, { runEnrolled: async (env) => {
    await env.credentials.get({});
    await env.post("/finish", {});
    return { groups: [] };
  } });
  await until(() => page.app.textContent.includes(TEXT.enrolled), "A3's message");
  assert.deepEqual(sent, ["/finish"]);
});

test("a click on They match after a newer link replaced the session rejects and sends nothing", async () => {
  const page = fakePage(`#${FIRST}.approve`);
  const sent = withNetwork(page);
  let outcome = "pending";
  mount(page.doc, page.win, { runEnrolled: async (env) => {
    try {
      outcome = await env.confirm(CHARACTERS);
    } catch {
      outcome = "rejected";
      throw new Error("stopped");
    }
    await env.post("/finish", {});
    return { groups: [] };
  } });
  await until(() => confirming(page), "A1's confirmation buttons");
  const yes = page.buttons().find((b) => b.textContent === "They match");
  page.follow(`#${SECOND}`);
  yes.click();
  await until(() => outcome !== "pending", "the click's outcome");
  assert.equal(outcome, "rejected");
  assert.deepEqual(sent, []);
});

test("a result answer that arrives after a newer link draws nothing and sends nothing", async () => {
  const wait = held();
  const { page, asked } = await onWait({ result: (n) => (n === 1 ? () => wait.promise : "not-yet") });
  page.follow(`#${SECOND}`);
  const screen = page.app.textContent;
  wait.resolve("done");
  await page.clock.advance(RESULT_ASK.everyMs * 2);
  await until(() => startScreen(page), "the replacing session's screen");
  assert.equal(page.app.textContent, screen);
  assert.ok(!page.app.textContent.includes(TEXT.enrolledHere));
  await page.clock.advance(SESSION_MS);
  assert.equal(asked().length, 1);
});

test("a newer link while the page waits between two calls leaves no further call", async () => {
  const { page, asked } = await onWait();
  page.follow(`#${SECOND}`);
  await page.clock.advance(SESSION_MS * 2);
  assert.equal(asked().length, 1);
});

test("a click on Cancel after a newer link has no effect", async () => {
  const { page, asked } = await onWait();
  const cancel = page.buttons().find((b) => b.textContent === "Cancel");
  page.follow(`#${SECOND}`);
  const screen = page.app.textContent;
  cancel.click();
  assert.equal(page.app.textContent, screen);
  assert.ok(!page.app.textContent.includes(DIFFER));
  await page.clock.advance(SESSION_MS);
  assert.equal(asked().length, 1);
});

test("W2 never shows for a replaced session", async () => {
  const { page } = await onWait();
  page.follow(`#${SECOND}`);
  await page.clock.advance(SESSION_MS * 2);
  assert.ok(!page.app.textContent.includes(ENDED));
  assert.match(page.app.textContent, /^What do you want to do\?/);
});

test("a click on S's choices after a newer link has no effect", () => {
  const page = fakePage(`#${FIRST}`);
  mount(page.doc, page.win, {});
  const old = page.buttons();
  page.follow(`#${SECOND}.new`);
  const screen = page.app.textContent;
  for (const button of old) button.click();
  assert.equal(page.app.textContent, screen);
  assert.deepEqual(texts(page), [MAKE]);
});

test("a click on P1's Continue after a newer link has no effect", () => {
  const page = fakePage(`#${FIRST}.first`);
  mount(page.doc, page.win, {});
  fields(page)[0].value = "abcd2345";
  const next = page.buttons()[0];
  page.follow(`#${SECOND}`);
  const screen = page.app.textContent;
  next.click();
  assert.equal(page.app.textContent, screen);
  assert.match(page.app.textContent, /^What do you want to do\?/);
});

test("a click on N1's Make passkey after a newer link starts no flow", async () => {
  const page = fakePage(`#${FIRST}.new`);
  let started = 0;
  mount(page.doc, page.win, { runNewDevice: async () => { started += 1; return { fingerprint: CHARACTERS, credentialId: CREDENTIAL }; } });
  const make = page.buttons()[0];
  page.follow(`#${SECOND}`);
  make.click();
  await page.clock.advance(1);
  await until(() => startScreen(page), "the replacing session's screen");
  assert.equal(started, 0);
});

// ---- the page's clock at N3, and a second click on Make passkey ----

/** A page on N1 whose new-device flow waits until the test lets it go, and counts its starts. */
function gated(service = {}) {
  const gate = held();
  const count = { started: 0 };
  const flows = { runNewDevice: async () => { count.started += 1; await gate.promise; return { fingerprint: CHARACTERS, credentialId: CREDENTIAL }; } };
  const run = serve(`#${FIRST}.new`, service, flows);
  return { ...run, gate, count, make: run.page.buttons()[0] };
}

test("when the clock is past the 10 minutes before Make passkey resolves, W2 is the last screen: no Cancel, no result call", async () => {
  const { page, asked, gate, make } = gated();
  make.click();
  await page.clock.advance(SESSION_MS + 1000);
  gate.resolve();
  await until(() => page.app.textContent.endsWith(ENDED), "W2's text shown");
  assert.equal(page.buttons().length, 0);
  assert.ok(!texts(page).includes("Cancel"));
  await page.clock.advance(SESSION_MS);
  assert.equal(asked().length, 0);
  assert.ok(page.app.textContent.endsWith(ENDED));
});

test("when the clock is exactly at the 10 minutes before Make passkey resolves, W2 is the last screen", async () => {
  const { page, asked, gate, make } = gated();
  make.click();
  await page.clock.advance(SESSION_MS);
  gate.resolve();
  await until(() => page.app.textContent.endsWith(ENDED), "W2's text shown");
  assert.equal(page.buttons().length, 0);
  assert.equal(asked().length, 0);
});

test("a second click on Make passkey while a flow runs starts nothing: one flow, one result call at a time", async () => {
  const wait = held();
  const { page, asked, gate, count, make, seen } = gated({ result: () => () => wait.promise });
  make.click();
  make.click();
  await page.clock.advance(1);
  assert.equal(count.started, 1);
  gate.resolve();
  await until(() => onN3(page) && asked().length >= 1, "N3 shown and the first result call made");
  make.click(); // the flow has finished its first step: still the session's one flow
  await page.clock.advance(RESULT_ASK.everyMs * 3);
  assert.equal(count.started, 1);
  assert.equal(asked().length, 1); // the held call blocks the next
  assert.equal(seen.filter((r) => r.url === "/v1/enroll/result").length, 1);
});

test("Cancel after a double click stops every asking", async () => {
  const { page, asked, gate, make } = gated();
  make.click();
  make.click();
  gate.resolve();
  await until(() => onN3(page) && asked().length >= 1, "N3 shown and the first result call made");
  page.press("Cancel");
  const before = asked().length;
  await page.clock.advance(SESSION_MS * 2);
  assert.equal(asked().length, before);
  assert.equal(before, 1);
});

test("the result calls of a session stay within the bound whatever clicks happen", async () => {
  const kept = RESULT_ASK.maxCalls;
  RESULT_ASK.maxCalls = 3;
  try {
    const { page, asked, gate, make } = gated();
    make.click();
    make.click();
    gate.resolve();
    await until(() => onN3(page) && asked().length >= 1, "N3 shown and the first result call made");
    make.click();
    await page.clock.advance(RESULT_ASK.everyMs * 20);
    assert.equal(asked().length, 3);
  } finally {
    RESULT_ASK.maxCalls = kept;
  }
});

test("after a failed flow Make passkey works again, and a click during the retry starts nothing", async () => {
  const page = fakePage(`#${FIRST}.new`);
  const stand = newDeviceService();
  page.win.fetch = serveFetch(stand);
  const retry = held();
  let started = 0;
  mount(page.doc, page.win, { runNewDevice: async () => {
    started += 1;
    if (started === 1) throw new Error("the prompt was cancelled");
    await retry.promise;
    return { fingerprint: CHARACTERS, credentialId: CREDENTIAL };
  } });
  const make = page.buttons()[0];
  make.click();
  await until(() => started === 1 && !/Waiting for the passkey prompt/.test(page.app.textContent), "the failure shown");
  assert.ok(!onN3(page));
  make.click();
  make.click();
  await page.clock.advance(1);
  assert.equal(started, 2);
  retry.resolve();
  await until(() => onN3(page), "N3 after the retry");
});
