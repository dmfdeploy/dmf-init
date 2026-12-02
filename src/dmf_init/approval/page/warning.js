// The second-passkey warning (case 42, "The second-passkey warning").
//
// The warning shows unless the page can show that two explicitly claimed groups exist. A
// credential with no answer is unknown and never counts, one passkey never clears it, and two
// passkeys in one group don't either. It carries an icon and a word, never colour alone, and it
// never blocks an enrollment, an approval or a removal.

import { KEEP_TWO, TEXT, WARNING_ICON } from "./text.js";

/** `groups` is the list of claimed group IDs the service sent, or null when the page has none. */
export function secondPasskeyWarning(groups) {
  const claimed = new Set(groups ?? []);
  if (claimed.size >= 2) return null;
  return { icon: WARNING_ICON, word: "Recommended", text: TEXT.warning };
}

/** R2's warning: the one sentence alone, with the same icon and word as A3's. */
export const removalWarning = () => ({ icon: WARNING_ICON, word: "Recommended", text: KEEP_TWO });
