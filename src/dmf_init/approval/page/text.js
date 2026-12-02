// Everything the page tells the person. Each message says what happened and what to try next.

/** The one second-passkey sentence for any count (decision 145). A3 and R2 share it. */
export const KEEP_TWO = "Keep at least two passkeys, so a lost device or account doesn't lock you out.";

export const TEXT = {
  link: "This link can't be used. It may have expired, another device may have used it, or "
    + "the passkey list may have changed. Nothing was added. Start again from the console. If "
    + "this device made a passkey for this page, you can remove it from the device's passkey settings.",
  noLink: "Open the link from the console or the installer. This page needs the session in the link.",
  noPrompt: "If nothing happened, close the browser completely, open the link again and tap 'Make passkey' once more.",
  cancelled: "If you cancelled the passkey prompt or it timed out, try again when you are ready.",
  failed: "The passkey step failed. Try again, or use another device.",
  attachment: "Use a passkey on this device. Security keys and a phone nearby aren't accepted here.",
  algorithm: "This device made a passkey of a type that isn't accepted. Try another device or browser.",
  noPrf: "This device can't use a passkey to protect the recovery keys. Try another device or browser.",
  missingOutput: "This passkey can't protect the recovery keys, so the page stopped before enrolling it. "
    + "Try another device or browser.",
  label: "The name can have 1 to 40 characters: letters A to Z, digits, spaces and , ' . -, starting "
    + "with a letter or digit. Change the name and try again.",
  labelInUse: "A passkey with this name is already enrolled. Capital letters and extra spaces don't make a name different. "
    + "Choose another name and try again.",
  declined: "The enrollment was cancelled. Nothing was changed.",
  mismatch: "The values from the service don't match what this page expects. Nothing was signed and "
    + "no copy was made. Cancel this enrollment and start again from the console.",
  abandoned: "The service refused the new passkey's copy, and the one-time key that allowed it is "
    + "now spent. Nothing was added. Start again from the console.",
  enrolled: "The new passkey was added. It can approve from now on.",
  noFingerprint: "No fingerprint is shown, because this page has no result of its own to compute it "
    + "from. Cancel this enrollment and start again from the console.",
  enrolledHere: "This passkey is enrolled. It can approve from now on.",
  ended: "This session has ended, and this page can't tell whether the passkey was added. Look at the "
    + "approving device, or at the installer at a first enrollment. If it says the passkey was added, you "
    + "are done. If it says the change hasn't finished, follow its text and don't start a new session.",
  differ: "If the 16 characters differ, cancel here and on the other device, and don't confirm there. "
    + "Someone else may have made a passkey.",
  waiting: "Approve on the other device. A session lasts 10 minutes.",
  waitDetails: "Waiting for the new passkey's details. They appear after the new device finishes its steps. "
    + "Keep this page open.",
  stillWaiting: "Still waiting. The new device may not be finished, this link may be meant for a different step, "
    + "or the session may have ended. Keep this page open, or open the link again from the console.",
  otherEnded: "This page's 10 minutes for this session have passed. A change sent from another screen or device "
    + "may have been made or may still finish, and this page can't tell. Don't start a new session for the same "
    + "change while its outcome may be unknown. If another screen says the change hasn't finished, follow its text.",
  removeList: "These passkeys are enrolled. Choose the one to remove.",
  removeAlike: "Some passkeys here read the same. This page can't remove those, because it can't show which is which.",
  removeLoading: "Loading the passkeys.",
  removing: "Removing the passkey. Keep this page open.",
  removed: "The passkey was removed.",
  removeLast: "The last passkey can't be removed. Add a passkey first.",
  removeRefused: "This step was refused, and the service doesn't say why: the session may have ended, this link "
    + "may be meant for a different step, the passkeys may have changed while you worked, or the record of this "
    + "change was refused. If an earlier try of this step got no answer, the change may already have been made, "
    + "and this page can't tell. The list at the start of a removal shows which passkeys are enrolled. If this "
    + "repeats, ask the person who runs the installation. A passkey can't remove itself, so if you chose this "
    + "device's own passkey, use another device.",
  removePending: "This change hasn't finished yet, and it may still finish. No other passkey can be added or "
    + "removed until it does. Keep this screen open and tap 'Try again'. If it still hasn't finished, ask the "
    + "person who runs the installation before you start anything new.",
  removeNotDone: "This page didn't remove the passkey.",
  warning: "Add a passkey that lives in another account. " + KEEP_TWO + " The count of passkeys per "
    + "account is reported by you and isn't verified.",
};

export const WARNING_ICON = "⚠";

/** W17: shown when a later enrollment's create call rejects with the excluded list's error. */
export const secondPasskeyText = (host) => `The browser didn't make a second passkey for ${host}. `
  + "It does this when the password manager that the prompt used already holds an enrolled passkey "
  + "for this address. Don't try again with the same password manager.";

/** N1's line under the name field. */
export const nameLine = (host) => `If you already have a passkey for ${host} in the password manager `
  + "that the prompt offers, you can cancel the prompt.";

/** N3's sentence. `first` is true at a first enrollment, where the installer shows the characters. */
export const compareLine = (characters, first) => `Check that the ${first ? "installer" : "approving device"} `
  + `shows these 16 characters: ${characters}.`;

/** W11 in a removal: the prompt gave no passkey. */
export const noPasskeyText = (host) => "No passkey was used. If you cancelled, try again. If this device has no "
  + `passkey for ${host}, use a device that has one, so that you don't enroll again by mistake.`;

/** R2's sentence. `subject` names the chosen entry: its label and date, or "the passkey with no label" (and its date, if any) when it has no label. */
export const removeLine = (subject) => `Remove ${subject}? If you remove it, it can no longer approve anything. `
  + "If it has approved a new device or an operation, it has seen the recovery keys, and removing it doesn't "
  + "change them. The next prompt asks for your screen lock.";
