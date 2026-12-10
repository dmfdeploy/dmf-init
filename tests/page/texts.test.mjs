// The table of texts (`text.js`): its shape, its placeholders and `fill`, and the five texts that
// the code used to join from parts. No test here knows a browser; each reads the table or runs the
// code that shows a text.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { RegisterRefused, messageFor } from "../../src/dmf_init/approval/page/errortext.js";
import { mount } from "../../src/dmf_init/approval/page/main.js";
import {
  PROMPT, TEXT, fill, say,
} from "../../src/dmf_init/approval/page/text.js";
import { removalWarning, secondPasskeyWarning } from "../../src/dmf_init/approval/page/warning.js";
import { PageError } from "../../src/dmf_init/approval/page/webauthn.js";
import { fakePage } from "./support/dom.mjs";
import { SESSION } from "./support/service.mjs";
import { until } from "./support/wait.mjs";

const PAGE = new URL("../../src/dmf_init/approval/page/", import.meta.url);
const NAMES = ["host", "characters", "label", "date", "reference"];
// The test's own list of the placeholder names per key, not what a caller fills. A text with no entry here has no placeholder.
const FILLED = {
  makeLine: ["host"], nameLine: ["host"], secondPasskeyText: ["host"], noPasskeyText: ["host"],
  approveNoPasskeyText: ["host"], compareLineFirst: ["characters"], compareLineLater: ["characters"],
  approveLine: ["characters"], removeLine: ["label", "date"], removeListButton: ["label", "date"], referenceLine: ["reference"],
};
const placeholders = (text) => [...text.matchAll(/\{(\w+)\}/g)].map((found) => found[1]);
const source = (name) => readFileSync(new URL(name, PAGE), "utf8");

test("every key of the table holds a string that is not blank", () => {
  for (const [key, text] of Object.entries(TEXT)) {
    assert.equal(typeof text, "string", key);
    assert.notEqual(text.trim(), "", key);
  }
});

test("every line of the table is blank, a comment, or one key with one quoted string and no joining, and the table has more than 60 lines", () => {
  const lines = source("text.js").split("\n");
  const body = lines.slice(lines.indexOf("export const TEXT = {") + 1, lines.indexOf("};"));
  assert.ok(body.length > 60);
  for (const line of body) {
    assert.match(line, /^$|^ {2}\/\/ |^ {2}\w+: "(?:[^"\\]|\\.)*",$/, line.slice(0, 60));
  }
});

test("a placeholder in a text is one of the five names, and the names match the test's own list for that key", () => {
  for (const [key, text] of Object.entries(TEXT)) {
    const found = placeholders(text);
    for (const name of found) assert.ok(NAMES.includes(name), `${key}: {${name}}`);
    assert.deepEqual([...new Set(found)].sort(), [...(FILLED[key] ?? [])].sort(), key);
  }
});

test("filling the names that the test's own list gives for a key leaves no brace in any text", () => {
  const values = { host: "pass.example", characters: "ABCD EFGH IJKL MNOP", label: "iPad", date: "2 Dec 2026", reference: "binding" };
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

test("PROMPT's screens n1b, n2 and a2 hold exactly their sentence, button and wait text from the table, and n1b also its sentence detail", () => {
  assert.deepEqual(PROMPT.n1b, { sentence: TEXT.n1bSentence, detail: TEXT.n1bSentenceDetail, button: TEXT.n1bButton, wait: TEXT.n1bWait });
  assert.deepEqual(PROMPT.n2, { sentence: TEXT.n2Sentence, button: TEXT.n2Button, wait: TEXT.n2Wait });
  assert.deepEqual(PROMPT.a2, { sentence: TEXT.a2Sentence, button: TEXT.a2Button, wait: TEXT.a2Wait });
});

test("endedFirst names the installer only, endedLater names the approving device only, and they share one detail", () => {
  assert.ok(TEXT.endedFirst.includes("the installer") && !TEXT.endedFirst.includes("approving device"));
  assert.ok(TEXT.endedLater.includes("the approving device") && !TEXT.endedLater.includes("installer"));
  assert.equal(typeof TEXT.endedFirstDetail, "string");
  assert.equal(TEXT.endedLaterDetail, TEXT.endedFirstDetail);
});

test("at least 20 keys end in Detail, and every one of them has a base key with a short line", () => {
  const details = Object.keys(TEXT).filter((key) => key.endsWith("Detail"));
  assert.ok(details.length >= 20);
  for (const key of details) assert.ok(TEXT[key.slice(0, -"Detail".length)], key);
});

test("say fills the short line, gives the short line and the detail of a key that has one, gives no detail for a key that has none, and throws on an unknown key", () => {
  assert.deepEqual(say("makeLine", { host: "pass.example" }), {
    line: "The next prompt asks for your fingerprint, face, or PIN to make a passkey for pass.example.", detail: undefined,
  });
  assert.deepEqual(say("differ"), { line: TEXT.differ, detail: TEXT.differDetail });
  assert.throws(() => say("noSuchKey"), /noSuchKey/);
});

test("say throws an error that names the key for an unknown key and for a name that Object inherits", () => {
  assert.throws(() => say("noSuchKey"), (error) => error instanceof Error && error.message.includes("noSuchKey"));
  assert.throws(() => say("toString"), (error) => error instanceof Error && error.message.includes("toString"));
  assert.throws(() => messageFor(new PageError("noSuchKey")), (error) => error instanceof Error && error.message.includes("noSuchKey"));
});

// ---- the five texts that the code once joined from parts, whole, with the short line and the detail ----

const KEEP_TWO = "Keep at least two passkeys, so a lost device or account doesn't lock you out.";
const REFUSED = "The service refused this step. Don't start a new session until you know the result.";
const REFUSED_DETAIL = "The session may have ended, the link may be for a different step, or the passkeys may have changed. "
  + "If this repeats, ask the person who runs the installation.";

test("the second-passkey warning holds the icon, the word, its two sentences, and the detail about the count, and the removal's warning holds the same icon and word with only the second sentence and no detail", () => {
  assert.deepEqual(secondPasskeyWarning(null), {
    icon: "⚠", word: "Recommended",
    text: `Add a passkey that lives in another account. ${KEEP_TWO}`,
    detail: "The number of passkeys per account is what you reported. This page doesn't verify it.",
  });
  assert.deepEqual(removalWarning(), { icon: "⚠", word: "Recommended", text: KEEP_TWO });
});

test("Removal question text, case 1", () => {
  assert.deepEqual(say("removeLine", { label: "Anna's iPad", date: "12 Nov 2026" }), {
    line: "Remove Anna's iPad, added 12 Nov 2026? It can no longer approve anything. Removing it doesn't change the "
      + "recovery keys, and the next prompt asks for your fingerprint, face, or PIN.",
    detail: "If it approved a new device or an operation, it has seen the recovery keys, and removing it doesn't change them.",
  });
});

test("an approving device whose prompt gave no passkey is told to try again or use a device with a passkey for the host, and the detail says such a device avoids enrolling again and that the console shows a code for it", () => {
  assert.deepEqual(messageFor(new PageError("approveNoPasskey"), "pass.example"), {
    line: "The prompt returned no passkey. Try again, or use a device that has a passkey for pass.example.",
    detail: "Using a device that has one keeps you from enrolling again by mistake. On the console, 'Use another device "
      + "to approve' shows a code for such a device.",
  });
});

test("messageFor gives the refusal's short line and detail for the abandoned and refused keys, and not for a refused register step", () => {
  const refused = { line: REFUSED, detail: REFUSED_DETAIL };
  assert.deepEqual(messageFor(new PageError("abandoned")), refused);
  assert.deepEqual(messageFor(new PageError("refused")), refused);
  assert.notDeepEqual(messageFor(new RegisterRefused("refused")), refused);
});

test("a removal whose listing the service refuses shows the refusal's short line, with the reason in it and the advice behind the symbol", async () => {
  const page = fakePage(`#${SESSION}.remove`);
  page.win.fetch = async () => ({ status: 403, json: async () => ({}) });
  mount(page.doc, page.win, {});
  await until(() => page.app.find((n) => n.attributes.role === "status")[0]?.textContent === "The service refused this step. A passkey can't approve its own removal, so use another device.", "the removal's refusal text");
  const [detail] = page.app.find((n) => n.tag === "details");
  assert.match(detail.textContent, /Don't start a new session until you know the result\. If this repeats, ask the person who runs the installation\./);
});
