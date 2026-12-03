// The table of texts (`text.js`): its shape, the keys that the code reads, and the five texts that
// the code used to join from parts. No test here knows a browser; each reads the table or runs the
// code that shows a text.

import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";

import { RegisterRefused, messageFor } from "../../src/dmf_init/approval/page/errortext.js";
import { mount } from "../../src/dmf_init/approval/page/main.js";
import {
  PROMPT, TEXT, approveNoPasskeyText, fill, removeLine,
} from "../../src/dmf_init/approval/page/text.js";
import { removalWarning, secondPasskeyWarning } from "../../src/dmf_init/approval/page/warning.js";
import { PageError } from "../../src/dmf_init/approval/page/webauthn.js";
import { fakePage } from "./support/dom.mjs";
import { SESSION } from "./support/service.mjs";
import { until } from "./support/wait.mjs";

const PAGE = new URL("../../src/dmf_init/approval/page/", import.meta.url);
const NAMES = ["host", "characters", "label", "date"];
// The names that the caller of each text fills. A text with no entry here has no placeholder.
const FILLED = {
  makeLine: ["host"], nameLine: ["host"], secondPasskeyText: ["host"], noPasskeyText: ["host"],
  approveNoPasskeyText: ["host"], compareLineFirst: ["characters"], compareLineLater: ["characters"],
  approveLine: ["characters"], removeLine: ["label", "date"], removeListButton: ["label", "date"],
};
// Keys that no code reads yet. noPromptConfirm and endedLater hold the text of noPrompt and endedFirst
// (read by a later change). link is shown for a refusal at the second Confirm step and for a lost
// answer, and noFingerprint is read by nothing.
const READ_BY_A_LATER_CHANGE = ["noPromptConfirm", "endedLater"];
const READ_BY_NOTHING = ["noFingerprint"];

const placeholders = (text) => [...text.matchAll(/\{(\w+)\}/g)].map((found) => found[1]);
const source = (name) => readFileSync(new URL(name, PAGE), "utf8");

test("every key of the table holds a non-empty string", () => {
  for (const [key, text] of Object.entries(TEXT)) {
    assert.equal(typeof text, "string", key);
    assert.notEqual(text.trim(), "", key);
  }
});

test("each string of the table sits on a line of its own: one key, one string, no joining", () => {
  const lines = source("text.js").split("\n");
  const body = lines.slice(lines.indexOf("export const TEXT = {") + 1, lines.indexOf("};"));
  assert.ok(body.length > 60);
  for (const line of body) {
    assert.match(line, /^$|^ {2}\/\/ |^ {2}\w+: "(?:[^"\\]|\\.)*",$/, line.slice(0, 60));
  }
});

test("a placeholder in a text is one of the four names, and the caller of that text fills exactly those", () => {
  for (const [key, text] of Object.entries(TEXT)) {
    const found = placeholders(text);
    for (const name of found) assert.ok(NAMES.includes(name), `${key}: {${name}}`);
    assert.deepEqual([...new Set(found)].sort(), [...(FILLED[key] ?? [])].sort(), key);
  }
});

test("filling the names that a key's caller gives leaves no brace in any text", () => {
  const values = { host: "pass.example", characters: "ABCD EFGH IJKL MNOP", label: "iPad", date: "2 Dec 2026" };
  for (const [key, text] of Object.entries(TEXT)) {
    const filled = fill(text, Object.fromEntries((FILLED[key] ?? []).map((name) => [name, values[name]])));
    assert.doesNotMatch(filled, /[{}]/, key);
  }
});

test("a text with a name that no value fills throws instead of showing the name", () => {
  assert.throws(() => fill(TEXT.makeLine, {}), /no value for \{host\}/);
  assert.throws(() => fill(TEXT.removeLine, { label: "iPad" }), /no value for \{date\}/);
});

test("a filled value that holds braces is shown as it is and filled once", () => {
  assert.equal(fill("{label}, {date}", { label: "{date}", date: "x" }), "{date}, x");
});

test("every key that the code reads exists, and the keys that nothing reads are the listed ones", () => {
  const code = readdirSync(PAGE).filter((name) => name.endsWith(".js"))
    .map((name) => source(name).split("\n").filter((line) => !/^ {2}\w+: "/.test(line)).join("\n")).join("\n");
  // `TEXT.x` in the code, the keys of a `PageError`, and the keys that `describeFailure` gives a failed prompt.
  const read = new Set([...code.matchAll(/\b(?:TEXT\.|PageError\(")(\w+)/g)].map((found) => found[1]));
  for (const key of ["noPrompt", "cancelled", "failed"]) read.add(key);
  // Read through a function of `text.js` (`makeLine`, `removeLine`, ...) or through `PROMPT`.
  const named = [...Object.keys(FILLED), ...Object.keys(TEXT).filter((key) => /^(n1b|n2|a2)(Sentence|Wait|Button)$/.test(key))];
  // `secondPasskey` and `approveNoPasskey` are keys of a `PageError` whose text a function builds.
  for (const key of read) assert.ok(key in TEXT || ["secondPasskey", "approveNoPasskey"].includes(key), key);
  const unread = Object.keys(TEXT).filter((key) => !read.has(key) && !named.includes(key));
  assert.deepEqual(unread.sort(), [...READ_BY_A_LATER_CHANGE, ...READ_BY_NOTHING].sort());
});

test("PROMPT's three screens take their sentence, button and wait text from the table", () => {
  assert.deepEqual(PROMPT.n1b, { sentence: TEXT.n1bSentence, button: TEXT.n1bButton, wait: TEXT.n1bWait });
  assert.deepEqual(PROMPT.n2, { sentence: TEXT.n2Sentence, button: TEXT.n2Button, wait: TEXT.n2Wait });
  assert.deepEqual(PROMPT.a2, { sentence: TEXT.a2Sentence, button: TEXT.a2Button, wait: TEXT.a2Wait });
});

test("the variant keys that the code doesn't pick yet hold the text of the key that it does pick", () => {
  assert.equal(TEXT.noPromptConfirm, TEXT.noPrompt);
  assert.equal(TEXT.endedLater, TEXT.endedFirst);
});

// ---- the five texts that the code once joined from parts: today's output, word for word ----

const KEEP_TWO = "Keep at least two passkeys, so a lost device or account doesn't lock you out.";
const W12 = "This step was refused, and the service doesn't say why: the session may have ended, this link may be "
  + "meant for a different step, the passkeys may have changed while you worked, or the record of this change was "
  + "refused. If an earlier try of this step got no answer, the change may already have been made, and this page "
  + "can't tell. The list at the start of a removal shows which passkeys are enrolled. If this repeats, ask the "
  + "person who runs the installation.";

test("the second-passkey warning shows its sentence, the one-sentence rule and the unverified count, whole", () => {
  assert.deepEqual(secondPasskeyWarning(null), {
    icon: "⚠", word: "Recommended",
    text: `Add a passkey that lives in another account. ${KEEP_TWO} The count of passkeys per account is reported by you and isn't verified.`,
  });
  assert.deepEqual(removalWarning(), { icon: "⚠", word: "Recommended", text: KEEP_TWO });
});

test("the removal's question names the label and the date and keeps its three sentences, whole", () => {
  assert.equal(removeLine("Anna's iPad", "12 Nov 2026"), "Remove Anna's iPad, added 12 Nov 2026? If you remove it, it can "
    + "no longer approve anything. If it has approved a new device or an operation, it has seen the recovery keys, and "
    + "removing it doesn't change them. The next prompt asks for your screen lock.");
});

test("an approving device whose prompt gave no passkey is told the removal's text and the console's code", () => {
  const expected = "No passkey was used. If you cancelled, try again. If this device has no passkey for pass.example, use a "
    + "device that has one, so that you don't enroll again by mistake. On the console, 'Use another device to approve' "
    + "shows a code for such a device.";
  assert.equal(approveNoPasskeyText("pass.example"), expected);
  assert.equal(messageFor(new PageError("approveNoPasskey"), "pass.example"), expected);
});

test("a refused second request of an approval shows W12's own text, and a refused register step does not", () => {
  assert.equal(messageFor(new PageError("abandoned")), W12);
  assert.equal(messageFor(new PageError("refused")), W12);
  assert.notEqual(messageFor(new RegisterRefused("refused")), W12);
});

test("a removal whose listing the service refuses shows W12 and the sentence about this device's own passkey", async () => {
  const page = fakePage(`#${SESSION}.remove`);
  page.win.fetch = async () => ({ status: 403, json: async () => ({}) });
  mount(page.doc, page.win, {});
  const own = "A passkey can't remove itself, so if you chose this device's own passkey, use another device.";
  await until(() => page.app.textContent === `${W12} ${own}`, "the removal's refusal text");
});
