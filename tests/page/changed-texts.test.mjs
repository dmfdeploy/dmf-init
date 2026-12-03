// The texts that changed wording: each key's short line and its detail, as the final table of messages
// words them (column 5 and column 6, `null` for no detail). Rows 17, 21b, 23, 23b, 51, 52b, 54 and 55
// change in a later piece, and the other rows keep today's text. Each screen's own test shows the key's text
// where it appears; this one holds the whole list in one place, so a changed word shows in one diff.

import assert from "node:assert/strict";
import test from "node:test";

import { TEXT } from "../../src/dmf_init/approval/page/text.js";

const CHANGED = [
  ["noLink", "Open the link from the console or the installer.", "This page works only with the link that the console or the installer gives you."], // row 2
  ["makeLine", "The next prompt asks for your fingerprint, face, or PIN to make a passkey for {host}.", null], // row 5
  ["nameLine", "If the prompt offers a passkey you already have for {host}, you can cancel the prompt.", null], // row 6
  ["making", "Making the passkey. Confirm with your fingerprint, face, or PIN when asked.", null], // row 7
  ["label", "Use 1 to 40 characters: A to Z, digits, and spaces.", "Also allowed: , ' . - The name starts with a letter or a digit."], // row 8
  ["labelInUse", "A passkey with this name is already enrolled. Choose another name.", "Capital letters and extra spaces don't make a name different."], // row 9
  ["secondPasskeyText", "The browser didn't make a second passkey for {host}. Don't try again with the same password manager.", "The browser refuses when the password manager that the prompt used already holds an enrolled passkey for this address."], // row 10
  ["noPrompt", "If nothing happened, close the browser completely, open the link again, and tap 'Make passkey'.", null], // row 11
  ["n1bSentence", "One more prompt asks for your fingerprint, face, or PIN.", "This browser didn't return what the page needs when it made the passkey."], // row 12
  ["n1bWait", "Confirm with your fingerprint, face, or PIN when asked.", null], // row 13
  ["n2Sentence", "The next prompt asks for your fingerprint, face, or PIN to confirm the new passkey for this session.", null], // row 14
  ["n2Wait", "Confirming. Use your fingerprint, face, or PIN when asked.", null], // row 15
  ["cancelled", "You canceled the prompt, or it timed out. Try again.", null], // row 16
  ["registerRefusedFirst", "This didn't work. Follow the installer's text, and don't start a new session until you know the result.", "The code may be wrong. Someone else may have used this code first, or the session may have ended. If the installer doesn't show your 16 characters, the change may still finish."], // row 18
  ["registerRefusedLater", "This didn't work. Follow the approving device's text, and don't start a new session until you know the result.", "Someone else may have started this session first, or the session may have ended. If the approving device doesn't show your 16 characters, the change may still finish."], // row 19
  ["differ", "Cancel on the other device too, and don't confirm there. Don't start a new session until you know the result.", "Someone else may have made a passkey."], // row 22
  ["waitDetails", "Waiting for the new passkey's details. Keep this page open.", "They appear after the new device finishes its steps."], // row 25
  ["stillWaiting", "Still waiting. Keep this page open, or open the link again from the console.", "The new device may not have finished, this link may be for a different step, or the session may have ended."], // row 26
  ["a2Sentence", "The next prompt asks for your fingerprint, face, or PIN to approve the new passkey.", null], // row 28
  ["approveNoPasskeyText", "The prompt returned no passkey. Try again, or use a device that has a passkey for {host}.", "Using a device that has one keeps you from enrolling again by mistake. On the console, 'Use another device to approve' shows a code for such a device."], // row 30
  ["warning", "Add a passkey that lives in another account. Keep at least two passkeys, so a lost device or account doesn't lock you out.", "The number of passkeys per account is what you reported. This page doesn't verify it."], // row 32
  ["removeLine", "Remove {label}, added {date}? It can no longer approve anything. Removing it doesn't change the recovery keys, and the next prompt asks for your fingerprint, face, or PIN.", "If it approved a new device or an operation, it has seen the recovery keys, and removing it doesn't change them."], // row 37
  ["removePending", "This change hasn't finished yet. Keep this screen open and tap 'Try again', and don't start a new session until you know the result.", "It may still finish, and you can't add or remove another passkey until it does. If it still hasn't finished, ask the person who runs the installation before you start anything new."], // row 41
  ["noPasskeyText", "The prompt returned no passkey. Try again, or use a device that has a passkey for {host}.", "Using a device that has one keeps you from enrolling again by mistake."], // row 42
  ["removeRefused", "The service refused this step. Don't start a new session until you know the result.", "A passkey can't remove itself, so if you chose this device's own passkey, use another device. If this repeats, ask the person who runs the installation."], // row 43
  ["otherEnded", "The 10 minutes for this session have passed. Don't start a new session until you know the result.", "A change that another screen or device sent may be complete or may still finish. If another screen says the change hasn't finished, follow its text."], // row 44
  ["attachment", "Use a passkey that's on this device.", "Security keys and a phone nearby aren't accepted here."], // row 45
  ["algorithm", "This device made a passkey that this page doesn't accept. Try another device or browser.", null], // row 46
  ["missingOutput", "This passkey can't protect the recovery keys. Try another device or browser.", "The page stopped before it enrolled the passkey."], // row 48
  ["binding", "The details from the service don't match what the new device made. Cancel here, and don't start a new session until you know the result.", "Another screen or device may already have sent the change."], // row 49
  ["mismatch", "Something went wrong, so this page stopped. Don't start a new session until you know the result.", "The page stopped to be safe. If this repeats, ask the person who runs the installation."], // row 50, the operator's answer of 2026-12-03
  ["refused", "The service refused this step. Don't start a new session until you know the result.", "The session may have ended, the link may be for a different step, or the passkeys may have changed. If this repeats, ask the person who runs the installation."], // row 52
  ["abandoned", "The service refused this step. Don't start a new session until you know the result.", "The session may have ended, the link may be for a different step, or the passkeys may have changed. If this repeats, ask the person who runs the installation."], // row 53
];

test("each text that changed holds the short line and the detail of the final table", () => {
  assert.equal(CHANGED.length, 33);
  for (const [key, line, detail] of CHANGED) {
    assert.equal(TEXT[key], line, key);
    assert.equal(TEXT[`${key}Detail`] ?? null, detail, `${key}Detail`);
  }
});

// These texts are as `text.js` held them before this change.
const KEPT = [
  ["noPromptConfirm", "If nothing happened, close the browser completely, open the link again and tap 'Make passkey' once more."],
  ["endedFirst", "This session has ended, and this page can't tell whether the passkey was added. Look at the approving device, or at the installer at a first enrollment. If it says the passkey was added, you are done. If it says the change hasn't finished, follow its text and don't start a new session."],
  ["endedLater", "This session has ended, and this page can't tell whether the passkey was added. Look at the approving device, or at the installer at a first enrollment. If it says the passkey was added, you are done. If it says the change hasn't finished, follow its text and don't start a new session."],
  ["link", "This link can't be used. It may have expired, another device may have used it, or the passkey list may have changed. Nothing was added. Start again from the console. If this device made a passkey for this page, you can remove it from the device's passkey settings."],
  ["noFingerprint", "No fingerprint is shown, because this page has no result of its own to compute it from. Cancel this enrollment and start again from the console."],
];

test("the keys of rows that wait for a later piece keep their whole text and have no detail", () => {
  for (const [key, text] of KEPT) {
    assert.equal(TEXT[key], text, key);
    assert.equal(`${key}Detail` in TEXT, false, `${key}Detail`);
  }
});
