// The message for any error the page's flows raise.

import { NoAnswer, Refused } from "./api.js";
import { TEXT, approveNoPasskeyText, secondPasskeyText } from "./text.js";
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

/** True for an error of the credential call itself: the prompt can be shown again. */
export const isPromptFailure = (error) => error instanceof PageError
  && ["noPrompt", "cancelled", "failed", "approveNoPasskey"].includes(error.key);

/**
 * `host` is the page's own host name, which W17 and W11 name. `first` is true at a first
 * enrollment, where W3 names the installer.
 */
export function messageFor(error, host = "", first = false) {
  if (error instanceof RegisterRefused) return first ? TEXT.registerRefusedFirst : TEXT.registerRefusedLater;
  if (error instanceof Refused) return TEXT.link;
  if (error instanceof PageError) {
    if (error.key === "secondPasskey") return secondPasskeyText(host);
    if (error.key === "approveNoPasskey") return approveNoPasskeyText(host);
    return TEXT[error.key];
  }
  return TEXT.mismatch; // a check on the service's values failed: no WebAuthn call was involved
}
