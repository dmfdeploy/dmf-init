// The display values that place the info symbol, read from `page.css` as text. This claims nothing
// about a browser: the look is checked there. The summary stays 2.75rem wide (a 44 px tap area), the
// message and the symbol are inline, and the open detail is a block.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const css = readFileSync(new URL("../../src/dmf_init/approval/page/page.css", import.meta.url), "utf8");
// The text between `{` and the next `}` on the line that starts with the selector and ` {`, or "".
const rule = (selector) => {
  const start = `${selector} {`;
  const line = css.split("\n").find((l) => l.startsWith(start));
  return line === undefined ? "" : line.slice(start.length).split("}")[0];
};

test("the summary is at least 2.75rem wide", () => {
  assert.ok(parseFloat(/width: ([\d.]+)rem/.exec(rule(".info > summary"))[1]) >= 2.75);
});

test("the summary has no negative margin", () => {
  assert.doesNotMatch(rule(".info > summary"), /margin[^;]*-\d/);
});

test("the summary is an inline flex box", () => {
  assert.match(rule(".info > summary"), /display: inline-flex;/);
});

test("the message paragraph, the warning box's first paragraph and the details element are inline", () => {
  assert.match(rule(".lead, .warning > p:first-child, .info"), /display: inline;/);
});

test("no selector names .warning > p without :first-child", () => {
  assert.doesNotMatch(css, /\.warning > p(?!:first-child)[^{}]*[{,]/);
});

test("the open detail is a block", () => {
  assert.match(rule(".info > p"), /display: block;/);
});
