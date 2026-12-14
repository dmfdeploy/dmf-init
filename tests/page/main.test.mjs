// The page's own view: the screen that a link's name opens, the start screen, the code screen,
// the passkey's name screen, the wait for the result and its end, and a flow that a newer link
// replaced. The two roles are scripted; a controllable clock and a scripted service stand in for
// time and for the service.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { runEnrolled as realRunEnrolled } from "../../src/dmf_init/approval/page/enrolled.js";
import { runNewDevice as realNewDevice } from "../../src/dmf_init/approval/page/newdevice.js";
import { RegisterRefused } from "../../src/dmf_init/approval/page/errortext.js";
import { mount, readLink } from "../../src/dmf_init/approval/page/main.js";
import { RESULT_ASK, SESSION_MS, WAIT_HINT_MS } from "../../src/dmf_init/approval/page/result.js";
import { Screens } from "../../src/dmf_init/approval/page/screens.js";
import { TEXT } from "../../src/dmf_init/approval/page/text.js";
import { fromHex, toB64url } from "../../src/dmf_init/approval/page/bytes.js";
import { fakeCredentials, makeKey } from "./support/authenticator.mjs";
import { fakePage } from "./support/dom.mjs";
import { CREDENTIAL_ID, newDeviceService, serveFetch } from "./support/service.mjs";
import { A2, N1B, N2, approveA2, confirmN2, finish, makeAndConfirm, onScreen, stages } from "./support/stages.mjs";
import { detailsOf, screenText, statusLine, textWithoutInfo } from "./support/message.mjs";
import { until } from "./support/wait.mjs";

const FIRST = "AAECAwQFBgcICQoLDA0ODw";
const SECOND = "EBESExQVFhcYGRobHB0eHw";
const CHARACTERS = "P24O MYH5 FW4E RT4P";
const CREDENTIAL = CREDENTIAL_ID;
const MAKE = "Make passkey";
const CREDENTIAL_ID_BYTES = Uint8Array.from({ length: 16 }, (_, i) => 0x40 + i);

// W2's texts for the new device, and W9's, as the plan words them.
const ENDED_FIRST = "This session has ended. Check the installer to see if the passkey was added, and don't start a new session until you know.";
const ENDED_LATER = "This session has ended. Check the approving device to see if the passkey was added, and don't start a new session until you know.";
const DIFFER = "Cancel on the other device too, and don't confirm there. Don't start a new session until you know the result.";

// W12's own text, and the plan's W3 for each kind of enrollment, N1's wait text and A1's sentence.
const W12 = "The service refused this step. Don't start a new session until you know the result.";
const W3_FIRST = "This didn't work. Follow the installer's text, and don't start a new session until you know the result.";
const W3_LATER = "This didn't work. Follow the approving device's text, and don't start a new session until you know the "
  + "result.";
const MAKING = "Making the passkey. Confirm with your fingerprint, face, or PIN when asked.";
const statusOf = statusLine;

const approver = (groups) => ({
  runEnrolled: async (env) => { assert.equal(await env.confirm(CHARACTERS), true); return { groups }; },
});
const made = { fingerprint: CHARACTERS, credentialId: CREDENTIAL };
const newDevice = () => ({ runNewDevice: async () => stages(made) });
const texts = (page) => page.buttons().map((b) => b.textContent);
const fields = (page) => page.app.find((n) => n.tag === "input");
const ids = (page, id) => page.app.find((n) => n.attributes.id === id);
const startScreen = (page) => /^What do you want to do\?/.test(screenText(page));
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
  await makeAndConfirm(run.page);
  await until(() => onN3(run.page) && run.asked().length >= 1, "N3 shown and the first result call made");
  return run;
}

const held = () => { const out = {}; out.promise = new Promise((resolve) => { out.resolve = resolve; }); return out; };

// ---- the link's form ----

test("readLink reads a session ID alone, or followed by a dot and one of the four names", () => {
  assert.deepEqual(readLink(`#${FIRST}`), { session: FIRST, name: null });
  for (const name of ["first", "new", "approve", "remove", "unseal"]) {
    assert.deepEqual(readLink(`#${FIRST}.${name}`), { session: FIRST, name });
  }
});

test("a name outside the five, or in another form, is no name", () => {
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
  assert.equal(screenText(page), TEXT.noLink);
  page.follow(`#${FIRST}`);
  assert.notEqual(screenText(page), TEXT.noLink);
  assert.equal(page.buttons().length, 4);
});

test("a link with a name but no session ID shows the missing-link message", () => {
  const page = fakePage("#new");
  mount(page.doc, page.win, {});
  assert.equal(screenText(page), TEXT.noLink);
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

test("remove opens R1 and asks for the list at once, and no name and an unreadable name open the start screen", async () => {
  const run = serve(`#${FIRST}.remove`);
  await until(() => run.stand.posts.length === 1, "the listing call");
  assert.deepEqual(run.stand.posts[0], { path: "/v1/enroll/begin", body: { session: FIRST, step: "remove-approve" } });
  assert.ok(!startScreen(run.page));
  for (const tail of ["", ".other", "."]) {
    const page = fakePage(`#${FIRST}${tail}`);
    mount(page.doc, page.win, {});
    assert.match(screenText(page), /^What do you want to do\?/, tail);
    assert.deepEqual(texts(page), ["Set up the first passkey", "Add a passkey on this device", "Approve a new device",
      "Remove a passkey"], tail);
  }
});

// ---- the start screen ----

test("S offers four choices, and a choice shows its screen alone", async () => {
  const page = fakePage(`#${FIRST}`);
  page.win.fetch = serveFetch(newDeviceService());
  mount(page.doc, page.win, approver([]));
  assert.ok(texts(page).includes("Remove a passkey"));
  page.press("Set up the first passkey");
  assert.deepEqual(texts(page), ["Continue"]);
  assert.ok(!screenText(page).includes("What do you want to do?"));
  page.follow(`#${FIRST}`);
  page.press("Add a passkey on this device");
  assert.deepEqual(texts(page), [MAKE]);
  page.follow(`#${FIRST}`);
  page.press("Approve a new device");
  await until(() => confirming(page), "A1's confirmation buttons");
  assert.deepEqual(texts(page), ["They match", "They differ, cancel"]);
  page.follow(`#${FIRST}`);
  page.press("Remove a passkey");
  await until(() => texts(page).length === 2, "R1's entries");
  assert.ok(!screenText(page).includes("What do you want to do?"));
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
  await makeAndConfirm(page);
  await until(() => onN3(page), "N3 at a first enrollment");
  assert.equal(ids(page, "fingerprint")[0].textContent.startsWith("Check that the installer"), true);
});

test("a first enrollment sends the code once, and a later one sends none", async () => {
  const codes = [];
  const flows = { runNewDevice: async (_env, _session, code) => { codes.push(code); return stages(made); } };
  const first = fakePage(`#${FIRST}.first`);
  first.win.fetch = serveFetch(newDeviceService());
  mount(first.doc, first.win, flows);
  fields(first)[0].value = "abcd2345";
  first.press("Continue");
  await makeAndConfirm(first);
  await until(() => onN3(first), "N3 at a first enrollment");
  const later = fakePage(`#${FIRST}.new`);
  later.win.fetch = serveFetch(newDeviceService());
  mount(later.doc, later.win, flows);
  await makeAndConfirm(later);
  await until(() => onN3(later), "N3 at a later enrollment");
  assert.deepEqual(codes, ["ABCD2345", ""]);
});

// ---- N3: the wait ----

test("N3 asks the new device's question, names the approving device and offers Cancel", async () => {
  const { page } = await onWait();
  assert.equal(ids(page, "fingerprint")[0].textContent, `Check that the approving device shows these 16 characters: ${CHARACTERS}.`);
  assert.ok(screenText(page).includes("Approve on the other device. A session lasts 10 minutes."));
  assert.equal(TEXT.waiting, "Approve on the other device. A session lasts 10 minutes.");
  assert.deepEqual(texts(page), ["Cancel"]);
  assert.ok(!screenText(page).includes("Step"));
});

test("at a first enrollment N3 names the installer", async () => {
  const run = serve(`#${FIRST}.first`);
  fields(run.page)[0].value = "abcd2345";
  run.page.press("Continue");
  await makeAndConfirm(run.page);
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
  const before = screenText(page);
  await page.clock.advance(RESULT_ASK.everyMs * 3);
  assert.equal(screenText(page), before);
  assert.deepEqual(texts(page), ["Cancel"]);
});

test("the answer done shows N4's message alone: no button, no characters, no field, no warning", async () => {
  const { page, asked } = await onWait({ result: (n) => (n === 2 ? "done" : "not-yet") });
  await page.clock.advance(RESULT_ASK.everyMs);
  assert.equal(screenText(page), "This passkey is enrolled. It can approve from now on.");
  assert.equal(page.buttons().length, 0);
  assert.equal(fields(page).length, 0);
  assert.equal(ids(page, "fingerprint").length, 0);
  assert.equal(page.app.find((n) => n.attributes.class === "warning").length, 0);
  await page.clock.advance(SESSION_MS);
  assert.equal(asked().length, 2);
});

test("a refused result call leaves N3 unchanged, shows no cause and the page asks again", async () => {
  const { page, asked } = await onWait({ result: (n) => (n < 3 ? "refuse" : "not-yet") });
  const before = screenText(page);
  await page.clock.advance(RESULT_ASK.everyMs * 3);
  assert.equal(screenText(page), before);
  assert.ok(asked().length >= 4);
  for (const text of [TEXT.noAnswer, TEXT.refusedConfirm, TEXT.mismatch, "Nothing was", "start again", "Start again"]) {
    assert.ok(!screenText(page).includes(text), text);
  }
  assert.deepEqual(texts(page), ["Cancel"]);
});

test("an answer that is neither done nor not-yet is handled like a refusal: N3 unchanged, no text, asks again", async () => {
  const raw = { raw: { result: "maybe" } };
  const { page, asked } = await onWait({ result: (n) => (n < 4 ? raw : "not-yet") });
  const before = screenText(page);
  await page.clock.advance(RESULT_ASK.everyMs * 3);
  await until(() => asked().length >= 4, "the fourth result call");
  assert.equal(screenText(page), before);
  for (const text of [TEXT.noAnswer, TEXT.refusedConfirm, TEXT.mismatch, "Nothing was", "start again", "Start again"]) {
    assert.ok(!screenText(page).includes(text), text);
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
  assert.ok(screenText(page).endsWith(DIFFER));
  assert.equal(page.buttons().length, 0);
  assert.ok(screenText(page).includes(CHARACTERS));
  assert.ok(!screenText(page).includes("Nothing was changed"));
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
  const after = screenText(page);
  wait.resolve("done");
  await page.clock.advance(RESULT_ASK.everyMs * 2);
  await until(() => screenText(page).endsWith(DIFFER), "W9's text still shown");
  assert.equal(screenText(page), after);
  assert.equal(asked().length, 1);
});

// ---- the 10 minutes ----

test("when the 10 minutes pass on N3 the page shows W2's text and no button, and stops asking", async () => {
  const { page, asked } = await onWait();
  await page.clock.advance(SESSION_MS - 1);
  assert.deepEqual(texts(page), ["Cancel"]);
  await page.clock.advance(1);
  assert.ok(screenText(page).endsWith(ENDED_LATER));
  assert.equal(page.buttons().length, 0);
  await page.clock.advance(SESSION_MS);
  assert.equal(asked().length, RESULT_ASK.maxCalls);
});

test("Ended screen text, first enrollment: the short line and the detail", async () => {
  const run = serve(`#${FIRST}.first`);
  fields(run.page)[0].value = "abcd2345";
  run.page.press("Continue");
  await makeAndConfirm(run.page);
  await until(() => onN3(run.page), "N3 at a first enrollment");
  await run.page.clock.advance(SESSION_MS);
  assert.equal(statusLine(run.page), ENDED_FIRST);
  assert.deepEqual(detailsOf(run.page), [TEXT.endedFirstDetail]);
  assert.equal(run.page.buttons().length, 0);
});

test("Ended screen text, later enrollment: the short line and the detail", async () => {
  const { page } = await onWait();
  await page.clock.advance(SESSION_MS);
  assert.equal(statusLine(page), ENDED_LATER);
  assert.deepEqual(detailsOf(page), [TEXT.endedLaterDetail]);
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
    assert.ok(screenText(page).endsWith(ENDED_LATER));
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
    assert.ok(screenText(page).endsWith(DIFFER));
  } finally {
    RESULT_ASK.maxCalls = kept;
  }
});

test("the page's clock starts when it reads the link, not when N3 shows", async () => {
  const run = serve(`#${FIRST}.new`);
  await run.page.clock.advance(SESSION_MS - 1000);
  await makeAndConfirm(run.page);
  await until(() => onN3(run.page), "N3");
  assert.deepEqual(texts(run.page), ["Cancel"]);
  await run.page.clock.advance(1000);
  assert.ok(screenText(run.page).endsWith(ENDED_LATER));
});

// ---- no call carries a name (case 66) ----

test("no request carries a screen name, and the fragment leaves the address bar", async () => {
  for (const name of ["first", "new", "approve", "remove"]) {
    const run = serve(`#${FIRST}.${name}`, { result: (n) => (n < 2 ? "not-yet" : "done") });
    if (name === "first") { fields(run.page)[0].value = "abcd2345"; run.page.press("Continue"); }
    if (name === "first" || name === "new") { await makeAndConfirm(run.page); await run.page.clock.advance(RESULT_ASK.everyMs); }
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
  const line = textWithoutInfo(warning);
  assert.equal(line.match(/Recommended/g).length, 1);
  assert.equal(line, "⚠ Recommended: Add a passkey that lives in another account. Keep at least two "
    + "passkeys, so a lost device or account doesn't lock you out.");
  assert.deepEqual(detailsOf({ app: warning }), ["The number of passkeys per account is what you reported. This page doesn't verify it."]);
});

test("after the new passkey was added the approver's page has no buttons and no fingerprint", async () => {
  const page = fakePage(`#${FIRST}.approve`);
  mount(page.doc, page.win, approver([]));
  await until(() => confirming(page), "A1's confirmation buttons");
  assert.ok(ids(page, "fingerprint").length === 1);
  page.press("They match");
  await until(() => screenText(page).includes(TEXT.enrolled), "A3's message");
  assert.match(screenText(page), new RegExp(TEXT.enrolled));
  assert.equal(page.buttons().length, 0);
  assert.equal(ids(page, "fingerprint").length, 0);
  assert.equal(fields(page).length, 0);
});

// ---- a flow that a newer link replaced sends nothing more ----

const withNetwork = (page) => {
  const sent = [];
  page.win.fetch = async (path) => { sent.push(path); return { status: 200, text: async () => "{}", json: async () => ({}) }; };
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
      return stages(made);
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
  await until(() => screenText(page).includes(TEXT.enrolled), "A3's message");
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
  const screen = screenText(page);
  wait.resolve("done");
  await page.clock.advance(RESULT_ASK.everyMs * 2);
  await until(() => startScreen(page), "the replacing session's screen");
  assert.equal(screenText(page), screen);
  assert.ok(!screenText(page).includes(TEXT.enrolledHere));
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
  const screen = screenText(page);
  cancel.click();
  assert.equal(screenText(page), screen);
  assert.ok(!screenText(page).includes(DIFFER));
  await page.clock.advance(SESSION_MS);
  assert.equal(asked().length, 1);
});

test("W2 never shows for a replaced session", async () => {
  const { page } = await onWait();
  page.follow(`#${SECOND}`);
  await page.clock.advance(SESSION_MS * 2);
  assert.ok(!screenText(page).includes(ENDED_LATER));
  assert.match(screenText(page), /^What do you want to do\?/);
});

test("a click on S's choices after a newer link has no effect", () => {
  const page = fakePage(`#${FIRST}`);
  mount(page.doc, page.win, {});
  const old = page.buttons();
  page.follow(`#${SECOND}.new`);
  const screen = screenText(page);
  for (const button of old) button.click();
  assert.equal(screenText(page), screen);
  assert.deepEqual(texts(page), [MAKE]);
});

test("a click on P1's Continue after a newer link has no effect", () => {
  const page = fakePage(`#${FIRST}.first`);
  mount(page.doc, page.win, {});
  fields(page)[0].value = "abcd2345";
  const next = page.buttons()[0];
  page.follow(`#${SECOND}`);
  const screen = screenText(page);
  next.click();
  assert.equal(screenText(page), screen);
  assert.match(screenText(page), /^What do you want to do\?/);
});

test("a click on N1's Make passkey after a newer link starts no flow", async () => {
  const page = fakePage(`#${FIRST}.new`);
  let started = 0;
  mount(page.doc, page.win, { runNewDevice: async () => { started += 1; return stages(made); } });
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
  const flows = { runNewDevice: async () => { count.started += 1; await gate.promise; return stages(made); } };
  const run = serve(`#${FIRST}.new`, service, flows);
  return { ...run, gate, count, make: run.page.buttons()[0] };
}

test("when the clock is past the 10 minutes before Make passkey resolves, W2 is the last screen: no Cancel, no result call", async () => {
  const { page, asked, gate, make } = gated();
  make.click();
  await page.clock.advance(SESSION_MS + 1000);
  gate.resolve();
  await confirmN2(page);
  await until(() => screenText(page).endsWith(ENDED_LATER), "W2's text shown");
  assert.equal(page.buttons().length, 0);
  assert.ok(!texts(page).includes("Cancel"));
  await page.clock.advance(SESSION_MS);
  assert.equal(asked().length, 0);
  assert.ok(screenText(page).endsWith(ENDED_LATER));
});

test("when the clock is exactly at the 10 minutes before Make passkey resolves, W2 is the last screen", async () => {
  const { page, asked, gate, make } = gated();
  make.click();
  await page.clock.advance(SESSION_MS);
  gate.resolve();
  await confirmN2(page);
  await until(() => screenText(page).endsWith(ENDED_LATER), "W2's text shown");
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
  await confirmN2(page);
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
  await confirmN2(page);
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
    await confirmN2(page);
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
    return stages(made);
  } });
  const make = page.buttons()[0];
  make.click();
  await until(() => started === 1 && !/Making the passkey. Confirm with your fingerprint, face, or PIN when asked/.test(screenText(page)), "the failure shown");
  assert.ok(!onN3(page));
  make.click();
  make.click();
  await page.clock.advance(1);
  assert.equal(started, 2);
  retry.resolve();
  await confirmN2(page);
  await until(() => onN3(page), "N3 after the retry");
});

// ---- the first enrollment's code survives a wrong name ----

test("a first enrollment with a wrong name keeps the code, and the right name sends it once in register begin", async () => {
  const page = fakePage(`#${FIRST}.first`);
  const stand = newDeviceService();
  page.win.fetch = serveFetch(stand);
  const codes = [];
  mount(page.doc, page.win, { runNewDevice: async (env, session, code, label) => {
    codes.push(code);
    return realNewDevice(env, session, code, label);
  } });
  fields(page)[0].value = "abcd2345";
  page.press("Continue");
  const [name] = fields(page);
  name.value = "-bad";
  page.press(MAKE);
  assert.equal(screenText(page).includes(TEXT.label), true);
  assert.deepEqual(codes, []); // the flow did not start
  assert.deepEqual(stand.posts, []);
  name.value = "iPad, Chrome";
  page.press(MAKE);
  await until(() => stand.posts.length >= 1, "register begin");
  assert.deepEqual(codes, ["ABCD2345"]);
  assert.deepEqual(stand.posts[0].body, { session: FIRST, step: "register", label: "iPad, Chrome", code: "ABCD2345" });
});

test("a first enrollment whose create call fails once sends the code in both register begin requests, and N3 clears it", async () => {
  const page = fakePage(`#${FIRST}.first`);
  const stand = newDeviceService();
  page.win.fetch = serveFetch(stand);
  const key = await makeKey({
    kty: "EC", crv: "P-256", d: "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAE",
    x: "axfR8uEsQkf4vOblY6RA8ncDfYEt6zOg9KE5RdiYwpY", y: "T-NC4v4af5uO5-tKfA-eFivOM1drMV7Oy7ZAaDe_UfU" });
  page.win.navigator.credentials = fakeCredentials({
    origin: page.win.location.origin, rpId: page.win.location.hostname, credentialId: CREDENTIAL_ID_BYTES, key,
    registrationPrf: "output",
    failWith: (kind, n) => (kind === "create" && n === 1 ? new Error("the prompt was cancelled") : null),
  });
  const screens = new Screens(page.doc, page.win, { session: FIRST, name: "first" },
    { runNewDevice: realNewDevice, runEnrolled: realRunEnrolled }, () => true);
  screens.open();
  fields(page)[0].value = "abcd2345";
  page.press("Continue");
  page.press(MAKE);
  await until(() => stand.posts.length >= 1 && !screens.making, "the first attempt to fail");
  assert.equal(screens.code, "ABCD2345"); // a failed flow keeps the code for the retry
  await makeAndConfirm(page);
  await until(() => onN3(page), "N3 after the retry");
  const begins = stand.posts.filter((p) => p.body.step === "register" && "code" in p.body && p.path.endsWith("/begin"));
  assert.equal(begins.length, 2);
  for (const begin of begins) assert.equal(begin.body.code, "ABCD2345");
  assert.equal(screens.code, ""); // N3 reached: no later path can send it
});

// ---- a name in use shows W19 and leaves the page working ----

test("an in-use answer shows W19 with no passkey made, keeps the name, and a changed name goes on (case 83)", async () => {
  const page = fakePage(`#${FIRST}.new`);
  const stand = newDeviceService({ register: (body, offered) => (body.label === "iPad, Chrome" ? { label: "in-use" } : offered) });
  page.win.fetch = serveFetch(stand);
  const key = await makeKey({
    kty: "EC", crv: "P-256", d: "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAE",
    x: "axfR8uEsQkf4vOblY6RA8ncDfYEt6zOg9KE5RdiYwpY", y: "T-NC4v4af5uO5-tKfA-eFivOM1drMV7Oy7ZAaDe_UfU" });
  const credentials = fakeCredentials({
    origin: page.win.location.origin, rpId: page.win.location.hostname, credentialId: CREDENTIAL_ID_BYTES, key,
    registrationPrf: "output" });
  page.win.navigator.credentials = credentials;
  mount(page.doc, page.win, { runNewDevice: realNewDevice });
  const [name] = fields(page);
  name.value = "iPad, Chrome";
  page.press(MAKE);
  await until(() => screenText(page).includes(TEXT.labelInUse), "W19");
  assert.deepEqual(stand.posts.map((p) => `${p.path.split("/").pop()}:${p.body.step}`), ["begin:register"]);
  assert.equal(credentials.calls.create.length, 0);
  assert.equal(name.value, "iPad, Chrome"); // the name stays as it was typed
  name.value = "iPad, Chrome 2";
  await makeAndConfirm(page);
  await until(() => onN3(page), "N3 after the name was changed");
  assert.equal(credentials.calls.create.length, 1);
});

// ---- A1: the first credential call repeats until the details arrive ----

const fixture = JSON.parse(readFileSync(process.env.DMF_SERVICE_FIXTURE));
const evidence = fixture.evidence.ok;
const WAIT_DETAILS = "Waiting for the new passkey's details. Keep this page open.";
const STILL_WAITING = "Still waiting. Keep this page open, or open the link again from the console.";
const OTHER_ENDED = "The 10 minutes for this session have passed. Don't start a new session until you know the result.";

/** The approving page at `fragment`, with the real approving flow and a scripted service. */
function approving(credential, fragment = `#${FIRST}.approve`, { approve, refuse, credentials, wrap } = {}) {
  const page = fakePage(fragment);
  const stand = newDeviceService({ credential, approve, refuse });
  page.win.fetch = wrap ? wrap(serveFetch(stand)) : serveFetch(stand);
  // The fake credentials count every call, so a test can show that a replaced session makes none.
  const used = credentials ?? fakeCredentials({ origin: fixture.origin, rpId: fixture.rp_id,
    credentialId: CREDENTIAL_ID_BYTES, key: { privateKey: null }, assertionPrf: true });
  page.win.navigator.credentials = used;
  mount(page.doc, page.win, { runEnrolled: realRunEnrolled });
  const asked = () => stand.posts.filter((p) => p.path === "/v1/enroll/credential");
  return { page, stand, asked, credentials: used };
}
const shown = (page) => screenText(page);

test("A1 asks again after each refusal, 5 seconds apart, and reaches the comparison when the details arrive", async () => {
  const { page, asked } = approving((n) => (n < 3 ? "refuse" : evidence));
  await until(() => asked().length === 1, "the first credential call");
  assert.equal(shown(page), WAIT_DETAILS);
  assert.ok(!shown(page).includes(TEXT.noAnswer));
  assert.ok(!shown(page).includes(TEXT.refusedConfirm));
  await page.clock.advance(RESULT_ASK.everyMs - 1);
  assert.equal(asked().length, 1);
  await page.clock.advance(1);
  assert.equal(asked().length, 2);
  assert.equal(shown(page), WAIT_DETAILS);
  await page.clock.advance(RESULT_ASK.everyMs);
  await until(() => confirming(page), "the comparison");
  assert.equal(asked().length, 3);
  assert.equal(screenText(page).includes("Waiting for"), false);
  await page.clock.advance(RESULT_ASK.everyMs * 5);
  assert.equal(asked().length, 3); // no call after the answer
});

test("A1 shows the Still waiting text after 60 seconds without the details, and no sooner", async () => {
  const { page } = approving(() => "refuse");
  await page.clock.advance(WAIT_HINT_MS - 1);
  assert.equal(shown(page), WAIT_DETAILS);
  await page.clock.advance(1);
  assert.equal(shown(page), STILL_WAITING);
  assert.equal(page.buttons().length, 0);
});

test("A1 shows W2's text for other screens at the 10 minutes and makes no call after it", async () => {
  const { page, asked } = approving(() => "refuse");
  await page.clock.advance(SESSION_MS);
  assert.equal(shown(page), OTHER_ENDED);
  assert.equal(page.buttons().length, 0);
  const calls = asked().length;
  await page.clock.advance(SESSION_MS * 2);
  assert.equal(asked().length, calls);
  assert.equal(shown(page), OTHER_ENDED);
});

test("A1 makes RESULT_ASK.maxCalls calls over the session and no more", async () => {
  const { page, asked } = approving(() => "refuse");
  await page.clock.advance(SESSION_MS - 1);
  assert.equal(asked().length, RESULT_ASK.maxCalls);
  await page.clock.advance(1);
  assert.equal(shown(page), OTHER_ENDED);
  assert.equal(asked().length, RESULT_ASK.maxCalls);
});

test("A1 has one credential call in flight at a time", async () => {
  const wait = held();
  const { page, asked } = approving((n) => (n === 1 ? () => wait.promise : "refuse"));
  await until(() => asked().length === 1, "the first call");
  await page.clock.advance(RESULT_ASK.everyMs * 10);
  assert.equal(asked().length, 1);
  wait.resolve("refuse");
  await page.clock.advance(RESULT_ASK.everyMs);
  assert.equal(asked().length, 2);
});


/** Wait until `condition()` holds, with a short limit: A1's states settle at once or not at all. */
const soon = (condition, what) => until(condition, what, 2000);
const APPROVER_ID = Uint8Array.from({ length: 16 }, (_, i) => 0x80 + i);

test("a newer link during a held first call that then succeeds sends nothing more, makes no credential call and draws nothing", async () => {
  const wait = held();
  const { page, stand, asked, credentials } = approving((n) => (n === 1 ? () => wait.promise : evidence));
  await soon(() => asked().length === 1 && shown(page) === WAIT_DETAILS, "A1 waiting on its held first call");
  page.follow(`#${SECOND}`);
  const screen = shown(page);
  assert.ok(startScreen(page));
  wait.resolve(evidence);
  await page.clock.advance(SESSION_MS * 2);
  assert.equal(stand.posts.length, 1);
  assert.equal(asked().length, 1);
  assert.equal(credentials.calls.get.length + credentials.calls.create.length, 0);
  assert.equal(shown(page), screen);
  assert.ok(startScreen(page));
  assert.equal(confirming(page), false);
});

test("a newer link between two calls of A1 makes no further credential call, no credential API call and no screen", async () => {
  const { page, stand, asked, credentials } = approving(() => "refuse");
  await soon(() => asked().length === 1 && page.clock.delays.includes(RESULT_ASK.everyMs),
    "the first refusal settled and the retry scheduled");
  assert.equal(shown(page), WAIT_DETAILS);
  page.follow(`#${SECOND}`);
  const screen = shown(page);
  assert.ok(startScreen(page));
  await page.clock.advance(RESULT_ASK.everyMs * 5);
  await page.clock.advance(SESSION_MS * 2);
  assert.equal(asked().length, 1);
  assert.equal(stand.posts.length, 1);
  assert.equal(credentials.calls.get.length + credentials.calls.create.length, 0);
  assert.equal(shown(page), screen);
  assert.ok(startScreen(page));
});

for (const refusedKey of ["/v1/enroll/begin:enroll-approve", "/v1/enroll/finish:enroll-approve"]) {
  test(`a later call of the real approving flow keeps its refusal: ${refusedKey} shows W12 and is not repeated`, async () => {
    const begun = {
      message: fixture.messages["enroll-approve"].fields,
      challenge: toB64url(fromHex(fixture.messages["enroll-approve"].challenge)),
      options: [toB64url(APPROVER_ID)], groups: [],
    };
    const credentials = fakeCredentials({ origin: fixture.origin, rpId: fixture.rp_id, credentialId: APPROVER_ID,
      key: await makeKey(), assertionPrf: true });
    const { page, stand, asked } = approving((n) => (n < 2 ? "refuse" : evidence), `#${FIRST}.approve`, {
      approve: begun, refuse: (key) => key === refusedKey, credentials,
    });
    await soon(() => asked().length === 1 && shown(page) === WAIT_DETAILS, "A1 waiting after one refusal");
    await page.clock.advance(RESULT_ASK.everyMs);
    await soon(() => confirming(page), "the comparison");
    page.press("They match");
    await approveA2(page);
    await soon(() => statusOf(page) === W12, "W12 after the refused later call");
    const calls = stand.posts.length;
    await page.clock.advance(SESSION_MS * 2);
    assert.equal(stand.posts.length, calls);
    assert.equal(stand.posts.filter((p) => `${p.path}:${p.body.step ?? ""}` === refusedKey).length, 1);
    assert.equal(statusOf(page), W12);
    assert.equal(shown(page).includes("Waiting for"), false);
  });
}

test("A lost answer at A2 shows the lost-answer text and its detail, with no button", async () => {
  const begun = {
    message: fixture.messages["enroll-approve"].fields,
    challenge: toB64url(fromHex(fixture.messages["enroll-approve"].challenge)),
    options: [toB64url(APPROVER_ID)], groups: [],
  };
  const offline = (inner) => async (url, init) => {
    if (url.endsWith("/begin")) throw new TypeError("offline");
    return inner(url, init);
  };
  const { page } = approving(() => evidence, `#${FIRST}.approve`, { approve: begun, wrap: offline });
  await until(() => confirming(page), "the comparison");
  page.press("They match");
  await approveA2(page);
  await until(() => statusOf(page) === TEXT.noAnswer, "the lost-answer text after a network failure");
  assert.deepEqual(detailsOf(page), [TEXT.noAnswerDetail]);
  assert.equal(page.buttons().length, 0);
});

test("A1 asks the new device's question with the 16 characters, and \"They differ, cancel\" shows W9", async () => {
  const { page } = approving(() => evidence);
  await until(() => confirming(page), "the comparison");
  assert.equal(ids(page, "fingerprint")[0].textContent,
    `Check that the new device shows these 16 characters: ${fixture.fingerprint}.`);
  page.press("They differ, cancel");
  await until(() => statusOf(page) === DIFFER, "W9");
});

test("N1 shows the plan's wait text while the passkey is made", async () => {
  const { page } = serve(`#${FIRST}.new`, {}, { runNewDevice: () => new Promise(() => {}) });
  page.press(MAKE);
  await until(() => statusOf(page) === MAKING, "N1's wait text");
});

/** A new device on the real flow, with a service that refuses `key`. Returns the page after Make passkey. */
async function refusedAt(fragment, key, code) {
  const page = fakePage(fragment);
  page.win.fetch = serveFetch(newDeviceService({ refuse: (called) => called === key }));
  page.win.navigator.credentials = fakeCredentials({
    origin: page.win.location.origin, rpId: page.win.location.hostname, credentialId: CREDENTIAL_ID_BYTES,
    key: await makeKey(), registrationPrf: "output" });
  mount(page.doc, page.win, { runNewDevice: realNewDevice });
  if (code) {
    fields(page)[0].value = code;
    page.press("Continue");
  }
  page.press(MAKE);
  return page;
}

for (const key of ["/v1/enroll/begin:register", "/v1/enroll/finish:register"]) {
  test(`a refusal at ${key} shows W3 for a first enrollment and W3 for a later one`, async () => {
    const first = await refusedAt(`#${FIRST}.first`, key, "abcd2345");
    await until(() => statusOf(first) === W3_FIRST, "W3 at a first enrollment");
    const later = await refusedAt(`#${FIRST}.new`, key);
    await until(() => statusOf(later) === W3_LATER, "W3 at a later enrollment");
  });
}

test("A refusal at N2's bind step shows the refused-confirm text and its detail", async () => {
  const page = await refusedAt(`#${FIRST}.new`, "/v1/enroll/begin:bind");
  await confirmN2(page);
  await until(() => statusOf(page) === TEXT.refusedConfirm, "the refused-confirm text");
  assert.deepEqual(detailsOf(page), [TEXT.refusedConfirmDetail]);
});

// ---- N1b, N2 and A2: a tap comes before each screen-lock prompt (decision 126, case 69) ----

const KEY_JWK = { kty: "EC", crv: "P-256", d: "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAE",
  x: "axfR8uEsQkf4vOblY6RA8ncDfYEt6zOg9KE5RdiYwpY", y: "T-NC4v4af5uO5-tKfA-eFivOM1drMV7Oy7ZAaDe_UfU" };
const NO_PROMPT = "If nothing happened, close the browser completely, open the link again, and tap 'Make passkey'.";
const NO_PROMPT_CONFIRM = "The prompt didn't finish. Tap 'Confirm' to try again.";
const FAILED = "The passkey step failed. Try again, or use another device.";
const MISSING_OUTPUT = "This passkey can't protect the recovery keys. Try another device or browser.";
const W11_LATER = `The prompt returned no passkey. Try again, or use a device that has a passkey for approve.dmf.example.com.`;
const notAllowed = () => Object.assign(new Error("x"), { name: "NotAllowedError" });
/** A prompt that fails the first time it is asked, and works after. */
const failsOnce = (error) => (kind, call) => (kind === "get" && call === 1 ? error : null);
/** A screen as the person reads it: the sentence, the button when there is one, and the status text. */
const screenOf = ({ sentence, button }, status = "", withButton = true) => sentence + (withButton ? button : "") + status;
const requests = (stand) => stand.posts.map((p) => `${p.path.split("/").pop()}:${p.body.step ?? ""}`);

/** Count each assertion call the page asks for, and hold each until `gate` is released when there is one. */
function watchGets(credentials, gate = null) {
  const seen = { n: 0, gate };
  const real = credentials.get.bind(credentials);
  credentials.get = async (options) => { seen.n += 1; if (seen.gate) await seen.gate.promise; return real(options); };
  return seen;
}

/** A later enrollment's new device on the real flow and the fixture's authenticator, at N1. */
async function realNewPage({ registrationPrf = "output", failWith, assertionPrf, service, gate, wrap } = {}) {
  const page = fakePage(`#${FIRST}.new`);
  const stand = newDeviceService(service);
  page.win.fetch = wrap ? wrap(serveFetch(stand)) : serveFetch(stand);
  const credentials = fakeCredentials({ origin: page.win.location.origin, rpId: page.win.location.hostname,
    credentialId: CREDENTIAL_ID_BYTES, key: await makeKey(KEY_JWK), registrationPrf, failWith, assertionPrf });
  const gets = watchGets(credentials, gate);
  page.win.navigator.credentials = credentials;
  mount(page.doc, page.win, { runNewDevice: realNewDevice });
  return { page, stand, credentials, gets };
}
const onN1b = async (options) => {
  const run = await realNewPage({ registrationPrf: "enabled", ...options });
  run.page.press(MAKE);
  await onScreen(run.page, N1B.sentence);
  return run;
};
const onN2 = async (options) => {
  const run = await realNewPage(options);
  run.page.press(MAKE);
  await onScreen(run.page, N2.sentence);
  return run;
};

test("N1b shows its sentence and button when the registration gave no output, and no assertion is asked before the tap", async () => {
  const { page, stand, gets, credentials } = await onN1b();
  assert.equal(screenText(page), screenOf(N1B));
  assert.deepEqual(texts(page), ["Confirm"]);
  assert.equal(gets.n, 0);
  assert.equal(credentials.calls.create.length, 1);
  assert.deepEqual(requests(stand), ["begin:register", "finish:register"]);
});

test("N1b's tap shows its wait text, asks for one assertion, sends nothing, and then N2 shows", async () => {
  const gate = held();
  const { page, stand, gets } = await onN1b({ gate });
  page.press("Confirm");
  await until(() => gets.n === 1, "the assertion call");
  assert.equal(statusOf(page), N1B.wait);
  page.press("Confirm"); // a tap while the stage runs starts nothing
  gate.resolve();
  await onScreen(page, N2.sentence);
  assert.equal(screenText(page), screenOf(N2));
  assert.equal(gets.n, 1);
  assert.deepEqual(requests(stand), ["begin:register", "finish:register"]);
});

test("with an output from the registration N2 follows Make passkey, with no N1b and no assertion", async () => {
  const { page, stand, gets } = await onN2();
  assert.equal(screenText(page), screenOf(N2));
  assert.equal(gets.n, 0);
  assert.deepEqual(requests(stand), ["begin:register", "finish:register"]);
});

test("N2's tap shows its wait text, then sends bind begin, asks for the assertion and sends bind finish before N3", async () => {
  const gate = held();
  const { page, stand, gets } = await onN2({ gate });
  page.press("Confirm");
  await until(() => gets.n === 1, "the bind assertion call");
  assert.equal(statusOf(page), N2.wait);
  assert.deepEqual(requests(stand), ["begin:register", "finish:register", "begin:bind"]);
  gate.resolve();
  await until(() => onN3(page), "N3");
  assert.equal(requests(stand)[3], "finish:bind");
});

test("each screen-lock prompt of the new device comes after a tap on its own screen (case 69)", async () => {
  const { page, credentials } = await realNewPage({ registrationPrf: "enabled" });
  const calls = () => [credentials.calls.create.length, credentials.calls.get.length];
  assert.deepEqual(calls(), [0, 0]);
  page.press(MAKE);
  await onScreen(page, N1B.sentence);
  assert.deepEqual(calls(), [1, 0]); // the create call came with Make passkey, and nothing else
  page.press("Confirm");
  await onScreen(page, N2.sentence);
  assert.deepEqual(calls(), [1, 1]); // N1b's assertion came with its own tap
  page.press("Confirm");
  await until(() => onN3(page), "N3");
  assert.deepEqual(calls(), [1, 2]); // the bind assertion came with N2's tap
});

test("a failed prompt at N1b shows its text, keeps the button, and the next tap asks once more and sends nothing", async () => {
  const { page, stand, gets } = await onN1b({ failWith: failsOnce(notAllowed()) });
  page.press("Confirm");
  await until(() => statusOf(page) === NO_PROMPT_CONFIRM, "the failed prompt's text");
  assert.equal(screenText(page), screenOf(N1B, NO_PROMPT_CONFIRM));
  page.press("Confirm");
  await onScreen(page, N2.sentence);
  assert.equal(gets.n, 2);
  assert.deepEqual(requests(stand), ["begin:register", "finish:register"]);
});

test("a failed prompt at N2 shows its text, keeps the button, and the next tap sends no second bind begin and asks with the same challenge", async () => {
  const { page, stand, credentials } = await onN2({ failWith: failsOnce(new Error("boom")) });
  page.press("Confirm");
  await until(() => statusOf(page) === FAILED, "the failed prompt's text");
  assert.equal(screenText(page), screenOf(N2, FAILED));
  page.press("Confirm");
  await until(() => onN3(page), "N3");
  assert.equal(requests(stand).filter((kind) => kind === "begin:bind").length, 1);
  const [first, again] = credentials.calls.get;
  assert.deepEqual(new Uint8Array(again.challenge), new Uint8Array(first.challenge));
  assert.ok(requests(stand).includes("finish:bind"));
});

test("a failure at N2 that isn't a failed prompt keeps the sentence and the text and drops the button", async () => {
  const refusedBind = await onN2({ service: { refuse: (key) => key === "/v1/enroll/begin:bind" } });
  refusedBind.page.press("Confirm");
  await until(() => statusOf(refusedBind.page) === TEXT.refusedConfirm, "the refused-confirm text");
  assert.equal(screenText(refusedBind.page), screenOf(N2, TEXT.refusedConfirm, false));
  assert.equal(refusedBind.page.buttons().length, 0);
  const checked = await onN2({ service: { tamper: (answer) => ({ ...answer, challenge: toB64url(new Uint8Array(32)) }) } });
  checked.page.press("Confirm");
  await until(() => statusOf(checked.page) !== N2.wait, "W10");
  assert.equal(screenText(checked.page), screenOf(N2, TEXT.binding, false));
  assert.equal(checked.gets.n, 0);
});

test("no output at N1b's assertion shows the missing-output text and drops the button", async () => {
  const { page, stand } = await onN1b({ assertionPrf: false });
  page.press("Confirm");
  await until(() => statusOf(page) === MISSING_OUTPUT, "W4");
  assert.equal(screenText(page), screenOf(N1B, MISSING_OUTPUT, false));
  assert.deepEqual(requests(stand), ["begin:register", "finish:register"]);
});

test("A fast failed prompt at N1 shows the Make passkey text and keeps the button", async () => {
  const run = await realNewPage({ failWith: (kind) => (kind === "create" ? notAllowed() : null) });
  run.page.press(MAKE);
  await until(() => statusOf(run.page) === NO_PROMPT, "the failed prompt's text");
  assert.deepEqual(texts(run.page), [MAKE]);
});

test("A fast failed prompt at N2 shows the Confirm text and keeps the button", async () => {
  const { page } = await onN2({ failWith: failsOnce(notAllowed()) });
  page.press("Confirm");
  await until(() => statusOf(page) === NO_PROMPT_CONFIRM, "the failed prompt's text");
  assert.equal(detailsOf(page).length, 0);
  assert.deepEqual(texts(page), ["Confirm"]);
});

/** A fetch that fails like a lost connection for the request that `key` (`file:step`) names. */
const dropping = (inner, key) => async (url, init) => {
  if (`${url.split("/").pop()}:${JSON.parse(init.body).step ?? ""}` === key) throw new TypeError("offline");
  return inner(url, init);
};

test("A lost answer at N1 shows the lost-answer text and its detail", async () => {
  const { page } = await realNewPage({ wrap: (inner) => dropping(inner, "begin:register") });
  page.press(MAKE);
  await until(() => statusOf(page) === TEXT.noAnswer, "the lost-answer text");
  assert.deepEqual(detailsOf(page), [TEXT.noAnswerDetail]);
  assert.deepEqual(texts(page), [MAKE]);
});

test("A lost answer at N2 shows the lost-answer text and its detail, with no button", async () => {
  const { page } = await onN2({ wrap: (inner) => dropping(inner, "begin:bind") });
  page.press("Confirm");
  await until(() => statusOf(page) === TEXT.noAnswer, "the lost-answer text");
  assert.deepEqual(detailsOf(page), [TEXT.noAnswerDetail]);
  assert.equal(page.buttons().length, 0);
});

// A screen's button for the replaced-session rule: each opens its screen and gives the label to press.
const BUTTONS = {
  "N1b's Confirm": async (options) => ({ ...(await onN1b(options)), label: "Confirm" }),
  "N2's Confirm": async (options) => ({ ...(await onN2(options)), label: "Confirm" }),
  "N1b's Confirm after a failed prompt": async (options) => {
    const run = await onN1b({ failWith: failsOnce(notAllowed()), ...options });
    run.page.press("Confirm");
    await until(() => statusOf(run.page) === NO_PROMPT_CONFIRM, "the failed prompt's text");
    return { ...run, label: "Confirm" };
  },
  "N2's Confirm after a failed prompt": async (options) => {
    const run = await onN2({ failWith: failsOnce(notAllowed()), ...options });
    run.page.press("Confirm");
    await until(() => statusOf(run.page) === NO_PROMPT_CONFIRM, "the failed prompt's text");
    return { ...run, label: "Confirm" };
  },
};

for (const [name, open] of Object.entries(BUTTONS)) {
  test(`${name}: a tap after a newer link replaced the session sends no request, asks for no assertion and draws nothing`, async () => {
    const { page, stand, gets, label } = await open();
    const button = page.buttons().find((b) => b.textContent === label);
    const [sent, asked] = [stand.posts.length, gets.n];
    page.follow(`#${SECOND}`);
    const screen = screenText(page);
    button.click();
    await page.clock.advance(RESULT_ASK.everyMs);
    assert.equal(stand.posts.length, sent);
    assert.equal(gets.n, asked);
    assert.equal(screenText(page), screen);
  });

  test(`${name}: an answer in flight when a newer link arrives draws nothing and sends nothing`, async () => {
    const { page, stand, gets, label } = await open();
    const gate = held();
    gets.gate = gate; // the next assertion call waits
    const asked = gets.n;
    page.press(label);
    await until(() => gets.n === asked + 1, "the assertion call");
    const sent = stand.posts.length;
    page.follow(`#${SECOND}`);
    const screen = screenText(page);
    gate.resolve();
    await page.clock.advance(RESULT_ASK.everyMs * 2);
    assert.equal(stand.posts.length, sent);
    assert.equal(screenText(page), screen);
  });
}

/** The approving page at A1, ready to press "They match", on the real flow. */
async function onA1({ failWith, refuse, gate } = {}) {
  const begun = { message: fixture.messages["enroll-approve"].fields,
    challenge: toB64url(fromHex(fixture.messages["enroll-approve"].challenge)),
    options: [toB64url(APPROVER_ID)], groups: [] };
  const credentials = fakeCredentials({ origin: fixture.origin, rpId: fixture.rp_id, credentialId: APPROVER_ID,
    key: await makeKey(), assertionPrf: true, failWith });
  const gets = watchGets(credentials, gate);
  const run = approving(() => evidence, `#${FIRST}.approve`, { approve: begun, credentials, refuse });
  await soon(() => confirming(run.page), "the comparison");
  return { ...run, gets };
}
const onA2 = async (options) => {
  const run = await onA1(options);
  run.page.press("They match");
  await onScreen(run.page, A2.sentence);
  return run;
};

test("A2 replaces A1 after \"They match\": its sentence and button show, and nothing but the read was sent", async () => {
  const { page, stand, gets } = await onA2();
  assert.equal(screenText(page), screenOf(A2));
  assert.deepEqual(texts(page), ["Approve"]);
  assert.deepEqual(requests(stand), ["credential:"]);
  assert.equal(gets.n, 0);
});

test("A2's tap shows its wait text, sends begin, and asks for the assertion", async () => {
  const gate = held();
  const { page, stand, gets } = await onA2({ gate });
  page.press("Approve");
  await until(() => gets.n === 1, "the assertion call");
  assert.equal(statusOf(page), A2.wait);
  assert.deepEqual(requests(stand), ["credential:", "begin:enroll-approve"]);
});

test("\"They differ, cancel\" at A1 shows W9, sends nothing and draws no A2", async () => {
  const { page, stand, gets } = await onA1();
  page.press("They differ, cancel");
  await until(() => statusOf(page) === DIFFER, "W9");
  assert.ok(!screenText(page).includes(A2.sentence));
  assert.deepEqual(requests(stand), ["credential:"]);
  assert.equal(gets.n, 0);
});

test("a failed prompt at A2 shows its text, keeps the button, and the next tap sends no second begin and asks with the same challenge", async () => {
  for (const [error, text] of [[notAllowed(), W11_LATER], [new Error("boom"), FAILED]]) {
    const { page, stand, credentials } = await onA1({ failWith: failsOnce(error) });
    page.press("They match");
    await onScreen(page, A2.sentence);
    page.press("Approve");
    await until(() => statusOf(page) === text, "the failed prompt's text");
    assert.equal(screenText(page), screenOf(A2, text));
    page.press("Approve");
    await until(() => credentials.calls.get.length === 2, "the second assertion call");
    assert.equal(requests(stand).filter((kind) => kind === "begin:enroll-approve").length, 1);
    const [first, again] = credentials.calls.get;
    assert.deepEqual(new Uint8Array(again.challenge), new Uint8Array(first.challenge));
  }
});

test("a refused begin at A2 shows W12 with the sentence kept and no button", async () => {
  const { page } = await onA1({ refuse: (key) => key === "/v1/enroll/begin:enroll-approve" });
  page.press("They match");
  await onScreen(page, A2.sentence);
  page.press("Approve");
  await until(() => statusOf(page) === W12, "W12");
  assert.equal(screenText(page), screenOf(A2, W12, false));
  assert.equal(page.buttons().length, 0);
});

const A2_BUTTONS = {
  "A2's Approve": async (options) => onA2(options),
  "A2's Approve after a failed prompt": async (options) => {
    const run = await onA2({ failWith: failsOnce(notAllowed()), ...options });
    run.page.press("Approve");
    await until(() => statusOf(run.page) === W11_LATER, "the failed prompt's text");
    return run;
  },
};

for (const [name, open] of Object.entries(A2_BUTTONS)) {
  test(`${name}: a tap after a newer link replaced the session sends no request, asks for no assertion and draws nothing`, async () => {
    const { page, stand, gets } = await open();
    const button = page.buttons().find((b) => b.textContent === "Approve");
    const [sent, asked] = [stand.posts.length, gets.n];
    page.follow(`#${SECOND}`);
    const screen = screenText(page);
    button.click();
    await page.clock.advance(RESULT_ASK.everyMs);
    assert.equal(stand.posts.length, sent);
    assert.equal(gets.n, asked);
    assert.equal(screenText(page), screen);
  });

  test(`${name}: an answer in flight when a newer link arrives draws nothing and sends nothing`, async () => {
    const { page, stand, gets } = await open();
    const gate = held();
    gets.gate = gate; // the next assertion call waits
    const asked = gets.n;
    page.press("Approve");
    await until(() => gets.n === asked + 1, "the assertion call");
    const sent = stand.posts.length;
    page.follow(`#${SECOND}`);
    const screen = screenText(page);
    gate.resolve();
    await page.clock.advance(RESULT_ASK.everyMs * 2);
    assert.equal(stand.posts.length, sent);
    assert.equal(screenText(page), screen);
  });
}

// ---- "Type the code again" at a first enrollment ----

const TYPE_AGAIN = "Type the code again";
const REGISTER_KEYS = ["/v1/enroll/begin:register", "/v1/enroll/finish:register"];
const hasAgain = (page) => texts(page).includes(TYPE_AGAIN);
const begins = (stand) => stand.posts.filter((p) => p.path.endsWith("/begin") && p.body.step === "register");

for (const key of REGISTER_KEYS) {
  test(`Type the code again, case 1: the button shows after a refusal at ${key} at a first enrollment`, async () => {
    const page = await refusedAt(`#${FIRST}.first`, key, "abcd2345");
    await until(() => statusOf(page) === W3_FIRST, "W3");
    assert.equal(hasAgain(page), true);
  });

  test(`Type the code again, case 2: no button after a refusal at ${key} at a later enrollment`, async () => {
    const page = await refusedAt(`#${FIRST}.new`, key);
    await until(() => statusOf(page) === W3_LATER, "W3");
    assert.equal(hasAgain(page), false);
  });
}

/** A first enrollment at P1 whose register step is refused once, then served. Returns the page, its screens and the service. */
async function refusedOnce(name) {
  const page = fakePage(`#${FIRST}.first`);
  let refusals = 0;
  const stand = newDeviceService({ refuse: (called) => called === REGISTER_KEYS[0] && refusals++ === 0 });
  page.win.fetch = serveFetch(stand);
  page.win.navigator.credentials = fakeCredentials({
    origin: page.win.location.origin, rpId: page.win.location.hostname, credentialId: CREDENTIAL_ID_BYTES,
    key: await makeKey(), registrationPrf: "output" });
  const screens = new Screens(page.doc, page.win, { session: FIRST, name: "first" },
    { runNewDevice: realNewDevice, runEnrolled: realRunEnrolled }, () => true);
  screens.open();
  fields(page)[0].value = "wrong234";
  page.press("Continue");
  const proposed = fields(page)[0].value;
  if (name) fields(page)[0].value = name;
  page.press(MAKE);
  await until(() => hasAgain(page), "the button");
  return { page, screens, stand, proposed };
}

test("Type the code again, case 3: the tap opens P1 with an empty code field and no code in memory", async () => {
  const { page, screens } = await refusedOnce();
  page.press(TYPE_AGAIN);
  assert.deepEqual(texts(page), ["Continue"]);
  assert.equal(fields(page)[0].attributes.id, "code");
  assert.equal(fields(page)[0].value, "");
  assert.equal(screens.code, "");
});

for (const [label, edited] of [["the proposal", undefined], ["an edited name", "iPad, Chrome"]]) {
  test(`Type the code again, case 4: after the tap and Continue, N1 shows ${label}, and the second try sends it with the new code`, async () => {
    const { page, stand, proposed } = await refusedOnce(edited);
    page.press(TYPE_AGAIN);
    fields(page)[0].value = "good2345";
    page.press("Continue");
    assert.equal(fields(page)[0].value, edited ?? proposed);
    page.press(MAKE);
    await until(() => begins(stand).length === 2, "the second register begin");
    assert.equal(begins(stand)[1].body.code, "GOOD2345");
    assert.equal(begins(stand)[1].body.label, edited ?? proposed);
  });
}

test("Type the code again, case 5: a tap on Make passkey takes the button away", async () => {
  const page = fakePage(`#${FIRST}.first`);
  page.win.fetch = serveFetch(newDeviceService({ refuse: (called) => called === REGISTER_KEYS[0] }));
  mount(page.doc, page.win, { runNewDevice: realNewDevice });
  fields(page)[0].value = "wrong234";
  page.press("Continue");
  page.press(MAKE);
  await until(() => hasAgain(page), "the button");
  page.press(MAKE);
  assert.equal(hasAgain(page), false);
  await until(() => hasAgain(page), "the button after the second refusal");
});

test("Type the code again, case 6: a second wrong code shows W3 and the button again", async () => {
  const page = await refusedAt(`#${FIRST}.first`, REGISTER_KEYS[0], "wrong234");
  await until(() => hasAgain(page), "the button");
  page.press(TYPE_AGAIN);
  fields(page)[0].value = "wrong567";
  page.press("Continue");
  page.press(MAKE);
  await until(() => statusOf(page) === W3_FIRST && hasAgain(page), "W3 and the button");
});

test("Type the code again, case 7: a first enrollment refused after a newer link replaced the session draws no button", async () => {
  const page = fakePage(`#${FIRST}.first`);
  let current = true;
  const flows = { runNewDevice: async () => { current = false; throw new RegisterRefused("refused"); }, runEnrolled: realRunEnrolled };
  const screens = new Screens(page.doc, page.win, { session: FIRST, name: "first" }, flows, () => current);
  screens.open();
  fields(page)[0].value = "wrong234";
  page.press("Continue");
  page.press(MAKE);
  await until(() => !screens.making, "the refused flow to end");
  await new Promise((resolve) => setTimeout(resolve, 20)); // the button would be drawn right after the flow ends
  assert.equal(hasAgain(page), false);
});

test("Type the code again, case 8: an emptied name field and a tap on Make passkey show the name message and no button", async () => {
  const { page } = await refusedOnce();
  fields(page)[0].value = "";
  page.press(MAKE);
  assert.equal(statusOf(page), TEXT.label);
  assert.equal(hasAgain(page), false);
});
