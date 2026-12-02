// Everything the page tells the person. Each message says what happened and what to try next.

export const TEXT = {
  link: "This link can't be used. It may have expired, another device may have used it, or "
    + "the passkey list may have changed. Nothing was added. Start again from the console. If "
    + "this device made a passkey for this page, you can remove it from the device's passkey settings.",
  noLink: "Open the link from the console or the installer. This page needs the session in the link.",
  noPrompt: "If nothing happened, close the browser completely, open the link again and tap 'Make passkey' once more.",
  cancelled: "The passkey prompt was cancelled or timed out. Try again when you are ready.",
  failed: "The passkey step failed. Try again, or use another device.",
  attachment: "This page needs a passkey that lives on this device. A security key or a phone over "
    + "a QR code can't be used. Try again on the device that will hold the passkey.",
  algorithm: "This device made a passkey of a type this page doesn't support (it needs ES256). "
    + "Use another device. Remove the unused passkey from this device's settings.",
  noPrf: "This device or browser can't make the key that protects the copy (the passkey PRF feature "
    + "is missing). Use a supported browser: Safari, Chrome or Samsung Internet on a current device.",
  missingOutput: "The device did not return the key material this page needs. The new passkey was "
    + "discarded. Remove it from this device's passkey settings, then start again from the console.",
  label: "The name can have 1 to 40 characters: letters A to Z, digits, spaces and , ' . -, starting "
    + "with a letter or digit. Change the name and try again.",
  declined: "The enrollment was cancelled. Nothing was changed.",
  mismatch: "The values from the service don't match what this page expects. Nothing was signed and "
    + "no copy was made. Cancel this enrollment and start again from the console.",
  abandoned: "The service refused the new passkey's copy, and the one-time key that allowed it is "
    + "now spent. Nothing was added. Start again from the console.",
  enrolled: "The new passkey was added. It can approve from now on.",
  noFingerprint: "No fingerprint is shown, because this page has no result of its own to compute it "
    + "from. Cancel this enrollment and start again from the console.",
  warning: "Add a second passkey that lives in another account. One passkey is a single "
    + "point of loss. The count of passkeys per account is reported by you and isn't verified.",
};

export const WARNING_ICON = "⚠";

/** W17: shown when a later enrollment's create call rejects with the excluded list's error. */
export const secondPasskeyText = (host) => `The browser didn't make a second passkey for ${host}. `
  + "It does this when the password manager that the prompt used already holds an enrolled passkey "
  + "for this address. Don't try again with the same password manager.";

/** N1's line under the name field. */
export const nameLine = (host) => `If you already have a passkey for ${host} in the password manager `
  + "that the prompt offers, you can cancel the prompt.";
