// The enrolled device's page flow, up to the parked copy, and the second-passkey warning.
// The evidence is what dmf-init's `evidence_of` presents for a bound credential (the fixture
// built by tests/page_fixture.py), so the page's four checks run on real signed bytes.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { fromHex, toB64url } from "../../src/dmf_init/approval/page/bytes.js";
import { runEnrolled } from "../../src/dmf_init/approval/page/enrolled.js";
import { messageFor } from "../../src/dmf_init/approval/page/main.js";
import { TEXT } from "../../src/dmf_init/approval/page/text.js";
import { secondPasskeyWarning } from "../../src/dmf_init/approval/page/warning.js";
import { PageError } from "../../src/dmf_init/approval/page/webauthn.js";
import { fakeCredentials, makeKey } from "./support/authenticator.mjs";

const fixture = JSON.parse(readFileSync(process.env.DMF_SERVICE_FIXTURE));
const SESSION = fixture.session;
const APPROVER = Uint8Array.from({ length: 16 }, (_, i) => 0x80 + i);

async function setup({ evidence = fixture.evidence.ok, again, confirm = true, prf = true } = {}) {
  const posts = [];
  let reads = 0;
  const post = async (path, body) => {
    posts.push(path.split("/").pop() + (body.step ? `:${body.step}` : ""));
    if (path.endsWith("/credential")) return structuredClone(reads++ ? again ?? evidence : evidence);
    return { message: fixture.messages["enroll-approve"].fields,
      challenge: toB64url(fromHex(fixture.messages["enroll-approve"].challenge)),
      options: [toB64url(APPROVER)], groups: [] };
  };
  const shown = [];
  const credentials = fakeCredentials({ origin: fixture.origin, rpId: fixture.rp_id, credentialId: APPROVER,
    key: await makeKey(), assertionPrf: prf });
  const env = { post, credentials, now: () => 0, rpId: fixture.rp_id, origin: fixture.origin,
    confirm: async (text) => { shown.push(text); return confirm; } };
  return { env, posts, shown, credentials, run: () => runEnrolled(env, SESSION) };
}

const refused = (promise, key) => assert.rejects(promise, (error) => error instanceof PageError ? error.key === key : key === "mismatch");

test("the enrolled page runs up to the copy and stops there, with no finish and no copy (case 28)", async () => {
  const { run, posts, shown, credentials } = await setup();
  await refused(run(), "parked");
  assert.deepEqual(shown, [fixture.fingerprint]); // dmf-init's fingerprint of the same credential
  assert.deepEqual(posts, ["credential", "begin:enroll-approve", "credential"]);
  assert.equal(credentials.calls.get.length, 1);
  assert.match(messageFor(new PageError("parked")), /doesn't release that copy yet/);
});

test("nothing but the read happens until the administrator confirms the fingerprint (decision 109)", async () => {
  const { run, posts, credentials } = await setup({ confirm: false });
  await refused(run(), "declined");
  assert.deepEqual(posts, ["credential"]);
  assert.equal(credentials.calls.get.length, 0);
});

test("a binding that doesn't match the pending credential's key makes no copy and signs nothing (case 34)", async () => {
  const bent = structuredClone(fixture.evidence.ok);
  bent.pk = toB64url(Uint8Array.from(fromHexOf(bent.pk), (value, i) => (i === 0 ? value ^ 1 : value)));
  const { run, posts, credentials } = await setup({ evidence: bent });
  await refused(run(), "mismatch");
  assert.deepEqual(posts, ["credential"]); // no begin, so no enroll-approve message exists
  assert.equal(credentials.calls.get.length, 0);
});

test("a credential with its own key and a valid-looking bind differs in the fingerprint and fails check 3", async () => {
  const own = await makeKey();
  const other = structuredClone(fixture.evidence.ok);
  other.cose_key = toB64url(own.cose);
  other.public_key = toB64url(own.spki.slice(26));
  const attempt = await setup({ evidence: other });
  await refused(attempt.run(), "mismatch"); // the administrator confirmed anyway: check 3 refuses
  assert.equal(attempt.shown.length, 1);
  assert.notEqual(attempt.shown[0], fixture.fingerprint);
  assert.deepEqual(attempt.posts, ["credential"]);
  assert.equal(attempt.credentials.calls.get.length, 0);
});

test("a value that changes between the first fetch and the last is refused (decision 109)", async () => {
  const changed = structuredClone(fixture.evidence.ok);
  changed.session = "AAECAwQFBgcICQoLDA0ODg";
  const { run, credentials } = await setup({ again: changed });
  await refused(run(), "mismatch");
  assert.equal(credentials.calls.get.length, 1);
});

test("an assertion with no PRF output ends the flow (case 35 on the enrolled side)", async () => {
  const { run } = await setup({ prf: false });
  await refused(run(), "missingOutput");
});

test("the warning shows unless two explicitly claimed groups exist, with an icon and a word (case 42)", () => {
  for (const groups of [null, [], ["a"], ["a", "a"]]) {
    const warning = secondPasskeyWarning(groups);
    assert.equal(warning.word, "Recommended");
    assert.ok(warning.icon.length > 0 && /second passkey/.test(warning.text));
  }
  assert.equal(secondPasskeyWarning(["a", "b"]), null);
  assert.equal(secondPasskeyWarning(["a", "b", "c"]), null);
  assert.match(TEXT.warning, /isn't verified/);
});

function fromHexOf(b64) {
  return Uint8Array.from(Buffer.from(b64, "base64url"));
}
