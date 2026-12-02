// The page's own view: what it shows for a link, for a new link in the same tab, for the
// second-passkey warning, and after a flow ends in success. The two roles are scripted.

import assert from "node:assert/strict";
import test from "node:test";

import { mount } from "../../src/dmf_init/approval/page/main.js";
import { TEXT } from "../../src/dmf_init/approval/page/text.js";
import { fakePage } from "./support/dom.mjs";

const FIRST = "AAECAwQFBgcICQoLDA0ODw";
const SECOND = "EBESExQVFhcYGRobHB0eHw";
const APPROVE = "Approve a new passkey from this device";
const ADD = "Add a passkey on this device";
const settle = () => new Promise((resolve) => setImmediate(resolve));

const approver = (groups) => ({
  runEnrolled: async (env) => { assert.equal(await env.confirm("P24O MYH5 FW4E RT4P"), true); return { groups }; },
});

test("a link opened in a tab that shows the page replaces the missing-link message", () => {
  const page = fakePage("");
  mount(page.doc, page.win, {});
  assert.equal(page.app.textContent, TEXT.noLink);
  page.follow(`#${FIRST}`);
  assert.notEqual(page.app.textContent, TEXT.noLink);
  assert.ok(page.buttons().length === 2);
});

test("a second link starts the flow for the second session", async () => {
  const page = fakePage(`#${FIRST}`);
  const seen = [];
  mount(page.doc, page.win, { runEnrolled: async (_env, session) => { seen.push(session); return { groups: [] }; },
    runNewDevice: async () => "X" });
  page.follow(`#${SECOND}`);
  page.press(APPROVE);
  await settle();
  assert.deepEqual(seen, [SECOND]);
  assert.equal(page.win.location.hash, ""); // the fragment leaves the address again
});

test("the second-passkey warning says Recommended once, with its icon", async () => {
  const page = fakePage(`#${FIRST}`);
  mount(page.doc, page.win, approver([]));
  page.press(APPROVE);
  await settle();
  page.press("They match");
  await settle();
  const [warning] = page.app.find((n) => n.attributes.class === "warning");
  assert.equal(warning.textContent.match(/Recommended/g).length, 1);
  assert.match(warning.textContent, /^⚠ Recommended: Add a second passkey/);
});

test("after the new passkey was added the approver's page has no buttons and no fingerprint", async () => {
  const page = fakePage(`#${FIRST}`);
  mount(page.doc, page.win, approver([]));
  page.press(APPROVE);
  await settle();
  assert.ok(page.app.find((n) => n.attributes.id === "fingerprint").length === 1);
  page.press("They match");
  await settle();
  assert.match(page.app.textContent, new RegExp(TEXT.enrolled));
  assert.equal(page.buttons().length, 0);
  assert.equal(page.app.find((n) => n.attributes.id === "fingerprint").length, 0);
  assert.equal(page.app.find((n) => n.tag === "input").length, 0);
});

test("the new device's finished screen offers no start controls and keeps its fingerprint", async () => {
  const page = fakePage(`#${FIRST}`);
  mount(page.doc, page.win, { runNewDevice: async () => "P24O MYH5 FW4E RT4P" });
  page.press(ADD);
  await settle();
  assert.equal(page.buttons().length, 0);
  assert.equal(page.app.find((n) => n.tag === "input").length, 0);
  assert.equal(page.app.find((n) => n.attributes.id === "fingerprint")[0].textContent, "P24O MYH5 FW4E RT4P");
});

test("the new device's finished screen shows the warning's label once (case 42)", async () => {
  const page = fakePage(`#${FIRST}`);
  mount(page.doc, page.win, { runNewDevice: async () => "P24O MYH5 FW4E RT4P" });
  page.press(ADD);
  await settle();
  const [warning] = page.app.find((n) => n.attributes.class === "warning");
  assert.equal(warning.textContent.match(/Recommended/g).length, 1);
  assert.equal(page.app.textContent.match(/Recommended/g).length, 1);
});

// A flow that a newer link replaced sends nothing more. The stand-in flows below use the env the
// page gives them, the way the real flows do.
const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r; }); return { promise, resolve }; };
const withNetwork = (page) => {
  const sent = [];
  page.win.fetch = async (path) => { sent.push(path); return { status: 200, json: async () => ({}) }; };
  return sent;
};

test("an approver whose assertion returns after a newer link sends no release and no commit", async () => {
  const page = fakePage(`#${FIRST}`);
  const sent = withNetwork(page);
  const prompt = deferred();
  page.win.navigator.credentials = { get: () => prompt.promise };
  mount(page.doc, page.win, { runEnrolled: async (env) => {
    await env.credentials.get({});
    await env.post("/finish", {});
    return { groups: [] };
  } });
  page.press(APPROVE);
  await settle();
  page.follow(`#${SECOND}`);
  prompt.resolve({});
  await settle();
  assert.deepEqual(sent, []);
});

test("a new device replaced during its create call sends no finish request", async () => {
  const page = fakePage(`#${FIRST}`);
  const sent = withNetwork(page);
  const prompt = deferred();
  page.win.navigator.credentials = { create: () => prompt.promise };
  mount(page.doc, page.win, { runNewDevice: async (env) => {
    await env.post("/begin", {});
    await env.credentials.create({});
    await env.post("/finish", {});
    return "X";
  } });
  page.press(ADD);
  await settle();
  page.follow(`#${SECOND}`);
  prompt.resolve({});
  await settle();
  assert.deepEqual(sent, ["/begin"]);
});

test("a flow that no newer link replaced still runs to the end", async () => {
  const page = fakePage(`#${FIRST}`);
  const sent = withNetwork(page);
  page.win.navigator.credentials = { get: async () => ({}) };
  mount(page.doc, page.win, { runEnrolled: async (env) => {
    await env.credentials.get({});
    await env.post("/finish", {});
    return { groups: [] };
  } });
  page.press(APPROVE);
  await settle();
  assert.deepEqual(sent, ["/finish"]);
  assert.match(page.app.textContent, new RegExp(TEXT.enrolled));
});

test("a click on They match after a newer link replaced the session rejects and sends nothing", async () => {
  const page = fakePage(`#${FIRST}`);
  const sent = withNetwork(page);
  let outcome = "pending";
  mount(page.doc, page.win, { runEnrolled: async (env) => {
    try {
      outcome = await env.confirm("P24O MYH5 FW4E RT4P");
    } catch {
      outcome = "rejected";
      throw new Error("stopped");
    }
    await env.post("/finish", {});
    return { groups: [] };
  } });
  page.press(APPROVE);
  await settle();
  const yes = page.buttons().find((b) => b.textContent === "They match");
  page.follow(`#${SECOND}`);
  yes.click();
  await settle();
  assert.equal(outcome, "rejected");
  assert.deepEqual(sent, []);
});
