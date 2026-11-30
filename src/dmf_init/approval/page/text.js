// Everything the page tells the person. Each message says what happened and what to try next.

export const TEXT = {
  link: "This link can't be used. It may have expired, another device may have used it, or "
    + "the passkey list may have changed. Nothing was added. Start again from the console. If "
    + "this device made a passkey for this page, you can remove it from the device's passkey settings.",
  noLink: "Open the link from the console or the installer. This page needs the session in the link.",
  noPrompt: "The browser showed no passkey prompt. Close and reopen the browser, then try again.",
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
  declined: "The enrollment was cancelled. Nothing was changed.",
  mismatch: "The values from the service don't match what this page expects. Nothing was signed and "
    + "no copy was made. Cancel this enrollment and start again from the console.",
  parked: "Everything checked out up to the point where this device would open its own copy and "
    + "make the new one. This version of the service doesn't release that copy yet, so the "
    + "enrollment stops here. Nothing was changed.",
  noFingerprint: "No fingerprint is shown, because this page has no result of its own to compute it "
    + "from. Cancel this enrollment and start again from the console.",
  warning: "Recommended: add a second passkey that lives in another account. One passkey is a single "
    + "point of loss. The count of passkeys per account is reported by you and isn't verified.",
};

export const WARNING_ICON = "⚠";
