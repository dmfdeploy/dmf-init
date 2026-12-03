// The second-passkey warning (case 42, "The second-passkey warning").
//
// The warning shows unless the page can show that two explicitly claimed groups exist. A
// credential with no answer is unknown and never counts, one passkey never clears it, and two
// passkeys in one group don't either. It carries an icon and a word, never colour alone, and it
// never blocks an enrollment, an approval or a removal.

import { infoNode } from "./info.js";
import { TEXT, WARNING_ICON } from "./text.js";

/** `groups` is the list of claimed group IDs the service sent, or null when the page has none. */
export function secondPasskeyWarning(groups) {
  const claimed = new Set(groups ?? []);
  if (claimed.size >= 2) return null;
  return { icon: WARNING_ICON, word: TEXT.warningWord, text: TEXT.warning, detail: TEXT.warningDetail };
}

/** The warning's box: the icon, the word and the text, then the info symbol when there is a detail. */
export function warningBox(screens, found) {
  const box = screens.el("div", "", { class: "warning" });
  box.append(screens.el("p", `${found.icon} ${found.word}: ${found.text}`));
  if (found.detail) box.append(infoNode(screens.doc, found.detail));
  return box;
}

/** R2's warning: the one sentence alone, with the same icon and word as A3's. */
export const removalWarning = () => ({ icon: WARNING_ICON, word: TEXT.warningWord, text: TEXT.keepTwo });
