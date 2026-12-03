// Runs one role of the page against a live approval service, for tests/test_page_flow.py.
// Usage: node run.mjs <config.json>. The config names the service's public address, the session,
// the role ("new", "enrolled", "seal" or "open"), the code, and the fake authenticator's credential
// and key. It prints one JSON line: the outcome, or the message key of the refusal.
//
// Test options: `secret` ("wrong" or "missing") changes the second request's secret, `group` is
// sent with it, and `reportSecret` adds the secret the page held to the output, so a test can
// look for it in logs and files. "seal" and "open" make and open a copy with a fake passkey's
// PRF output, which is how a test builds the enrolled passkey's copy and reads the new one.

import { readFileSync } from "node:fs";

import { Refused, createApi } from "../../../src/dmf_init/approval/page/api.js";
import { concat, fromB64url, sha256, toB64url, utf8 } from "../../../src/dmf_init/approval/page/bytes.js";
import { deriveKeyPair, openCopy, prfSalt, sealCopy } from "../../../src/dmf_init/approval/page/hpke.js";
import { runEnrolled } from "../../../src/dmf_init/approval/page/enrolled.js";
import { runNewDevice } from "../../../src/dmf_init/approval/page/newdevice.js";
import { PageError } from "../../../src/dmf_init/approval/page/webauthn.js";
import { fakeCredentials, makeKey } from "../support/authenticator.mjs";

const config = JSON.parse(readFileSync(process.argv[2]));
const credentialId = config.credentialId ? fromB64url(config.credentialId) : crypto.getRandomValues(new Uint8Array(16));
const keyPairOf = async (id) => deriveKeyPair(await sha256(concat(utf8("prf"), id, await prfSalt())));
if (config.role === "seal") {
  const id = fromB64url(config.credentialId);
  const copy = await sealCopy((await keyPairOf(id)).pk, id, fromB64url(config.plaintext));
  console.log(JSON.stringify({ copy: toB64url(copy) }));
  process.exit(0);
}
if (config.role === "open") {
  const id = fromB64url(config.credentialId);
  const plain = await openCopy(await keyPairOf(id), id, fromB64url(config.copy));
  console.log(JSON.stringify({ plaintext: toB64url(plain) }));
  process.exit(0);
}
const credentials = fakeCredentials({
  origin: config.origin, rpId: config.rpId, credentialId, key: await makeKey(config.jwk),
  registrationPrf: config.registrationPrf ?? "output",
});
const send = createApi(fetch, config.base);
let secretSeen = null;
const post = async (path, body) => {
  if ("copy" in body) secretSeen = body.secret;
  if (config.secret && "copy" in body) {
    body = { ...body, secret: config.secret === "wrong" ? toB64url(new Uint8Array(32)) : undefined };
  }
  return send(path, body);
};
const env = {
  post, credentials, now: () => performance.now(), rpId: config.rpId,
  origin: config.origin, group: config.group, confirm: async (text) => { env.shown = text; return true; }, approve: async () => {},
};
const done = (value) => console.log(JSON.stringify(value));
try {
  if (config.role === "new") {
    const stages = await runNewDevice(env, config.session, config.code ?? "", config.label ?? "iPad, Chrome");
    if (!stages.hasOutput) await stages.takeOutput(); // the page asks for each of these after a tap
    const made = await stages.bind();
    done({ fingerprint: made.fingerprint, credentialId: toB64url(credentialId) });
  } else {
    await runEnrolled(env, config.session);
    done({ finished: true, ...(config.reportSecret ? { secret: secretSeen } : {}) });
  }
} catch (error) {
  if (error instanceof PageError) done({ error: error.key, shown: env.shown });
  else done({ error: error instanceof Refused ? "refused" : "check", detail: String(error), shown: env.shown });
}
