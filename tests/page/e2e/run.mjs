// Runs one role of the page against a live approval service, for tests/test_page_flow.py.
// Usage: node run.mjs <config.json>. The config names the service's public address, the session,
// the role ("new" or "enrolled"), the code, and the fake authenticator's credential and key.
// It prints one JSON line: the outcome, or the message key of the refusal.

import { readFileSync } from "node:fs";

import { Refused, createApi } from "../../../src/dmf_init/approval/page/api.js";
import { fromB64url } from "../../../src/dmf_init/approval/page/bytes.js";
import { runEnrolled } from "../../../src/dmf_init/approval/page/enrolled.js";
import { runNewDevice } from "../../../src/dmf_init/approval/page/newdevice.js";
import { PageError } from "../../../src/dmf_init/approval/page/webauthn.js";
import { fakeCredentials, makeKey } from "../support/authenticator.mjs";

const config = JSON.parse(readFileSync(process.argv[2]));
const credentialId = config.credentialId ? fromB64url(config.credentialId) : crypto.getRandomValues(new Uint8Array(16));
const credentials = fakeCredentials({
  origin: config.origin, rpId: config.rpId, credentialId, key: await makeKey(config.jwk),
  registrationPrf: config.registrationPrf ?? "output",
});
const env = {
  post: createApi(fetch, config.base), credentials, now: () => performance.now(), rpId: config.rpId,
  origin: config.origin, confirm: async (text) => { env.shown = text; return true; },
};
const done = (value) => console.log(JSON.stringify(value));
try {
  if (config.role === "new") {
    done({ fingerprint: await runNewDevice(env, config.session, config.code ?? "") });
  } else {
    await runEnrolled(env, config.session);
    done({ finished: true });
  }
} catch (error) {
  if (error instanceof PageError) done({ error: error.key, shown: env.shown });
  else done({ error: error instanceof Refused ? "refused" : "check", detail: String(error), shown: env.shown });
}
