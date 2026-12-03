// The new device's page flow (D8): where the PRF output comes from, what the page refuses, the
// fingerprint, and what leaves the page. A scripted service records each request; a fake
// authenticator plays the browser. Case numbers are the build plan's case table.

import assert from "node:assert/strict";
import test from "node:test";

import { messageFor } from "../../src/dmf_init/approval/page/main.js";
import { NoAnswer, Refused } from "../../src/dmf_init/approval/page/api.js";
import { fromB64url, toB64url, toHex, utf8, concat, sha256 } from "../../src/dmf_init/approval/page/bytes.js";
import { deriveSecret, prfSalt } from "../../src/dmf_init/approval/page/hpke.js";
import { runNewDevice } from "../../src/dmf_init/approval/page/newdevice.js";
import { TEXT } from "../../src/dmf_init/approval/page/text.js";
import { PageError, describeFailure } from "../../src/dmf_init/approval/page/webauthn.js";
import { fakeCredentials, makeKey } from "./support/authenticator.mjs";
import { ORIGIN, RP_ID, SESSION, newDeviceService } from "./support/service.mjs";
import { finish } from "./support/stages.mjs";

const CREDENTIAL = Uint8Array.from({ length: 16 }, (_, i) => 0x40 + i);
const hex = (text) => Uint8Array.from(text.match(/../g), (pair) => parseInt(pair, 16));
// The P-256 base point is the public key of the private scalar 1, so G9's vector applies.
const G9_KEY = {
  kty: "EC", crv: "P-256", d: toB64url(hex(`${"00".repeat(31)}01`)),
  x: toB64url(hex("6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296")),
  y: toB64url(hex("4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5")),
};
const CODE = "ABCD2345";
// The plan's W3 (first and later enrollment) and W10, word for word.
const W3_FIRST = "This didn't work, and the page can't tell why. Someone else may have used this code first, or the "
  + "session may have ended. If the installer doesn't show your 16 characters, this page can't tell whether the "
  + "change may still finish. Follow the installer's text, and don't start a new session for the same change while "
  + "its outcome may be unknown.";
const W3_LATER = "This didn't work, and the page can't tell why. Someone else may have started this session first, or "
  + "the session may have ended. If the approving device doesn't show your 16 characters, this page can't tell "
  + "whether the change may still finish. Follow its text, and don't start a new session for the same change while "
  + "its outcome may be unknown.";
const W10 = "The details from the service don't match what the new device made, so this device stopped here. Cancel "
  + "here. This page can't tell whether another screen or device already sent the change, so don't start a new "
  + "session for the same change while its outcome may be unknown.";

async function setup(options = {}, service = {}) {
  const key = await makeKey(G9_KEY);
  const credentials = fakeCredentials({ origin: ORIGIN, rpId: RP_ID, credentialId: CREDENTIAL, key,
    registrationPrf: "output", ...options });
  const stand = newDeviceService(service);
  const env = { post: stand.post, credentials, now: () => 0, rpId: RP_ID, origin: ORIGIN };
  return { env, credentials, posts: stand.posts, start: (code = "", label = "iPad, Chrome") => runNewDevice(env, SESSION, code, label),
    run: async (code = "", label = "iPad, Chrome") => finish(await runNewDevice(env, SESSION, code, label)) };
}

/** An assertion's fields as the page encodes them for a request. */
const encoded = ({ response }) => ({
  signature: toB64url(new Uint8Array(response.signature)),
  authenticatorData: toB64url(new Uint8Array(response.authenticatorData)),
  clientData: toB64url(new Uint8Array(response.clientDataJSON)),
});

const kinds = (posts) => posts.map(({ path, body }) => `${path.split("/").pop()}:${body.step}`);

test("G9's fingerprint comes out of a full run, from this device's own result (case 28)", async () => {
  const { run, credentials } = await setup();
  const made = await run();
  assert.equal(made.fingerprint, "P24O MYH5 FW4E RT4P");
  assert.equal(made.credentialId, toB64url(CREDENTIAL)); // the ID the result call names
  assert.equal(credentials.calls.get.length, 1); // the bind assertion only: the output came with the registration
});

test("a registration with no output asks for exactly one assertion, and never sends it", async () => {
  const { run, credentials, posts } = await setup({ registrationPrf: "enabled" });
  const taken = [];
  const get = credentials.get.bind(credentials);
  credentials.get = async (options) => { const result = await get(options); taken.push(result); return result; };
  await run();
  assert.equal(taken.length, 2);
  assert.equal(credentials.calls.get.length, 2); // the extra one, then bind
  assert.deepEqual(kinds(posts), ["begin:register", "finish:register", "begin:bind", "finish:bind"]);
  // `taken` holds the assertions the page actually took, in order: the extra one, then bind's.
  const [extra, bind] = taken;
  const sent = JSON.stringify(posts);
  // The fake's authenticator data is the same bytes for every assertion, so bind legitimately
  // sends it. The signature and the client data (the challenge) differ, and those must not leave.
  const own = encoded(extra);
  const bound = encoded(bind);
  const unique = Object.keys(own).filter((name) => own[name] !== bound[name]);
  assert.deepEqual(unique.sort(), ["clientData", "signature"]);
  for (const name of unique) assert.ok(!sent.includes(own[name]), `the extra assertion's ${name} was sent`);
  for (const [name, value] of Object.entries(encoded(bind))) {
    assert.ok(sent.includes(value), `the bind assertion's ${name} wasn't sent`); // the check can fail both ways
  }
});

test("with no output at all the pending credential is discarded and no bind is begun (case 35)", async () => {
  const { run, posts } = await setup({ registrationPrf: "enabled", assertionPrf: false });
  await assert.rejects(run(), (error) => error instanceof PageError && error.key === "missingOutput");
  assert.deepEqual(kinds(posts), ["begin:register", "finish:register"]);
  assert.match(TEXT.missingOutput, /stopped before enrolling it/);
});

test("a result without platform, or with no attachment, is discarded and finish isn't called (case 36)", async () => {
  for (const attachment of ["cross-platform", null]) {
    const { run, posts } = await setup({ attachment });
    await assert.rejects(run(), (error) => error.key === "attachment");
    assert.deepEqual(kinds(posts), ["begin:register"]);
  }
});

test("a result with an algorithm other than ES256 or with no PRF feature gets a plain message at enrollment", async () => {
  const wrong = await setup({ algorithm: -257 });
  await assert.rejects(wrong.run(), (error) => error.key === "algorithm");
  const noPrf = await setup({ registrationPrf: "none" });
  await assert.rejects(noPrf.run(), (error) => error.key === "noPrf");
  assert.deepEqual(kinds(noPrf.posts), ["begin:register"]);
});

test("a fast NotAllowedError shows W8's words, never a bare error name", async () => {
  const quick = Object.assign(new Error("x"), { name: "NotAllowedError" });
  assert.equal(describeFailure(quick, 20), "noPrompt");
  assert.equal(describeFailure(quick, 30000), "cancelled");
  assert.equal(describeFailure(new Error("boom"), 5), "failed");
  const w8 = "If nothing happened, close the browser completely, open the link again and tap 'Make passkey' once more.";
  assert.equal(TEXT.noPrompt, w8);
  assert.equal(TEXT.cancelled, "If you cancelled the passkey prompt or it timed out, try again when you are ready.");
  assert.equal(TEXT.noPrf, "This device can't use a passkey to protect the recovery keys. Try another device or browser.");
  for (const text of Object.values(TEXT)) assert.ok(!/showed no passkey prompt/.test(text));
  const { run } = await setup({ failWith: (kind) => (kind === "create" ? quick : null) });
  await assert.rejects(run(), (error) => messageFor(error) === TEXT.noPrompt);
  for (const text of Object.values(TEXT)) assert.ok(!/NotAllowedError|SecurityError/.test(text));
});

test("a refusal of either register request shows W3, for a first and for a later enrollment (cases 30, 31)", async () => {
  for (const key of ["/v1/enroll/begin:register", "/v1/enroll/finish:register"]) {
    const { run, posts } = await setup({}, { refuse: (called) => called === key });
    await assert.rejects(run(), (error) => error instanceof Refused && !(error instanceof NoAnswer)
      && messageFor(error, RP_ID, true) === W3_FIRST && messageFor(error, RP_ID, false) === W3_LATER, key);
    assert.ok(kinds(posts).length <= 2, key); // no bind
  }
});

test("a network failure at a register request keeps the link text", async () => {
  for (const key of ["/v1/enroll/begin:register", "/v1/enroll/finish:register", "/v1/enroll/begin:bind"]) {
    const { env, run } = await setup();
    const real = env.post;
    env.post = async (path, body) => {
      if (`${path}:${body.step}` === key) throw new NoAnswer("no answer");
      return real(path, body);
    };
    await assert.rejects(run(), (error) => error instanceof NoAnswer && messageFor(error, RP_ID, true) === TEXT.link, key);
  }
});

test("pin: a refusal at the bind step still shows the link text (rows 7, 9)", async () => {
  for (const key of ["/v1/enroll/begin:bind", "/v1/enroll/finish:bind"]) {
    const { run } = await setup({}, { refuse: (called) => called === key });
    await assert.rejects(run(), (error) => messageFor(error, RP_ID, true) === TEXT.link
      && messageFor(error, RP_ID, false) === TEXT.link, key);
  }
});

test("the device check of the bind message shows W10 for a substituted recipient, challenge or session (G3)", async () => {
  const swaps = {
    recipient: (answer) => ({ ...answer, message: { ...answer.message, recipient: "A".repeat(43) } }),
    challenge: (answer) => ({ ...answer, challenge: toB64url(new Uint8Array(32)) }),
    session: (answer) => ({ ...answer, message: { ...answer.message, session: "AAECAwQFBgcICQoLDA0ODg" } }),
  };
  for (const [name, tamper] of Object.entries(swaps)) {
    const { run, credentials, posts } = await setup({}, { tamper });
    await assert.rejects(run(), (error) => messageFor(error) === W10, name);
    assert.equal(credentials.calls.get.length, 0, name); // no WebAuthn call for bind
    assert.ok(!kinds(posts).includes("finish:bind"), name);
  }
});

test("pin: a register offer that fails the page's check still shows the mismatch text", async () => {
  const swap = { register: (_body, offered) => ({ ...offered, challenge: toB64url(new Uint8Array(32)) }) };
  const { run, credentials } = await setup({}, swap);
  await assert.rejects(run(), (error) => messageFor(error) === TEXT.mismatch);
  assert.equal(credentials.calls.create.length, 0);
});

test("pin: no passkey at the new device's own bind prompt keeps W8's words", async () => {
  const quick = Object.assign(new Error("x"), { name: "NotAllowedError" });
  const { run } = await setup({ failWith: (kind) => (kind === "get" ? quick : null) });
  await assert.rejects(run(), (error) => messageFor(error, RP_ID) === "If nothing happened, close the browser "
    + "completely, open the link again and tap 'Make passkey' once more.");
});

test("no secret leaves the page: not in a URL, and only the code in the one register body (G9, row 37)", async () => {
  const { run, posts } = await setup({ registrationPrf: "enabled" });
  await run(CODE);
  const prf = await sha256(concat(utf8("prf"), CREDENTIAL, await prfSalt()));
  const secrets = [prf, await deriveSecret(prf)].flatMap((bytes) => [toHex(bytes), toB64url(bytes)]);
  const everything = JSON.stringify(posts);
  for (const secret of secrets) assert.ok(!everything.includes(secret));
  assert.ok(posts.every(({ path }) => path.startsWith("/v1/enroll/") && !path.includes(SESSION) && !path.includes(CODE)));
  assert.equal(posts.filter(({ body }) => JSON.stringify(body).includes(CODE)).length, 1);
  assert.equal(posts.find(({ body }) => body.code).body.step, "register");
  assert.ok(posts.every(({ body }) => body.session === SESSION));
  assert.ok(fromB64url(posts[0].body.session).length === 16);
});
