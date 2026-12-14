// The unlock flow of the page: what it sends and in what order, one text for each word the service
// answers, and one for each failure path. A scripted service records each request, and a fake
// authenticator plays the browser.

import assert from "node:assert/strict";
import test from "node:test";

import { NoAnswer, Refused } from "../../src/dmf_init/approval/page/api.js";
import { concat, fromB64url, sha256, toB64url, utf8 } from "../../src/dmf_init/approval/page/bytes.js";
import { deriveKeyPair, prfSalt, sealCopy } from "../../src/dmf_init/approval/page/hpke.js";
import { messageFor, mount } from "../../src/dmf_init/approval/page/main.js";
import { plainDigest } from "../../src/dmf_init/approval/page/message.js";
import { TEXT, say } from "../../src/dmf_init/approval/page/text.js";
import { ANSWER_TEXT, runUnseal } from "../../src/dmf_init/approval/page/unseal.js";
import { PageError } from "../../src/dmf_init/approval/page/webauthn.js";
import { fakeCredentials, makeKey } from "./support/authenticator.mjs";
import { fakePage } from "./support/dom.mjs";
import { ORIGIN, RP_ID, SESSION, offer } from "./support/service.mjs";
import { until } from "./support/wait.mjs";

const PASSKEY = Uint8Array.from({ length: 16 }, (_, i) => 0x70 + i);
const PACKAGE = Uint8Array.from({ length: 80 }, (_, i) => i + 1); // stands in for the package that the copy holds
const RECIPIENT = toB64url(Uint8Array.from({ length: 32 }, (_, i) => 9 * i));

/** `answer(body)` answers the submit, `begin(offered)` changes the offer, and `finish` the release answer. */
async function setup({ answer = () => ({ result: "unsealed" }), begin = (offered) => offered, finish, prf = true,
  failWith, approve = async () => {} } = {}) {
  const posts = [];
  const salt = await prfSalt();
  const copy = toB64url(await sealCopy((await deriveKeyPair(await sha256(concat(utf8("prf"), PASSKEY, salt)))).pk, PASSKEY, PACKAGE));
  const post = async (path, body) => {
    posts.push({ path: path.split("/").pop(), body: structuredClone(body) });
    if (path.endsWith("/begin")) {
      const offered = await offer("unseal", { digest: await plainDigest("unseal"), recipient: RECIPIENT });
      return begin({ ...offered, options: [toB64url(PASSKEY)] });
    }
    if (path.endsWith("/finish")) return finish ? finish() : { copy };
    return answer(body);
  };
  const credentials = fakeCredentials({ origin: ORIGIN, rpId: RP_ID, credentialId: PASSKEY, key: await makeKey(),
    assertionPrf: prf, failWith });
  const env = { post, credentials, now: () => 0, rpId: RP_ID, approve };
  return { env, posts, credentials, run: () => runUnseal(env, SESSION) };
}

const stops = (promise, key) => assert.rejects(promise, (error) => error instanceof PageError && error.key === key);

test("the flow begins, signs, releases the copy and submits the package it holds, and nothing else", async () => {
  const { run, posts } = await setup();
  assert.equal(await run(), "unsealed");
  assert.deepEqual(posts.map((p) => p.path), ["begin", "finish", "submit"]);
  assert.deepEqual(posts[0].body, { session: SESSION });
  assert.deepEqual(Object.keys(posts[1].body).sort(), ["response", "session"]);
  assert.deepEqual(posts[2].body, { session: SESSION, package: toB64url(PACKAGE) });
});

test("each answer word gives its own text, and the table holds all five", async () => {
  assert.deepEqual(Object.keys(ANSWER_TEXT).sort(), ["already-unsealed", "refused", "sealed", "unknown", "unsealed"]);
  const lines = new Set();
  for (const [word, key] of Object.entries(ANSWER_TEXT)) {
    const { run } = await setup({ answer: () => ({ result: word }) });
    assert.equal(await run(), word);
    lines.add(say(key).line);
  }
  assert.equal(lines.size, 5);
});

test("an answer that isn't exactly one known word is a mismatch", async () => {
  for (const answer of [{ result: "done" }, { result: "unsealed", extra: 1 }, {}, [], null, "unsealed", { result: 1 }, { result: ["unsealed"] }]) {
    const { run } = await setup({ answer: () => answer });
    await stops(run(), "mismatch");
  }
});

test("a release answer with no copy is a mismatch, and nothing is submitted", async () => {
  const { run, posts } = await setup({ finish: () => ({}) });
  await stops(run(), "mismatch");
  assert.deepEqual(posts.map((p) => p.path), ["begin", "finish"]);
});

test("an offer that doesn't fit the page's own checks stops the flow before any prompt", async () => {
  const wrong = [
    (o) => ({ ...o, message: { ...o.message, purpose: "enroll-approve", entry: "enroll-approve" } }),
    (o) => ({ ...o, message: { ...o.message, request_digest: "0".repeat(64) } }),
    (o) => ({ ...o, message: { ...o.message, session: "AAAAAAAAAAAAAAAAAAAAAA" } }),
    (o) => ({ ...o, challenge: toB64url(new Uint8Array(32)) }),
  ];
  for (const begin of wrong) {
    const { run, credentials, posts } = await setup({ begin });
    await stops(run(), "binding");
    assert.equal(credentials.calls.get.length, 0);
    assert.deepEqual(posts.map((p) => p.path), ["begin"]);
  }
});

test("a refusal from the service gets its own text at each step, and a lost answer gets another", async () => {
  for (const step of ["begin", "finish", "submit"]) {
    for (const [error, key] of [[new Refused("refused"), "unsealRefused"], [new NoAnswer("no answer"), "unsealNoAnswer"]]) {
      const { env, posts } = await setup();
      const post = env.post;
      env.post = async (path, body) => { if (path.endsWith(`/${step}`)) throw error; return post(path, body); };
      await stops(runUnseal(env, SESSION), key);
      assert.ok(!posts.some((p) => p.path === "submit") || step === "submit"); // a failed step sends nothing after it
      assert.equal(messageFor(new PageError(key)).line, TEXT[key]);
    }
  }
});

test("an assertion with no PRF output stops the flow before the release", async () => {
  const { run, posts } = await setup({ prf: false });
  await stops(run(), "missingOutput");
  assert.deepEqual(posts.map((p) => p.path), ["begin"]);
});

test("a prompt that fails at once waits for a tap and asks again with the same offer", async () => {
  const failures = [];
  const { run, posts, credentials } = await setup({
    failWith: (kind, call) => (kind === "get" && call === 1 ? Object.assign(new Error("x"), { name: "NotAllowedError" }) : null),
    approve: async (failure) => { failures.push(failure.key); },
  });
  assert.equal(await run(), "unsealed");
  assert.deepEqual(failures, ["noPrompt"]);
  assert.equal(credentials.calls.get.length, 2);
  assert.equal(posts.filter((p) => p.path === "begin").length, 1);
});

// ---- the screen ----

const FIRST = "AAECAwQFBgcICQoLDA0ODw";
const SENTENCE = "The next prompt asks for your fingerprint, face, or PIN to unlock the secret store.";

test("the unseal link shows the sentence and \"Unlock\", and the tap runs the flow and shows the answer's text", async () => {
  const page = fakePage(`#${FIRST}.unseal`);
  const calls = [];
  mount(page.doc, page.win, { runUnseal: async (env, session) => { calls.push(session); return "already-unsealed"; } });
  assert.ok(page.app.textContent.includes(SENTENCE));
  assert.deepEqual(page.buttons().map((b) => b.textContent), ["Unlock"]);
  assert.deepEqual(calls, []); // nothing runs before the tap
  page.press("Unlock");
  await until(() => page.app.textContent.includes(TEXT.alreadyUnsealed), "the answer's text");
  assert.deepEqual(calls, [FIRST]);
  assert.deepEqual(page.buttons(), []);
});

test("a failed prompt keeps the sentence and offers \"Unlock\" again, and a failure ends the screen with its text", async () => {
  const page = fakePage(`#${FIRST}.unseal`);
  let second;
  mount(page.doc, page.win, { runUnseal: async (env) => {
    await env.approve(new PageError("noPrompt"));
    second = true;
    throw new PageError("unsealNoAnswer");
  } });
  page.press("Unlock");
  await until(() => page.app.textContent.includes(TEXT.noPromptConfirm), "the prompt failure's text");
  assert.ok(page.app.textContent.includes(SENTENCE));
  page.press("Unlock");
  await until(() => page.app.textContent.includes(TEXT.unsealNoAnswer), "the lost answer's text");
  assert.ok(second);
  assert.deepEqual(page.buttons(), []);
});
