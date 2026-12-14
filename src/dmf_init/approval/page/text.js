// Everything the person is told, in one table. Each message says what happened and what to try next.
// The keys follow the table of messages, and each string sits on a line of its own, so a search finds it.
// `{host}`, `{characters}`, `{label}`, `{date}` and `{reference}` are filled by `fill`. The screens read the keys
// below directly, through the functions after the table, or through `PROMPT`.
//
// A key with a `Detail` key shows the detail behind the info symbol (see `say`).
// A text can depend on the screen: `messageFor` picks noPrompt or noPromptConfirm, and the ended
// screen picks endedFirst or endedLater.
export const TEXT = {
  chooseLine: "What do you want to do?",
  noLink: "Open the link from the console or the installer.",
  noLinkDetail: "This page works only with the link that the console or the installer gives you.",
  codeLabel: "Enter the code that the installer shows.",
  makeLine: "The next prompt asks for your fingerprint, face, or PIN to make a passkey for {host}.",
  nameLine: "If the prompt offers a passkey you already have for {host}, you can cancel the prompt.",
  making: "Making the passkey. Confirm with your fingerprint, face, or PIN when asked.",
  label: "Use 1 to 40 characters: A to Z, digits, and spaces.",
  labelDetail: "Also allowed: , ' . - The name starts with a letter or a digit.",
  labelInUse: "A passkey with this name is already enrolled. Choose another name.",
  labelInUseDetail: "Capital letters and extra spaces don't make a name different.",
  secondPasskeyText: "The browser didn't make a second passkey for {host}. Don't try again with the same password manager.",
  secondPasskeyTextDetail: "The browser refuses when the password manager that the prompt used already holds an enrolled passkey for this address.",
  noPrompt: "If nothing happened, close the browser completely, open the link again, and tap 'Make passkey'.",
  n1bSentence: "One more prompt asks for your fingerprint, face, or PIN.",
  n1bSentenceDetail: "This browser didn't return what the page needs when it made the passkey.",
  n1bWait: "Confirm with your fingerprint, face, or PIN when asked.",
  n2Sentence: "The next prompt asks for your fingerprint, face, or PIN to confirm the new passkey for this session.",
  n2Wait: "Confirming. Use your fingerprint, face, or PIN when asked.",
  cancelled: "You canceled the prompt, or it timed out. Try again.",
  failed: "The passkey step failed. Try again, or use another device.",
  noPromptConfirm: "The prompt didn't finish. Tap 'Confirm' to try again.",
  registerRefusedFirst: "This didn't work. Follow the installer's text, and don't start a new session until you know the result.",
  registerRefusedFirstDetail: "The code may be wrong. Someone else may have used this code first, or the session may have ended. If the installer doesn't show your 16 characters, the change may still finish.",
  registerRefusedLater: "This didn't work. Follow the approving device's text, and don't start a new session until you know the result.",
  registerRefusedLaterDetail: "Someone else may have started this session first, or the session may have ended. If the approving device doesn't show your 16 characters, the change may still finish.",
  waiting: "Approve on the other device. A session lasts 10 minutes.",
  compareLineFirst: "Check that the installer shows these 16 characters: {characters}.",
  compareLineLater: "Check that the approving device shows these 16 characters: {characters}.",
  differ: "Cancel on the other device too, and don't confirm there. Don't start a new session until you know the result.",
  differDetail: "Someone else may have made a passkey.",
  endedFirst: "This session has ended. Check the installer to see if the passkey was added, and don't start a new session until you know.",
  endedFirstDetail: "If it says the change hasn't finished, follow its text.",
  endedLater: "This session has ended. Check the approving device to see if the passkey was added, and don't start a new session until you know.",
  endedLaterDetail: "If it says the change hasn't finished, follow its text.",
  enrolledHere: "This passkey is enrolled. It can approve from now on.",
  waitDetails: "Waiting for the new passkey's details. Keep this page open.",
  waitDetailsDetail: "They appear after the new device finishes its steps.",
  stillWaiting: "Still waiting. Keep this page open, or open the link again from the console.",
  stillWaitingDetail: "The new device may not have finished, this link may be for a different step, or the session may have ended.",
  approveLine: "Check that the new device shows these 16 characters: {characters}.",
  a2Sentence: "The next prompt asks for your fingerprint, face, or PIN to approve the new passkey.",
  a2Wait: "Adding the new passkey. Keep this page open.",
  approveNoPasskeyText: "The prompt returned no passkey. Try again, or use a device that has a passkey for {host}.",
  approveNoPasskeyTextDetail: "Using a device that has one keeps you from enrolling again by mistake. On the console, 'Use another device to approve' shows a code for such a device.",
  enrolled: "The new passkey was added. It can approve from now on.",
  warning: "Add a passkey that lives in another account. Keep at least two passkeys, so a lost device or account doesn't lock you out.",
  warningDetail: "The number of passkeys per account is what you reported. This page doesn't verify it.",
  keepTwo: "Keep at least two passkeys, so a lost device or account doesn't lock you out.",
  removeLoading: "Loading the passkeys.",
  removeList: "These passkeys are enrolled. Choose the one to remove.",
  removeLast: "The last passkey can't be removed. Add a passkey first.",
  removeLine: "Remove {label}, added {date}? It can no longer approve anything. Removing it doesn't change the recovery keys, and the next prompt asks for your fingerprint, face, or PIN.",
  removeLineDetail: "If it approved a new device or an operation, it has seen the recovery keys, and removing it doesn't change them.",
  removing: "Removing the passkey. Keep this page open.",
  removed: "The passkey was removed.",
  removeNotDone: "This page didn't remove the passkey.",
  removePending: "This change hasn't finished yet. Keep this screen open and tap 'Try again', and don't start a new session until you know the result.",
  removePendingDetail: "It may still finish, and you can't add or remove another passkey until it does. If it still hasn't finished, ask the person who runs the installation before you start anything new.",
  noPasskeyText: "The prompt returned no passkey. Try again, or use a device that has a passkey for {host}.",
  noPasskeyTextDetail: "Using a device that has one keeps you from enrolling again by mistake.",
  removeRefused: "The service refused this step. Don't start a new session until you know the result.",
  removeRefusedDetail: "If this repeats, ask the person who runs the installation.",
  removeNoAnswer: "The service didn't answer. Check your connection and open the link again.",
  otherEnded: "The 10 minutes for this session have passed. Don't start a new session until you know the result.",
  otherEndedDetail: "A change that another screen or device sent may be complete or may still finish. If another screen says the change hasn't finished, follow its text.",
  attachment: "Use a passkey that's on this device.",
  attachmentDetail: "Security keys and a phone nearby aren't accepted here.",
  algorithm: "This device made a passkey that this page doesn't accept. Try another device or browser.",
  noPrf: "This device can't use a passkey to protect the recovery keys. Try another device or browser.",
  missingOutput: "This passkey can't protect the recovery keys. Try another device or browser.",
  missingOutputDetail: "The page stopped before it enrolled the passkey.",
  binding: "The details from the service don't match what the new device made. Cancel here, and don't start a new session until you know the result.",
  bindingDetail: "Another screen or device may already have sent the change.",
  mismatch: "Something went wrong, so this page stopped. Don't start a new session until you know the result.",
  mismatchDetail: "The page stopped to be safe. If this repeats, ask the person who runs the installation.",
  refused: "The service refused this step. Don't start a new session until you know the result.",
  refusedDetail: "The session may have ended, the link may be for a different step, or the passkeys may have changed. If this repeats, ask the person who runs the installation.",
  abandoned: "The service refused this step. Don't start a new session until you know the result.",
  abandonedDetail: "The session may have ended, the link may be for a different step, or the passkeys may have changed. If this repeats, ask the person who runs the installation.",
  noAnswer: "The service didn't answer. Don't start a new session until you know the result.",
  noAnswerDetail: "This step may or may not have worked. Check your connection.",
  refusedConfirm: "The service refused this step. Don't start a new session until you know the result.",
  refusedConfirmDetail: "The session may have ended, the link may be for a different step, or the passkeys may have changed. If this repeats, ask the person who runs the installation. You can remove the unused passkey in the device's passkey settings.",
  unsealSentence: "The next prompt asks for your fingerprint, face, or PIN to unlock the secret store.",
  unsealSentenceDetail: "The service records your approval first, then tries to open the store with the share it keeps.",
  unsealWait: "Unlocking the secret store. Keep this page open.",
  unsealed: "The secret store is unlocked.",
  alreadyUnsealed: "The secret store was already unlocked.",
  alreadyUnsealedDetail: "Nothing changed.",
  stillSealed: "The secret store is still locked. Start again from the console.",
  stillSealedDetail: "The store answered but didn't open. The service recorded your approval.",
  storeRefused: "The service didn't unlock the secret store. Ask the person who runs the installation.",
  storeRefusedDetail: "The service read the store's state but didn't try to unlock it, because the state isn't one it unlocks from.",
  unsealUnknown: "The page can't tell if the secret store is unlocked. Check the console.",
  unsealUnknownDetail: "The service couldn't read the store's state, or the store didn't answer.",
  unsealRefused: "The service refused this step. Check the console before you start again.",
  unsealRefusedDetail: "The session may have ended, or the link may be for a different step. If this repeats, ask the person who runs the installation.",
  unsealNoAnswer: "The service didn't answer. Check the console to see if the secret store is unlocked.",
  unsealNoAnswerDetail: "This step may or may not have finished. Check your connection.",

  // Buttons, headings and labels.
  startFirstPasskey: "Set up the first passkey",
  startAddPasskey: "Add a passkey on this device",
  startApprove: "Approve a new device",
  startRemove: "Remove a passkey",
  codeButton: "Continue",
  nameLabel: "Name for this passkey",
  makeButton: "Make passkey",
  typeCodeAgain: "Type the code again",
  n1bButton: "Confirm",
  n2Button: "Confirm",
  a2Button: "Approve",
  matchButton: "They match",
  differButton: "They differ, cancel",
  cancelButton: "Cancel",
  removeButton: "Remove",
  unsealButton: "Unlock",
  tryAgainButton: "Try again",
  removeListButton: "{label}, {date}",
  warningWord: "Recommended",
  defaultLabelFallback: "This device",
  infoLabel: "More about this message",
  referenceLine: "Reference: {reference}",
};

/** `text` with each `{name}` replaced by `values.name`. A name with no value throws, so a missing fill never shows. */
export const fill = (text, values) => text.replace(/\{(\w+)\}/g, (_, name) => {
  if (!(name in values)) throw new Error(`no value for {${name}}`);
  return values[name];
});

/** The screens that wait for a tap before a prompt: N1b, N2 and A2. */
export const PROMPT = {
  n1b: { sentence: TEXT.n1bSentence, detail: TEXT.n1bSentenceDetail, button: TEXT.n1bButton, wait: TEXT.n1bWait },
  n2: { sentence: TEXT.n2Sentence, button: TEXT.n2Button, wait: TEXT.n2Wait },
  a2: { sentence: TEXT.a2Sentence, button: TEXT.a2Button, wait: TEXT.a2Wait },
};

/** The short line and the detail of `key`, with `values` filled. `detail` is undefined when the table has no `<key>Detail`. */
export function say(key, values = {}) {
  if (!Object.prototype.hasOwnProperty.call(TEXT, key)) throw new Error(`no text for key ${key}`);
  const detail = TEXT[`${key}Detail`];
  return { line: fill(TEXT[key], values), detail: detail === undefined ? undefined : fill(detail, values) };
}

export const WARNING_ICON = "⚠";

/** N1's first sentence. */
export const makeLine = (host) => fill(TEXT.makeLine, { host });

/** N1's line under the name field. */
export const nameLine = (host) => fill(TEXT.nameLine, { host });

/** N3's sentence. `first` is true at a first enrollment, where the installer shows the characters. */
export const compareLine = (characters, first) => fill(first ? TEXT.compareLineFirst : TEXT.compareLineLater, { characters });

/** A1's sentence. */
export const approveLine = (characters) => fill(TEXT.approveLine, { characters });
