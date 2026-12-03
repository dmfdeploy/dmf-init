// The enrolled device's page flow, including the release and the new copy, and the second-passkey warning.
// The evidence is what dmf-init's `evidence_of` presents for a bound credential (the fixture
// built by tests/page_fixture.py), so the page's four checks run on real signed bytes.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { NoAnswer, Refused } from "../../src/dmf_init/approval/page/api.js";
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

/**
 * `second(body)` answers the second request. `released` changes the first request's answer. `result(body)`
 * answers the result call, and `tryAgain(failure)` stands in for the tap on "Try again" (none: no button).
 */
async function setup({ evidence = fixture.evidence.ok, again, confirm = true, prf = true, failWith,
  second = () => ({ result: "done" }), released = (answer) => answer, result = () => ({ result: "not-yet" }),
  tryAgain } = {}) {
  const posts = [];
  const bodies = [];
  let reads = 0;
  const copy = await approverCopy();
  const post = async (path, body) => {
    posts.push(path.split("/").pop() + (body.step ? `:${body.step}` : ""));
    bodies.push({ path, body: structuredClone(body) });
    if (path.endsWith("/credential")) return structuredClone(reads++ ? again ?? evidence : evidence);
    if (path.endsWith("/result")) return result(body);
    if (path.endsWith("/finish")) {
      return "copy" in body ? second(body) : released({ result: "released", copy, secret: SECRET });
    }
    return { message: fixture.messages["enroll-approve"].fields,
      challenge: toB64url(fromHex(fixture.messages["enroll-approve"].challenge)),
      options: [toB64url(APPROVER)], groups: [] };
  };
  const shown = [];
  const credentials = fakeCredentials({ origin: fixture.origin, rpId: fixture.rp_id, credentialId: APPROVER,
    key: await makeKey(), assertionPrf: prf, failWith });
  const taps = []; // each call of `approve`: the failure it was given, or null at the first tap
  const env = { post, credentials, now: () => 0, rpId: fixture.rp_id, origin: fixture.origin,
    confirm: async (text) => { shown.push(text); return confirm; },
    approve: async (failure = null) => { taps.push({ failure, posts: posts.length }); },
    ...(tryAgain ? { tryAgain } : {}) };
  return { env, posts, bodies, shown, credentials, taps, run: () => runEnrolled(env, SESSION) };
}

// The plan's texts, word for word: W12, W10, W9 and W11 with its later-enrollment sentence.
const W12 = "The service refused this step. Don't start a new session until you know the result.";
const W10 = "The details from the service don't match what the new device made. Cancel here, and don't start a new session until "
  + "you know the result.";
const W9 = "Cancel on the other device too, and don't confirm there. Don't start a new session until you know the result.";
const w11 = (host) => `The prompt returned no passkey. Try again, or use a device that has a passkey for ${host}.`;

/** A stand-in for A2 that ends the flow with the failure it is given, so a test reads the failure's text. */
const stopAtFailure = async (failure = null) => { if (failure) throw failure; };
const denied = (kind, call) => (kind === "get" && call === 1 ? Object.assign(new Error("x"), { name: "NotAllowedError" }) : null);

const refused = (promise, key) => assert.rejects(promise, (error) => error instanceof PageError ? error.key === key : key === "mismatch");

/** The page shows W10 for this failure. */
const shows = (promise, text) => assert.rejects(promise, (error) => messageFor(error, fixture.rp_id).line === text);

/** `env.post` fails with `make()` on the `nth` request to `key`, such as "begin:enroll-approve" or "credential:". */
function failAt(env, key, nth, make) {
  const real = env.post;
  let seen = 0;
  env.post = async (path, body) => {
    if (`${path.split("/").pop()}:${body.step ?? ""}` === key && ++seen === nth) throw make();
    return real(path, body);
  };
}
// The requests that W12 covers: `begin`, the first of the two `finish` requests, and the second `credential` read.
const REFUSABLE = [["begin:enroll-approve", 1], ["finish:enroll-approve", 1], ["credential:", 2]];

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

test("a refused second request abandons the enrollment with a plain message after one result call, and sends no third finish", async () => {
  const { run, posts } = await setup({ second: () => { throw new Refused("refused"); } });
  await assert.rejects(run(), (error) => error instanceof PageError && error.key === "abandoned"
    && messageFor(error).line === W12);
  assert.equal(posts.filter((post) => post === "finish:enroll-approve").length, 2);
  assert.equal(posts.filter((post) => post === "result").length, 1);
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

test("the secret and the keys reach no URL, log or storage, on success, on refusal and on a retry", async () => {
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
    let lost = 0; // a lost answer of the second request, then a tap, a check and the same body again
    const retry = () => { if (lost++ === 0) throw new NoAnswer("no answer"); return { result: "done" }; };
    for (const options of [{}, { second: () => { throw new Refused("refused"); } },
      { second: retry, tryAgain: async () => {} }]) {
      const attempt = await setup(options);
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

test("the opened keys are all zero once the new copy is sealed, before the second request is sent", async () => {
  const subtle = globalThis.crypto.subtle;
  const real = subtle.encrypt.bind(subtle);
  const plaintexts = []; // the arrays handed to the AES-GCM seal that hold the keys' length
  let atSecond = null;
  const attempt = await setup({ second: () => {
    atSecond = plaintexts.map((bytes) => bytes.every((byte) => byte === 0));
    return { result: "done" };
  } });
  subtle.encrypt = (params, key, data) => { if (data.length === KEYS.length) plaintexts.push(data); return real(params, key, data); };
  try {
    await attempt.run();
  } finally {
    delete subtle.encrypt;
  }
  assert.deepEqual(atSecond, [true]);
});

test("nothing but the read happens until the administrator confirms the fingerprint (decision 109)", async () => {
  const { run, posts, credentials } = await setup({ confirm: false });
  await shows(run(), W9);
  assert.deepEqual(posts, ["credential"]);
  assert.equal(credentials.calls.get.length, 0);
});

test("a binding that doesn't match the pending credential's key makes no copy and signs nothing (case 34)", async () => {
  const bent = structuredClone(fixture.evidence.ok);
  bent.pk = toB64url(Uint8Array.from(fromHexOf(bent.pk), (value, i) => (i === 0 ? value ^ 1 : value)));
  const { run, posts, credentials } = await setup({ evidence: bent });
  await shows(run(), W10);
  assert.deepEqual(posts, ["credential"]); // no begin, so no enroll-approve message exists
  assert.equal(credentials.calls.get.length, 0);
});

test("a credential with its own key and a valid-looking bind differs in the fingerprint and fails check 3", async () => {
  const own = await makeKey();
  const other = structuredClone(fixture.evidence.ok);
  other.cose_key = toB64url(own.cose);
  other.public_key = toB64url(own.spki.slice(26));
  const attempt = await setup({ evidence: other });
  await shows(attempt.run(), W10); // the administrator confirmed anyway: check 3 refuses
  assert.equal(attempt.shown.length, 1);
  assert.notEqual(attempt.shown[0], fixture.fingerprint);
  assert.deepEqual(attempt.posts, ["credential"]);
  assert.equal(attempt.credentials.calls.get.length, 0);
});

test("a value that changes between the first fetch and the last is refused (decision 109)", async () => {
  const changed = structuredClone(fixture.evidence.ok);
  changed.session = "AAECAwQFBgcICQoLDA0ODg";
  const { run, credentials } = await setup({ again: changed });
  await shows(run(), W10);
  assert.equal(credentials.calls.get.length, 1);
});

test("an assertion with no PRF output ends the flow (case 35 on the enrolled side)", async () => {
  const { run } = await setup({ prf: false });
  await refused(run(), "missingOutput");
});

const A3_WARNING = "Add a passkey that lives in another account. Keep at least two passkeys, so a lost device "
  + "or account doesn't lock you out.";
const A3_DETAIL = "The number of passkeys per account is what you reported. This page doesn't verify it.";

test("the warning shows unless two explicitly claimed groups exist, with an icon and a word (case 42)", () => {
  for (const groups of [null, [], ["a"], ["a", "a"]]) {
    const warning = secondPasskeyWarning(groups);
    assert.equal(warning.word, "Recommended");
    assert.ok(warning.icon.length > 0);
    assert.equal(warning.text, A3_WARNING);
    assert.equal(warning.detail, A3_DETAIL);
  }
  assert.equal(secondPasskeyWarning(["a", "b"]), null);
  assert.equal(secondPasskeyWarning(["a", "b", "c"]), null);
  assert.equal(TEXT.warning, A3_WARNING);
  assert.equal(TEXT.warningDetail, A3_DETAIL);
});

function fromHexOf(b64) {
  return Uint8Array.from(Buffer.from(b64, "base64url"));
}

// ---- the plan's page texts (W9 to W12) ----

test("a refusal of begin, of the first finish or of the second credential read shows W12", async () => {
  for (const [key, nth] of REFUSABLE) {
    const { env, run } = await setup();
    failAt(env, key, nth, () => new Refused("refused"));
    await shows(run(), W12);
  }
});

test("a lost answer on the approving device shows the lost-answer text, at each request", async () => {
  for (const [key, nth] of REFUSABLE) {
    const { env, run } = await setup();
    failAt(env, key, nth, () => new NoAnswer("no answer"));
    await assert.rejects(run(), (error) => error instanceof NoAnswer && messageFor(error, fixture.rp_id).line === TEXT.noAnswer);
  }
});

test("a lost answer on the second finish shows the lost-answer text, not the refused text", async () => {
  const { run } = await setup({ second: () => { throw new NoAnswer("no answer"); } });
  await assert.rejects(run(), (error) => messageFor(error, fixture.rp_id).line === TEXT.noAnswer);
});

test("a binding check that throws on the approving device shows W10, wherever it throws", async () => {
  const broken = structuredClone(fixture.evidence.ok);
  delete broken.bind; // the first read throws
  await shows((await setup({ evidence: broken })).run(), W10);
  const tampered = await setup();
  const real = tampered.env.post;
  tampered.env.post = async (path, body) => {
    const answer = await real(path, body);
    return body.step === "enroll-approve" && !("response" in body) ? { ...answer, challenge: toB64url(new Uint8Array(32)) } : answer;
  };
  await shows(tampered.run(), W10); // the device check of the enroll-approve message
  const changed = structuredClone(fixture.evidence.ok);
  delete changed.bind;
  await shows((await setup({ again: changed })).run(), W10); // the second read
});

for (const [name, now] of [["within a second", () => 0], ["after a second", (() => { let t = 0; return () => (t += 1500); })()]]) {
  test(`no passkey at the approving device's prompt ${name} shows W11 with the later-enrollment sentence`, async () => {
    const { env, run } = await setup();
    env.now = now;
    env.credentials = fakeCredentials({ origin: fixture.origin, rpId: fixture.rp_id, credentialId: APPROVER,
      key: await makeKey(), assertionPrf: true,
      failWith: () => Object.assign(new Error("x"), { name: "NotAllowedError" }) });
    env.approve = stopAtFailure; // the page's A2 shows the failure's text and waits for a tap
    await shows(run(), w11(fixture.rp_id));
  });
}

test("a failed assertion on the approving device keeps its own text", async () => {
  const { env, run } = await setup();
  env.credentials = fakeCredentials({ origin: fixture.origin, rpId: fixture.rp_id, credentialId: APPROVER,
    key: await makeKey(), assertionPrf: true, failWith: () => new Error("boom") });
  env.approve = stopAtFailure;
  await shows(run(), TEXT.failed);
});

// ---- A2: the tap on "Approve" comes before the prompt (decision 126, case 69) ----

test("A2 waits for a tap after the match: only the read is sent and no prompt is asked before it", async () => {
  const { run, taps, credentials } = await setup();
  await run();
  assert.equal(taps.length, 1);
  assert.equal(taps[0].failure, null);
  assert.equal(taps[0].posts, 1); // the credential read alone
  assert.equal(credentials.calls.get.length, 1); // the prompt came after the tap, once
});

test("a failed approving prompt shows its text, and the next tap asks again with the same challenge and no second begin", async () => {
  for (const [name, failWith, key] of [
    ["no passkey", denied, "approveNoPasskey"],
    ["a failed call", (kind, call) => (kind === "get" && call === 1 ? new Error("boom") : null), "failed"],
  ]) {
    const { run, taps, posts, credentials } = await setup({ failWith });
    await run();
    assert.deepEqual(taps.map((tap) => tap.failure?.key ?? null), [null, key], name);
    assert.equal(posts.filter((post) => post === "begin:enroll-approve").length, 1, name);
    assert.equal(taps[1].posts, 2, name); // the read and the one begin: nothing more was sent before the second tap
    const [first, again] = credentials.calls.get;
    assert.deepEqual(new Uint8Array(again.challenge), new Uint8Array(first.challenge), name);
    assert.equal(posts.at(-1), "finish:enroll-approve", name);
  }
});

test("a failure that isn't a failed prompt ends the flow at A2: no second tap is asked for", async () => {
  const refusedBegin = await setup();
  failAt(refusedBegin.env, "begin:enroll-approve", 1, () => new Refused("refused"));
  await shows(refusedBegin.run(), W12);
  assert.equal(refusedBegin.taps.length, 1);
  const noOutput = await setup({ prf: false });
  await refused(noOutput.run(), "missingOutput");
  assert.equal(noOutput.taps.length, 1);
  assert.equal(noOutput.credentials.calls.get.length, 1);
});
