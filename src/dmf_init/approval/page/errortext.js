// The message for any error the page's flows raise.

import { NoAnswer, Refused } from "./api.js";
import { say } from "./text.js";
import { PageError } from "./webauthn.js";

/** The service refused the register step. A network failure is not this: it stays a `NoAnswer`. */
export class RegisterRefused extends Refused {}

/** True for a refusal from the service, and false for a network failure. */
export const isRefusal = (error) => error instanceof Refused && !(error instanceof NoAnswer);

/** Post a request. A refusal throws what `onRefusal` makes, and a network failure stays a `NoAnswer`. */
export async function postRefusing(env, path, body, onRefusal) {
  try {
    return await env.post(path, body);
  } catch (error) {
    throw isRefusal(error) ? onRefusal() : error;
  }
}

/** Run a check on the service's values. A throw becomes W10's `binding`. */
export async function asBinding(check) {
  try {
    return await check();
  } catch {
    throw new PageError("binding");
  }
}

/** The keys of the messages that the page shows because one of its own checks stopped it. */
const CHECKED = ["missingOutput", "attachment", "algorithm", "noPrf", "binding", "removeNotDone", "mismatch"];

/** The message for `key`, with its reference when a check of the page stopped it. */
export function sayChecked(key, values = {}) {
  const message = say(key, values);
  return CHECKED.includes(key) ? { ...message, reference: key } : message;
}

/** True for an error of the credential call itself: the prompt can be shown again. */
export const isPromptFailure = (error) => error instanceof PageError
  && ["noPrompt", "cancelled", "failed", "approveNoPasskey"].includes(error.key);

/**
 * The short line and the detail (`{ line, detail }`) of the message for `error`. `host` is the
 * page's own host name, which W17 and W11 name. `first` is true at a first enrollment, where W3
 * names the installer. `confirm` is true on a "Confirm" screen (N1b and N2), which words a fast
 * failed prompt as `noPromptConfirm`.
 */
export function messageFor(error, host = "", first = false, confirm = false) {
  if (error instanceof RegisterRefused) return say(first ? "registerRefusedFirst" : "registerRefusedLater");
  if (error instanceof NoAnswer) return say("noAnswer");
  // In the page, a plain refusal reaches here only from N2's bind requests (`newdevice.js`).
  if (error instanceof Refused) return say("refusedConfirm");
  if (error instanceof PageError) {
    if (confirm && error.key === "noPrompt") return say("noPromptConfirm");
    if (error.key === "secondPasskey") return say("secondPasskeyText", { host });
    if (error.key === "approveNoPasskey") return say("approveNoPasskeyText", { host });
    return sayChecked(error.key);
  }
  return sayChecked("mismatch"); // a check on the service's values failed: no WebAuthn call was involved
}
