// The page's message encoding and G3's checks, against bytes that dmf-init's Python and the
// test authenticator produced (tests/page_fixture.py), and against literals of the plan.
//
// The message and challenge literals are G11's `bind` and `enroll-approve` vectors. The fixture
// holds the signed `bind` assertions and the evidence exactly as the service presents it.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { checkBinding, rawSignature, readEvidence, sameCredential } from "../../src/dmf_init/approval/page/bindcheck.js";
import { fromB64url, fromHex, toB64url, toHex } from "../../src/dmf_init/approval/page/bytes.js";
import { fingerprint, pointFromCose } from "../../src/dmf_init/approval/page/fingerprint.js";
import { challengeOf, credentialDigest, deviceCheck, encode } from "../../src/dmf_init/approval/page/message.js";

const fixture = JSON.parse(readFileSync(process.env.DMF_SERVICE_FIXTURE));
const BIND_CHALLENGE = "b1dad9a5b19bc72af7002c9bc64c10beda6882f3a405b4dc31f1c1d0ffcdf88c";
const ENROLL_CHALLENGE = "488c3068f2a7021623f8772ff1b43629d9d8b7b20cd858217d5777c323e8524c";
const CREDENTIAL = Uint8Array.from({ length: 16 }, (_, i) => 0x40 + i);
const RECIPIENT = "AVILn9ctxppmqBJLuRJlmcpAw-ZdqBm70cYWWuu8vW8";
const expect = { rpId: fixture.rp_id, origin: fixture.origin, session: fixture.session, currentVersion: 3 };
const evidence = (name = "ok") => readEvidence(structuredClone(fixture.evidence[name]));
const refused = (promise, pattern) => assert.rejects(promise, pattern);

test("the page encodes the plan's bind and enroll-approve messages byte for byte", async () => {
  for (const [name, challenge] of [["bind", BIND_CHALLENGE], ["enroll-approve", ENROLL_CHALLENGE]]) {
    const { fields, bytes } = fixture.messages[name];
    assert.equal(new TextDecoder().decode(encode(fields)), bytes);
    assert.equal(toHex(await challengeOf(fields)), challenge);
  }
});

test("request digests of remove-approve, bind and enroll-approve over the credential 40..4f", async () => {
  assert.equal(await credentialDigest("remove-approve", CREDENTIAL),
    "9363fea39c87c3086c84317aea57de98c8bdb7e67555065307eeb94df4869d9d");
  assert.equal(await credentialDigest("bind", CREDENTIAL),
    "3da40cdeda2a775e166b859feef65a79c29916685a883feb0a367a1d34d4d070");
  assert.equal(await credentialDigest("enroll-approve", CREDENTIAL),
    "a23a920e2853a8a7eadd53034a739856faa443a63070e0d75c0a2595d2f62ff3");
});

test("a message outside the twelve fields or a field's shape is refused", () => {
  const fields = fixture.messages.bind.fields;
  assert.throws(() => encode({ ...fields, extra: 1 }));
  assert.throws(() => encode({ ...fields, v: 2 }));
  assert.throws(() => encode({ ...fields, recipient: "x" }));
  assert.throws(() => encode({ ...fields, registry_version: "3" }));
  assert.throws(() => encode({ ...fields, session: `${fields.session.slice(0, 21)}B` }));
});

const bindExpect = { purpose: "bind", rpId: fixture.rp_id, session: fixture.session, registryVersion: 3,
  credentialId: CREDENTIAL, recipient: RECIPIENT };
const bindChallenge = () => toB64url(fromHex(BIND_CHALLENGE));

test("the device check accepts the service's bind message and challenge", async () => {
  await deviceCheck(fixture.messages.bind.fields, bindChallenge(), bindExpect);
});

test("the device check refuses a substituted challenge or field, and no WebAuthn call follows", async () => {
  const fields = fixture.messages.bind.fields;
  await refused(deviceCheck(fields, toB64url(fromHex(ENROLL_CHALLENGE)), bindExpect), /challenge/);
  const other = `${RECIPIENT.slice(0, 42)}A`;
  const changes = [["recipient", other, /recipient/], ["rp_id", "other.example.com", /rp_id/],
    ["registry_version", 4, /registry_version/], ["session", "AAECAwQFBgcICQoLDA0ODg", /session/],
    ["request_digest", "0".repeat(64), /request_digest/]];
  for (const [name, value, refusal] of changes) {
    await refused(deviceCheck({ ...fields, [name]: value }, bindChallenge(), bindExpect), refusal);
  }
  await refused(deviceCheck(fields, bindChallenge(), { ...bindExpect, purpose: "enroll-approve" }), /purpose/);
});

test("G3's four checks accept the signed bind evidence the service presents", async () => {
  await checkBinding(evidence(), expect);
});

test("a pk that differs by one bit, or another key's digest, is refused (check 1, case 34)", async () => {
  const bent = evidence();
  bent.pk = bent.pk.map((value, i) => (i === 0 ? value ^ 1 : value));
  await refused(checkBinding(bent, expect), /key digest/);
  const short = evidence();
  short.pk = short.pk.subarray(0, 31);
  await refused(checkBinding(short, expect), /key digest/);
});

test("a bind message of another session or credential is refused (check 2)", async () => {
  await refused(checkBinding(evidence(), { ...expect, session: "AAECAwQFBgcICQoLDA0ODg" }), /session/);
  const other = evidence();
  other.credentialId = other.credentialId.map((value, i) => (i === 0 ? value ^ 1 : value));
  await refused(checkBinding(other, expect), /request_digest/);
  const moved = evidence();
  moved.message = { ...moved.message, session: "AAECAwQFBgcICQoLDA0ODg" };
  await refused(checkBinding(moved, expect), /bind message's session/);
});

test("a bind with the user-verified flag clear, another challenge or another signer is refused (check 3)", async () => {
  await refused(checkBinding(evidence("no_uv"), expect), /user-verified/);
  await refused(checkBinding(evidence("wrong_challenge"), expect), /client data/);
  await refused(checkBinding(evidence("other_signer"), expect), /signature/);
});

test("a bind made against another registry version is refused (check 4)", async () => {
  await refused(checkBinding(evidence(), { ...expect, currentVersion: 4 }), /registry version/);
  const stale = evidence();
  stale.version = 4; // the service presents a version that isn't the message's
  await refused(checkBinding(stale, expect), /registry version/);
  await refused(checkBinding(stale, { ...expect, currentVersion: 4 }), /registry version/);
});

test("a COSE key that isn't the public key's point is refused", () => {
  const raw = structuredClone(fixture.evidence.ok);
  raw.public_key = raw.public_key.slice(0, -2) + "AA";
  assert.throws(() => readEvidence(raw));
});

test("the page's fingerprint of the fixture credential is dmf-init's, and another key's is not", async () => {
  const point = pointFromCose(fromB64url(fixture.cose_key));
  assert.equal(await fingerprint(CREDENTIAL, point, fixture.session), fixture.fingerprint);
  const other = point.map((value, i) => (i === 64 ? value ^ 1 : value));
  assert.notEqual(await fingerprint(CREDENTIAL, other, fixture.session), fixture.fingerprint);
});

test("later enrollment: a changed value of the kept credential is refused", async () => {
  const kept = evidence();
  sameCredential(kept, evidence());
  for (const change of [(e) => { e.pk = e.pk.map((v, i) => (i ? v : v ^ 1)); },
    (e) => { e.point = e.point.map((v, i) => (i === 64 ? v ^ 1 : v)); },
    (e) => { e.credentialId = e.credentialId.map((v, i) => (i ? v : v ^ 1)); },
    (e) => { e.signature = e.signature.map((v, i) => (i ? v : v ^ 1)); },
    (e) => { e.version = 4; }]) {
    const again = evidence();
    change(again);
    assert.throws(() => sameCredential(kept, again), /another credential/);
  }
});

test("DER signatures convert to 64 bytes, and malformed ones are refused", () => {
  const short = Uint8Array.from([0x30, 0x06, 2, 1, 1, 2, 1, 2]);
  const raw = rawSignature(short);
  assert.equal(raw.length, 64);
  assert.deepEqual([raw[31], raw[63]], [1, 2]);
  const padded = Uint8Array.from([0x30, 0x07, 2, 2, 0, 0x81, 2, 1, 2]);
  assert.equal(rawSignature(padded)[31], 0x81);
  for (const bad of [[0x30, 0x06, 2, 1, 1, 2, 1], [0x30, 0x07, 2, 1, 1, 2, 1, 2, 9], [0x31, 6, 2, 1, 1, 2, 1, 2],
    [0x30, 0x07, 2, 2, 0, 1, 2, 1, 2]]) {
    assert.throws(() => rawSignature(Uint8Array.from(bad)), /DER/);
  }
});
