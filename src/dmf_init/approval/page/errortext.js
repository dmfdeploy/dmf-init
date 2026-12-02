// The message for any error the page's flows raise.

import { Refused } from "./api.js";
import { TEXT, secondPasskeyText } from "./text.js";
import { PageError } from "./webauthn.js";

/**
 * A refusal from the service is one message for every cause. `host` is the page's own host name,
 * which W17 names.
 */
export function messageFor(error, host = "") {
  if (error instanceof Refused) return TEXT.link;
  if (error instanceof PageError) return error.key === "secondPasskey" ? secondPasskeyText(host) : TEXT[error.key];
  return TEXT.mismatch; // a check on the service's values failed: no WebAuthn call was involved
}
