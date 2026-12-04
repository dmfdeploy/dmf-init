// How a message is drawn: the short line, and behind an info symbol the detail and the reference
// line, when the message has one. The symbol is a native `<details>` element. The stylesheet draws
// the ring and the letter, and makes the message and the symbol inline and the open detail a
// block. Escape closes it and returns focus to the summary. A message draws a new `<details>`, so
// its detail starts closed.

import { say, TEXT } from "./text.js";

const NONE = { line: "" };

export function element(doc, tag, text, attributes = {}) {
  const node = doc.createElement(tag);
  node.textContent = text;
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

/** The `<details>` for one detail text. Its summary holds the hidden label text, and nothing else. */
export function infoNode(doc, detail, reference) {
  const summary = element(doc, "summary", "");
  summary.append(element(doc, "span", TEXT.infoLabel, { class: "sr-only" }));
  const node = element(doc, "details", "", { class: "info" });
  node.append(summary);
  if (detail) node.append(element(doc, "p", detail));
  if (reference) node.append(element(doc, "p", say("referenceLine", { reference }).line));
  node.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !node.open) return;
    node.open = false;
    summary.focus();
  });
  return node;
}

const detailNodes = (doc, { detail, reference }) => (detail || reference ? [infoNode(doc, detail, reference)] : []);

/** A sentence that isn't a status: its paragraph, then the info symbol when the message has a detail or a reference. */
export function messageNodes(doc, message) {
  const symbol = detailNodes(doc, message);
  return [element(doc, "p", message.line, symbol.length ? { class: "lead" } : {}), ...symbol];
}

/**
 * The place where the page shows a message. `node` holds the status paragraph (`role="status"`,
 * the short line only) and, after it, the detail. `set` changes the text of the status paragraph, which
 * stays in place, and replaces the detail after it. `set()` clears both.
 */
export function statusSlot(doc) {
  const line = element(doc, "p", "", { role: "status" });
  const node = element(doc, "div", "");
  node.append(line);
  let detail = null;
  return {
    node,
    set(message = NONE) {
      line.textContent = message.line;
      detail?.remove();
      [detail = null] = detailNodes(doc, message);
      line.setAttribute("class", detail ? "lead" : "");
      if (detail) node.append(detail);
    },
  };
}
