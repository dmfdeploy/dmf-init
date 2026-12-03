// The reference line: a message that a check of the page stopped ends its detail with
// "Reference: <key>", and no other message shows one. A stand-in document reads the nodes.

import assert from "node:assert/strict";
import test from "node:test";

import { NoAnswer, Refused } from "../../src/dmf_init/approval/page/api.js";
import { RegisterRefused, messageFor, sayChecked } from "../../src/dmf_init/approval/page/errortext.js";
import { mount } from "../../src/dmf_init/approval/page/main.js";
import { TEXT } from "../../src/dmf_init/approval/page/text.js";
import { PageError } from "../../src/dmf_init/approval/page/webauthn.js";
import { fakePage } from "./support/dom.mjs";
import { infoNodes, paragraphsOf, statusLine } from "./support/message.mjs";
import { SESSION } from "./support/service.mjs";
import { until } from "./support/wait.mjs";

const CHECKED = ["missingOutput", "attachment", "algorithm", "noPrf", "binding", "removeNotDone", "mismatch"];
const DETAILED = ["missingOutput", "attachment", "binding", "mismatch"];

/** The make screen, where each tap on "Make passkey" fails with the next error of `errors`. */
function makePage(errors) {
  const page = fakePage(`#${SESSION}.new`);
  const queue = [...errors];
  mount(page.doc, page.win, { runNewDevice: async () => { throw queue.shift(); } });
  return page;
}

test("Reference line text", () => {
  assert.equal(TEXT.referenceLine, "Reference: {reference}");
});

test("The reference is the key: messageFor for five PageError keys, a PageError mismatch and a plain error, and sayChecked for removeNotDone", () => {
  for (const key of CHECKED.filter((k) => k !== "mismatch" && k !== "removeNotDone")) {
    assert.equal(messageFor(new PageError(key)).reference, key, key);
  }
  assert.equal(messageFor(new Error("a check failed")).reference, "mismatch");
  assert.equal(messageFor(new PageError("mismatch")).reference, "mismatch");
  assert.equal(sayChecked("removeNotDone").reference, "removeNotDone");
});

test("messageFor keeps the short line and the detail of missingOutput, attachment, binding and mismatch", () => {
  for (const key of DETAILED) {
    const message = messageFor(new PageError(key));
    assert.equal(message.line, TEXT[key], key);
    assert.equal(message.detail, TEXT[`${key}Detail`], key);
  }
});

test("No reference for Refused, NoAnswer, RegisterRefused, the keys refused, abandoned, failed, cancelled and secondPasskey, and the texts endedFirst and endedLater", () => {
  const errors = [new Refused("x"), new NoAnswer("x"), new RegisterRefused("x"), new PageError("refused"),
    new PageError("abandoned"), new PageError("failed"), new PageError("cancelled"), new PageError("secondPasskey")];
  for (const error of errors) {
    for (const first of [true, false]) assert.equal(messageFor(error, "pass.example", first).reference, undefined, error.name);
  }
  assert.equal(sayChecked("endedFirst").reference, undefined);
  assert.equal(sayChecked("endedLater").reference, undefined);
});

test("binding shows one symbol: the detail first, then the reference line", async () => {
  const page = makePage([new PageError("binding")]);
  page.press("Make passkey");
  await until(() => infoNodes(page).length === 1, "the info symbol");
  assert.equal(statusLine(page), TEXT.binding);
  assert.deepEqual(paragraphsOf(page), [[TEXT.bindingDetail, "Reference: binding"]]);
});

test("algorithm and noPrf each show one symbol that holds the reference line alone", async () => {
  for (const key of ["algorithm", "noPrf"]) {
    const page = makePage([new PageError(key)]);
    page.press("Make passkey");
    await until(() => infoNodes(page).length === 1, key);
    assert.equal(statusLine(page), TEXT[key]);
    assert.deepEqual(paragraphsOf(page), [[`Reference: ${key}`]]);
  }
});

test("the status paragraph holds the short line alone when the message has a reference", async () => {
  const page = makePage([new PageError("mismatch")]);
  page.press("Make passkey");
  await until(() => infoNodes(page).length === 1, "the info symbol");
  assert.equal(statusLine(page), TEXT.mismatch);
  assert.ok(!statusLine(page).includes("Reference"));
  assert.deepEqual(paragraphsOf(page), [[TEXT.mismatchDetail, "Reference: mismatch"]]);
});

test("a plain error on the make screen shows the reference mismatch", async () => {
  const page = makePage([new Error("a check failed")]);
  page.press("Make passkey");
  await until(() => infoNodes(page).length === 1, "the info symbol");
  assert.deepEqual(paragraphsOf(page), [[TEXT.mismatchDetail, "Reference: mismatch"]]);
});

test("a refusal and a lost answer on the make screen show their detail alone, with no reference line", async () => {
  const page = makePage([new Refused("x"), new NoAnswer("x"), new PageError("refused")]);
  const cases = [[TEXT.refusedConfirm, TEXT.refusedConfirmDetail], [TEXT.noAnswer, TEXT.noAnswerDetail], [TEXT.refused, TEXT.refusedDetail]];
  for (const [text, detail] of cases) {
    page.press("Make passkey");
    await until(() => statusLine(page) === text, text);
    assert.deepEqual(paragraphsOf(page), [[detail]], text);
  }
});
