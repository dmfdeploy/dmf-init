// How a message is drawn: the short line, and behind an info symbol the detail, when the key has one.
// The symbol is a native `<details>`, so a tap, a click, Enter or Space opens it and the browser
// tells a screen reader its state. The stylesheet draws the ring and the letter. Escape closes it
// and returns focus to the summary. A message draws a new `<details>`, so its detail starts closed.

import { TEXT } from "./text.js";

const NONE = { line: "" };

export function element(doc, tag, text, attributes = {}) {
  const node = doc.createElement(tag);
  node.textContent = text;
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

/** The `<details>` for one detail text. Its summary holds the name that a screen reader says, and nothing else. */
export function infoNode(doc, detail) {
  const summary = element(doc, "summary", "");
  summary.append(element(doc, "span", TEXT.infoLabel, { class: "sr-only" }));
  const node = element(doc, "details", "", { class: "info" });
  node.append(summary, element(doc, "p", detail));
  node.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !node.open) return;
    node.open = false;
    summary.focus();
  });
  return node;
}

const detailNodes = (doc, detail) => (detail ? [infoNode(doc, detail)] : []);

/** A sentence that isn't a status: its paragraph, then the info symbol when the message has a detail. */
export function messageNodes(doc, { line, detail }) {
  return [element(doc, "p", line), ...detailNodes(doc, detail)];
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
      [detail = null] = detailNodes(doc, message.detail);
      if (detail) node.append(detail);
    },
  };
}
