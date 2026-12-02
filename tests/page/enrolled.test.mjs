// The enrolled device's page flow, including the release and the new copy, and the second-passkey warning.
// The evidence is what dmf-init's `evidence_of` presents for a bound credential (the fixture
// built by tests/page_fixture.py), so the page's four checks run on real signed bytes.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { Refused } from "../../src/dmf_init/approval/page/api.js";
import { concat, fromB64url, fromHex, sha256, toB64url, utf8 } from "../../src/dmf_init/approval/page/bytes.js";
import { deriveKeyPair, prfSalt, sealCopy } from "../../src/dmf_init/approval/page/hpke.js";
import { runEnrolled } from "../../src/dmf_init/approval/page/enrolled.js";
import { messageFor } from "../../src/dmf_init/approval/page/main.js";
import { TEXT } from "../../src/dmf_init/approval/page/text.js";
import { secondPasskeyWarning } from "../../src/dmf_init/approval/page/warning.js";
import { PageError } from "../../src/dmf_init/approval/page/webauthn.js";
import { fakeCredentials, makeKey } from "./support/authenticator.mjs";

const fixture = JSON.parse(readFileSync(process.env.DMF_SERVICE_FIXTURE));
const SESSION = fixture.session;
const APPROVER = Uint8Array.from({ length: 16 }, (_, i) => 0x80 + i);

const KEYS = utf8("recovery keys of the facility, held as one plaintext");
const SECRET = toB64url(Uint8Array.from({ length: 32 }, (_, i) => 200 - i)); // a stand-in release secret

/** The approver's own copy, sealed to the key its fake authenticator's PRF output gives. */
async function approverCopy() {
  const prf = await sha256(concat(utf8("prf"), APPROVER, await prfSalt()));
  return toB64url(await sealCopy((await deriveKeyPair(prf)).pk, APPROVER, KEYS));
}

/** `second(body)` answers the second request. `released` changes the first request's answer. */
async function setup({ evidence = fixture.evidence.ok, again, confirm = true, prf = true,
  second = () => ({ result: "done" }), released = (answer) => answer } = {}) {
  const posts = [];
  const bodies = [];
  let reads = 0;
  const copy = await approverCopy();
  const post = async (path, body) => {
    posts.push(path.split("/").pop() + (body.step ? `:${body.step}` : ""));
    bodies.push({ path, body: structuredClone(body) });
    if (path.endsWith("/credential")) return structuredClone(reads++ ? again ?? evidence : evidence);
    if (path.endsWith("/finish")) {
      return "copy" in body ? second(body) : released({ result: "released", copy, secret: SECRET });
    }
    return { message: fixture.messages["enroll-approve"].fields,
      challenge: toB64url(fromHex(fixture.messages["enroll-approve"].challenge)),
      options: [toB64url(APPROVER)], groups: [] };
  };
  const shown = [];
  const credentials = fakeCredentials({ origin: fixture.origin, rpId: fixture.rp_id, credentialId: APPROVER,
    key: await makeKey(), assertionPrf: prf });
  const env = { post, credentials, now: () => 0, rpId: fixture.rp_id, origin: fixture.origin,
    confirm: async (text) => { shown.push(text); return confirm; } };
  return { env, posts, bodies, shown, credentials, run: () => runEnrolled(env, SESSION) };
}

const refused = (promise, key) => assert.rejects(promise, (error) => error instanceof PageError ? error.key === key : key === "mismatch");

test("the enrolled page releases its copy and posts a new one made for the new key (case 28)", async () => {
  const { run, posts, shown, credentials, bodies } = await setup();
  await run();
  assert.deepEqual(shown, [fixture.fingerprint]); // dmf-init's fingerprint of the same credential
  assert.deepEqual(posts, ["credential", "begin:enroll-approve", "credential", "finish:enroll-approve",
    "finish:enroll-approve"]);
  assert.equal(credentials.calls.get.length, 1);
  const [first, second] = bodies.slice(3).map((entry) => entry.body);
  assert.deepEqual(Object.keys(first).sort(), ["response", "session", "step"]);
  assert.deepEqual(Object.keys(second).sort(), ["copy", "registry_version", "secret", "session", "step"]);
  assert.equal(second.secret, SECRET);
  assert.equal(second.registry_version, fixture.evidence.ok.registry_version);
  // The copy is sealed to the key that `bind` fixed. The real service's test opens it with the new
  // passkey's own key (tests/test_page_flow.py).
  const made = fromB64url(second.copy);
  assert.equal(made[0], 1);
  assert.ok(made.length >= 50 && made.length <= 4096);
  assert.notEqual(second.copy, await approverCopy());
});

test("the group, when given, goes in the second request only", async () => {
  const { env, bodies } = await setup();
  env.group = "new";
  await runEnrolled(env, SESSION);
  const finishes = bodies.filter((entry) => entry.path.endsWith("/finish")).map((entry) => entry.body);
  assert.equal(finishes[0].group, undefined);
  assert.equal(finishes[1].group, "new");
});

test("a refused second request abandons the enrollment with a plain message and sends nothing more", async () => {
  const { run, posts } = await setup({ second: () => { throw new Refused("refused"); } });
  await assert.rejects(run(), (error) => error instanceof PageError && error.key === "abandoned"
    && messageFor(error) === TEXT.abandoned && /spent/.test(TEXT.abandoned));
  assert.equal(posts.filter((post) => post === "finish:enroll-approve").length, 2);
});

test("an answer that holds no secret leads to a refused second request and an abandoned enrollment", async () => {
  const seen = [];
  const { run } = await setup({
    released: ({ copy }) => ({ result: "released", copy }),
    second: (body) => { seen.push(body); throw new Refused("refused"); },
  });
  await refused(run(), "abandoned");
  assert.equal("secret" in seen[0] && seen[0].secret !== undefined, false);
});

test("a copy that doesn't open ends the flow before any second request", async () => {
  const { run, posts } = await setup({ released: (answer) => ({ ...answer, copy: toB64url(new Uint8Array(80)) }) });
  await refused(run(), "mismatch");
  assert.equal(posts.filter((post) => post === "finish:enroll-approve").length, 1);
});

test("the secret and the keys reach no URL, log or storage, on success and on refusal", async () => {
  const written = [];
  const spy = { setItem: (...args) => written.push(args), getItem: () => null, removeItem() {}, clear() {} };
  const saved = { local: globalThis.localStorage, session: globalThis.sessionStorage, cookie: globalThis.document };
  const logged = [];
  const consoleSaved = {};
  for (const name of ["log", "info", "warn", "error", "debug"]) {
    consoleSaved[name] = console[name];
    console[name] = (...args) => logged.push(args.map(String).join(" "));
  }
  Object.defineProperty(globalThis, "localStorage", { value: spy, configurable: true });
  Object.defineProperty(globalThis, "sessionStorage", { value: spy, configurable: true });
  try {
    for (const second of [undefined, () => { throw new Refused("refused"); }]) {
      const attempt = await setup(second ? { second } : {});
      await attempt.run().catch(() => {});
      for (const entry of attempt.bodies) {
        assert.ok(!entry.path.includes(SECRET), "the secret is in a URL");
      }
    }
  } finally {
    Object.assign(console, consoleSaved);
    for (const name of ["localStorage", "sessionStorage"]) delete globalThis[name];
    if (saved.local) globalThis.localStorage = saved.local;
    if (saved.session) globalThis.sessionStorage = saved.session;
  }
  assert.deepEqual(written, []);
  assert.ok(!logged.join("\n").includes(SECRET));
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

const A3_WARNING = "Add a passkey that lives in another account. Keep at least two passkeys, so a lost device "
  + "or account doesn't lock you out. The count of passkeys per account is reported by you and isn't verified.";

test("the warning shows unless two explicitly claimed groups exist, with an icon and a word (case 42)", () => {
  for (const groups of [null, [], ["a"], ["a", "a"]]) {
    const warning = secondPasskeyWarning(groups);
    assert.equal(warning.word, "Recommended");
    assert.ok(warning.icon.length > 0);
    assert.equal(warning.text, A3_WARNING);
  }
  assert.equal(secondPasskeyWarning(["a", "b"]), null);
  assert.equal(secondPasskeyWarning(["a", "b", "c"]), null);
  assert.equal(TEXT.warning, A3_WARNING);
});

function fromHexOf(b64) {
  return Uint8Array.from(Buffer.from(b64, "base64url"));
}
