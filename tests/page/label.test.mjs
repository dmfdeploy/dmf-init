// The new passkey's name and the excluded list at a later enrollment (D8; cases 53, 74, 75 and 77,
// decisions 134, 142 and 143). A scripted service records each request; a fake authenticator plays
// the browser's create call and fails it with the error a test names.

import assert from "node:assert/strict";
import test from "node:test";

import { messageFor, mount } from "../../src/dmf_init/approval/page/main.js";
import { toB64url } from "../../src/dmf_init/approval/page/bytes.js";
import { checkLabel, proposeLabel } from "../../src/dmf_init/approval/page/label.js";
import { runNewDevice } from "../../src/dmf_init/approval/page/newdevice.js";
import { TEXT, nameLine, secondPasskeyText } from "../../src/dmf_init/approval/page/text.js";
import { PageError } from "../../src/dmf_init/approval/page/webauthn.js";
import { fakeCredentials, makeKey } from "./support/authenticator.mjs";
import { fakePage } from "./support/dom.mjs";
import { ORIGIN, RP_ID, SESSION, newDeviceService } from "./support/service.mjs";

const CREDENTIAL = Uint8Array.from({ length: 16 }, (_, i) => 0x40 + i);
const LINK = "AAECAwQFBgcICQoLDA0ODw";
/** Wait until the flow the button started has ended: the status no longer says it is waiting. */
async function settled(page, limitMs = 10000) {
  const deadline = Date.now() + limitMs;
  while (page.app.textContent.includes("Waiting for the passkey prompt.")) {
    if (Date.now() > deadline) {
      throw new Error(`the page flow was still waiting for the passkey prompt after ${limitMs} ms`);
    }
    await new Promise((resolve) => setTimeout(resolve, 1));
  }
}
// Three IDs of different lengths, not sorted, so a reordered or cut list is visible.
const LISTED = [new Uint8Array([9, 9, 9, 9]), new Uint8Array(32).fill(1), new Uint8Array(16).fill(200)];
const listed = LISTED.map(toB64url);

async function setup({ service = {}, failWith } = {}) {
  const key = await makeKey();
  const credentials = fakeCredentials({ origin: ORIGIN, rpId: RP_ID, credentialId: CREDENTIAL, key,
    registrationPrf: "output", failWith });
  const stand = newDeviceService(service);
  const env = { post: stand.post, credentials, now: () => 0, rpId: RP_ID, origin: ORIGIN };
  return { credentials, posts: stand.posts, env, run: (label = "iPad, Chrome") => runNewDevice(env, SESSION, "", label) };
}

const failing = (name) => (kind) => (kind === "create" ? Object.assign(new Error("x"), { name }) : null);

test("the excluded list reaches the create call as excludeCredentials, decoded, in order and complete (case 74)", async () => {
  const { run, credentials } = await setup({ service: { exclude: listed } });
  await run();
  const sent = credentials.calls.create[0].excludeCredentials;
  assert.equal(sent.length, 3);
  sent.forEach((entry, at) => {
    assert.equal(entry.type, "public-key");
    assert.deepEqual(new Uint8Array(entry.id), LISTED[at]);
  });
});

test("an answer without an excluded list sends no excludeCredentials key (a first enrollment)", async () => {
  const { run, credentials } = await setup();
  await run();
  assert.equal("excludeCredentials" in credentials.calls.create[0], false);
});

test("a list that isn't an array of base64url strings is a mismatch and no create call is made", async () => {
  for (const exclude of ["AAAA", { 0: "AAAA" }, [1], ["AAAA", "not base64url!"], [null]]) {
    const { run, credentials } = await setup({ service: { exclude } });
    await assert.rejects(run(), (error) => error instanceof PageError && error.key === "mismatch", JSON.stringify(exclude));
    assert.equal(credentials.calls.create.length, 0);
  }
});

test("InvalidStateError on a later enrollment is W17, with the page's host and no way to retry (case 74)", async () => {
  const { run } = await setup({ service: { exclude: listed }, failWith: failing("InvalidStateError") });
  const page = fakePage(`#${LINK}.new`);
  mount(page.doc, page.win, { runNewDevice: () => run().catch((error) => {
    assert.equal(error.errorName, "InvalidStateError"); // the page's state keeps the name
    throw error;
  }) });
  page.press("Make passkey");
  await settled(page);
  const text = page.app.textContent;
  assert.equal(text, secondPasskeyText(page.win.location.hostname));
  assert.equal(text, "The browser didn't make a second passkey for approve.dmf.example.com. It does this when the "
    + "password manager that the prompt used already holds an enrolled passkey for this address. Don't try again "
    + "with the same password manager.");
  assert.equal(page.buttons().length, 0);
  assert.equal(page.app.find((n) => n.tag === "input").length, 0);
  assert.ok(!/try again\b(?! with the same)/i.test(text));
});

test("another error name on a later enrollment doesn't show W17", async () => {
  for (const name of ["NotAllowedError", "AbortError", "UnknownError", "SecurityError", "NotSupportedError"]) {
    const { run } = await setup({ service: { exclude: listed }, failWith: failing(name) });
    await assert.rejects(run(), (error) => {
      assert.equal(error.errorName, name);
      assert.notEqual(error.key, "secondPasskey");
      assert.notEqual(messageFor(error, RP_ID), secondPasskeyText(RP_ID));
      return true;
    }, name);
  }
});

test("InvalidStateError on a first enrollment (no list sent) is a plain failure, not W17", async () => {
  const { run } = await setup({ failWith: failing("InvalidStateError") });
  await assert.rejects(run(), (error) => error.key === "failed" && messageFor(error, RP_ID) === TEXT.failed);
});

test("no error name appears in any text of the page or in any request body", async () => {
  const names = ["InvalidStateError", "NotAllowedError", "AbortError", "UnknownError"];
  for (const name of names) {
    const { run, posts } = await setup({ service: { exclude: listed }, failWith: failing(name) });
    const page = fakePage(`#${LINK}.new`);
    mount(page.doc, page.win, { runNewDevice: () => run() });
    page.press("Make passkey");
    await settled(page);
    assert.ok(posts.length > 0 && page.app.textContent.length > 0 && !page.app.textContent.includes("Waiting"), name);
    assert.ok(!page.app.textContent.includes(name), name);
    assert.ok(!JSON.stringify(posts).includes(name), name);
  }
  for (const value of Object.values(TEXT)) assert.ok(!/Error\b/.test(value));
  assert.ok(!/Error\b/.test(secondPasskeyText("x")));
});

test("the excluded IDs appear in no text of the page (decision 134)", async () => {
  const { run } = await setup({ service: { exclude: listed } });
  const page = fakePage(`#${LINK}.new`);
  mount(page.doc, page.win, { runNewDevice: async () => { await run(); return { fingerprint: "P24O MYH5 FW4E RT4P", credentialId: "AAAA" }; } });
  page.press("Make passkey");
  await settled(page);
  assert.equal(page.app.find((n) => n.attributes.id === "fingerprint").length, 1); // the flow did finish
  for (const id of listed) assert.ok(!page.app.textContent.includes(id));
  const failedPage = fakePage(`#${LINK}.new`);
  const { run: failRun } = await setup({ service: { exclude: listed }, failWith: failing("InvalidStateError") });
  mount(failedPage.doc, failedPage.win, { runNewDevice: async () => failRun() });
  failedPage.press("Make passkey");
  await settled(failedPage);
  assert.equal(failedPage.app.textContent, secondPasskeyText(RP_ID.replace(RP_ID, failedPage.win.location.hostname)));
  for (const id of listed) assert.ok(!failedPage.app.textContent.includes(id));
});

test("the label is sent at finish and is both user names of the create call (case 77)", async () => {
  for (const label of ["iPad, Chrome", "Mac, Safari", "Work phone 2"]) {
    const { run, credentials, posts } = await setup();
    await run(label);
    const { user } = credentials.calls.create[0];
    assert.equal(user.name, label);
    assert.equal(user.displayName, label);
    assert.equal(user.id.length, 16);
    const finish = posts.find(({ path, body }) => path.endsWith("/finish") && body.step === "register");
    assert.equal(finish.body.label, label);
    assert.deepEqual(Object.keys(finish.body).sort(), ["label", "response", "session", "step"]);
  }
});

test("surrounding spaces are trimmed and nothing else in the label changes", async () => {
  const { run, posts } = await setup();
  await run("  Mac,  Safari  ");
  assert.equal(posts.find(({ body }) => body.label).body.label, "Mac,  Safari");
});

test("a label outside the rule stops the flow before begin (case 53)", async () => {
  const wrong = ["", "   ", "x".repeat(41), " ,Mac", "-Mac", "Mac_Safari", "Mäc", "a\nb", "Mac; Safari", null, 5,
    "\tName", "Name\t", "\u00a0Name", "Name\u00a0", "\nName", "Name\n", "\rName", "Name\r"];
  for (const label of wrong) {
    const { run, posts, credentials } = await setup();
    await assert.rejects(run(label), (error) => error instanceof PageError && error.key === "label", String(label));
    assert.equal(posts.length, 0);
    assert.equal(credentials.calls.create.length, 0);
    assert.match(messageFor(new PageError("label")), /^The name can have 1 to 40 characters/);
  }
  assert.throws(() => checkLabel(undefined), (error) => error.key === "label");
  assert.equal(checkLabel("x".repeat(40)), "x".repeat(40));
  assert.equal(checkLabel("9 ,'.-"), "9 ,'.-");
});

test("the page refuses a wrong name before any call, shows the name message and keeps the field", async () => {
  const page = fakePage(`#${LINK}.new`);
  const seen = [];
  mount(page.doc, page.win, { runNewDevice: async (env, session, code, label) => {
    seen.push(label);
    return runNewDevice({ ...env, post: async () => { throw new Error("a call was made"); } }, session, code, label);
  } });
  const [field] = page.app.find((n) => n.attributes.id === "label");
  field.value = "-bad";
  page.press("Make passkey");
  await settled(page);
  assert.deepEqual(seen, []); // the page checks the name first, so the flow doesn't start
  assert.match(page.app.textContent, new RegExp(TEXT.label.slice(0, 40)));
  assert.equal(field.value, "-bad");
});

test("N1 has one text input with a visible label element, a proposal, maxlength 40 and its line", () => {
  const page = fakePage(`#${LINK}.new`);
  page.win.navigator.userAgent = "Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) AppleWebKit/605.1.15 CriOS/130.0 Mobile/15E148 Safari/604.1";
  mount(page.doc, page.win, {});
  const [field] = page.app.find((n) => n.attributes.id === "label");
  assert.equal(field.tag, "input");
  assert.equal(field.attributes.maxlength, "40");
  assert.equal(field.value, "iPad, Chrome");
  const [name] = page.app.find((n) => n.tag === "label" && n.attributes.for === "label");
  assert.ok(name.textContent.length > 0);
  assert.equal(nameLine("approve.dmf.example.com"), "If you already have a passkey for approve.dmf.example.com in the "
    + "password manager that the prompt offers, you can cancel the prompt.");
  assert.ok(page.app.textContent.includes(nameLine(page.win.location.hostname)));
});

test("the proposal maps a user agent to a device word and a browser word, and passes the label rule", () => {
  const cases = [
    ["Mozilla/5.0 (iPad; CPU OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1", "iPad, Safari"],
    ["Mozilla/5.0 (iPad; CPU OS 17_5 like Mac OS X) AppleWebKit/605.1.15 CriOS/126.0 Mobile/15E148 Safari/604.1", "iPad, Chrome"],
    ["Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 Version/17.5 Mobile/15E148 Safari/604.1", "iPhone, Safari"],
    ["Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/17.5 Safari/605.1.15", "Mac, Safari"],
    ["Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36", "Mac, Chrome"],
    ["Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:127.0) Gecko/20100101 Firefox/127.0", "Mac, Firefox"],
    ["Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 Chrome/126.0.0.0 Mobile Safari/537.36", "Android, Chrome"],
    ["Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 SamsungBrowser/25.0 Chrome/121.0.0.0 Mobile Safari/537.36", "Android, Samsung Internet"],
    ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0", "Windows, Edge"],
    ["Mozilla/5.0 (X11; Linux x86_64; rv:127.0) Gecko/20100101 Firefox/127.0", "Linux, Firefox"],
    ["Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36", "Linux, Chrome"],
    ["", "This device"], [undefined, "This device"], ["curl/8.0", "This device"],
    ["Mozilla/5.0 (Windows NT 10.0)", "This device"], ["Safari/604.1", "This device"],
  ];
  for (const [agent, expected] of cases) {
    const got = proposeLabel(agent);
    assert.equal(got, expected, String(agent));
    assert.equal(checkLabel(got), got);
  }
});

test("only ASCII spaces are trimmed from the label; any other edge character is refused", () => {
  for (const edge of ["\t", "\u00a0", "\n", "\r"]) {
    for (const value of [`${edge}Name`, `Name${edge}`]) {
      assert.throws(() => checkLabel(value), (error) => error.key === "label", JSON.stringify(value));
    }
  }
  assert.equal(checkLabel("  Name  "), "Name");
  assert.equal(checkLabel(" Name"), "Name");
  assert.equal(checkLabel("Name "), "Name");
});
