// The info symbol: a `<details>` after the short line of a message that has a detail. The stand-in
// document has no layout, so these tests read the nodes, the attributes and the key events. The look
// of the symbol (ring, letter, hit area, colours) is in `page.css` and is checked in a browser and
// by `contrast.test.mjs`. The display values that place the symbol are pinned in
// `info-layout.test.mjs`.

import assert from "node:assert/strict";
import test from "node:test";

import { messageNodes, statusSlot } from "../../src/dmf_init/approval/page/info.js";
import { mount } from "../../src/dmf_init/approval/page/main.js";
import { TEXT } from "../../src/dmf_init/approval/page/text.js";
import { PageError } from "../../src/dmf_init/approval/page/webauthn.js";
import { fakePage } from "./support/dom.mjs";
import { detailsOf, infoNodes, statusLine, statusNode } from "./support/message.mjs";
import { SESSION } from "./support/service.mjs";
import { until } from "./support/wait.mjs";

/** The make screen, where each tap on "Make passkey" fails with the next error of `errors`. */
function makePage(errors) {
  const page = fakePage(`#${SESSION}.new`);
  const queue = [...errors];
  mount(page.doc, page.win, { runNewDevice: async () => { throw queue.shift(); } });
  return page;
}
const summaryOf = (details) => details.find((n) => n.tag === "summary")[0];

test("a message with a detail shows its short line, one closed info symbol, and the detail text", async () => {
  const page = makePage([new PageError("attachment")]);
  page.press("Make passkey");
  await until(() => infoNodes(page).length === 1, "the info symbol");
  const [details] = infoNodes(page);
  assert.equal(statusLine(page), TEXT.attachment);
  assert.ok(!details.open);
  assert.deepEqual(detailsOf(page), [TEXT.attachmentDetail]);
});

test("the summary holds the hidden name 'More about this message' and nothing else", async () => {
  const page = makePage([new PageError("attachment")]);
  page.press("Make passkey");
  await until(() => infoNodes(page).length === 1, "the info symbol");
  const summary = summaryOf(infoNodes(page)[0]);
  assert.equal(summary.textContent, "More about this message");
  assert.equal(summary.children.length, 1);
  assert.equal(summary.children[0].attributes.class, "sr-only");
});

test("the status paragraph holds only the short line, with no details element inside, and is the first child of the element that holds the details", async () => {
  const page = makePage([new PageError("attachment")]);
  page.press("Make passkey");
  await until(() => infoNodes(page).length === 1, "the info symbol");
  assert.equal(statusNode(page).find((n) => n.tag === "details").length, 0);
  assert.equal(statusNode(page).textContent, TEXT.attachment);
  const [details] = infoNodes(page);
  assert.equal(details.parent.children[0], statusNode(page)); // the detail follows the status paragraph
});

test("a second message leaves the status paragraph in the page and changes only its text", async () => {
  const page = makePage([new PageError("attachment"), new PageError("failed")]);
  page.press("Make passkey");
  await until(() => infoNodes(page).length === 1, "the info symbol");
  const status = statusNode(page);
  page.press("Make passkey");
  await until(() => statusLine(page) === TEXT.failed, "the second message");
  assert.equal(statusNode(page), status);
  assert.equal(status.removed, 0); // no parent took the status paragraph out
  assert.equal(status.textContent, TEXT.failed);
  assert.equal(infoNodes(page).length, 0);
});

test("a tap on the symbol opens the detail and a second tap closes it", async () => {
  const page = makePage([new PageError("attachment")]);
  page.press("Make passkey");
  await until(() => infoNodes(page).length === 1, "the info symbol");
  const [details] = infoNodes(page);
  summaryOf(details).click();
  assert.equal(details.open, true);
  summaryOf(details).click();
  assert.equal(details.open, false);
});

test("Escape closes an open detail and returns focus to the summary", async () => {
  const page = makePage([new PageError("attachment")]);
  page.press("Make passkey");
  await until(() => infoNodes(page).length === 1, "the info symbol");
  const [details] = infoNodes(page);
  const summary = summaryOf(details);
  summary.click();
  summary.press("Escape"); // pressed on the summary, as the focus is there
  assert.equal(details.open, false);
  assert.equal(summary.focused, 1);
});

test("Escape on a closed detail leaves it closed and does not move focus", async () => {
  const page = makePage([new PageError("attachment")]);
  page.press("Make passkey");
  await until(() => infoNodes(page).length === 1, "the info symbol");
  const [details] = infoNodes(page);
  const summary = summaryOf(details);
  summary.press("Escape");
  assert.ok(!details.open);
  assert.equal(summary.focused, 0);
});

test("a key other than Escape leaves a closed detail closed and an open detail open, and does not move focus", async () => {
  const page = makePage([new PageError("attachment")]);
  page.press("Make passkey");
  await until(() => infoNodes(page).length === 1, "the info symbol");
  const [details] = infoNodes(page);
  const summary = summaryOf(details);
  summary.press("a");
  assert.ok(!details.open);
  summary.click();
  summary.press("a");
  assert.equal(details.open, true);
  assert.equal(summary.focused, 0);
});

test("a message with no detail removes the open detail of the message before it, and a later message with a detail draws a new closed one with its own detail text", async () => {
  const page = makePage([new PageError("attachment"), new PageError("failed"), new PageError("missingOutput")]);
  page.press("Make passkey");
  await until(() => infoNodes(page).length === 1, "the first detail");
  const [first] = infoNodes(page);
  summaryOf(first).click();
  assert.equal(first.open, true);
  page.press("Make passkey");
  await until(() => statusLine(page) === TEXT.failed, "the second message");
  assert.equal(infoNodes(page).length, 0); // the message with no detail drew none, and the open one is gone
  page.press("Make passkey");
  await until(() => statusLine(page) === TEXT.missingOutput, "the third message");
  const [third] = infoNodes(page);
  assert.notEqual(third, first);
  assert.ok(!third.open);
  assert.deepEqual(detailsOf(page), [TEXT.missingOutputDetail]);
});

test("a message with no detail draws no details element", async () => {
  const page = makePage([new PageError("failed")]);
  page.press("Make passkey");
  await until(() => statusLine(page) === TEXT.failed, "the message");
  assert.equal(infoNodes(page).length, 0);
});

test("a page address with no readable link shows the short line, and the detail in one closed info symbol", () => {
  const page = fakePage("");
  mount(page.doc, page.win, {});
  assert.equal(statusLine(page), TEXT.noLink);
  assert.deepEqual(detailsOf(page), [TEXT.noLinkDetail]);
  assert.ok(!infoNodes(page)[0].open);
});

test("the second-passkey warning box holds a paragraph and then a details element with the warning detail, and the page has one info symbol", async () => {
  const page = fakePage(`#${SESSION}.approve`);
  mount(page.doc, page.win, { runEnrolled: async (env) => { await env.confirm("P24O MYH5 FW4E RT4P"); return { groups: [] }; } });
  await until(() => page.buttons().some((b) => b.textContent === "They match"), "the comparison");
  page.press("They match");
  await until(() => page.app.find((n) => n.attributes.class === "warning").length === 1, "the warning");
  const [box] = page.app.find((n) => n.attributes.class === "warning");
  assert.equal(box.children[0].tag, "p");
  assert.equal(box.children[1].tag, "details");
  assert.deepEqual(detailsOf({ app: box }), [TEXT.warningDetail]);
  assert.equal(infoNodes(page).length, 1);
});

test("a paragraph before an info symbol has the class lead, and a paragraph with no symbol does not", () => {
  const page = fakePage();
  const lead = (node) => node.attributes.class === "lead";
  const [withSymbol, symbol] = messageNodes(page.doc, { line: "x", detail: "d" });
  assert.ok(lead(withSymbol) && symbol.tag === "details");
  assert.ok(!lead(messageNodes(page.doc, { line: "x" })[0]));
  const slot = statusSlot(page.doc);
  const status = slot.node.children[0];
  slot.set({ line: "x", detail: "d" });
  assert.ok(lead(status));
  slot.set({ line: "y" });
  assert.ok(!lead(status));
});
