// The page's copy format and fingerprint against the plan's literals.
//
// Every expected value is a literal from G3 ("Vectors"), from RFC 9180 appendix A.1, or from
// G9 ("The fingerprint vector"). A second implementation produced each of them. No expected value
// here comes from the code under test.

import assert from "node:assert/strict";
import test from "node:test";

import { fromHex, toHex, utf8 } from "../../src/dmf_init/approval/page/bytes.js";
import { fingerprint, fingerprintInput, pointFromCose, pointFromSpki } from "../../src/dmf_init/approval/page/fingerprint.js";
import * as hpke from "../../src/dmf_init/approval/page/hpke.js";

const range = (from, count) => Uint8Array.from({ length: count }, (_, i) => from + i);
const PRF = range(0, 32);
const CREDENTIAL = range(0x40, 16);
const G3 = {
  salt: "e4b1e6a500302bdea76788106e6de0e29359819782b82a30404b52983f5aaa17",
  sk: "91f7a467df4ef97053ec2a47b6e619f632df9547bb009fd0bcc747909f1b7bd4",
  pk: "b1f1b840de7a3241b02748cf9b05b74dc8c5e8451298738817bd76aa8ebe8c2b",
  digest: "AVILn9ctxppmqBJLuRJlmcpAw-ZdqBm70cYWWuu8vW8",
  aad: "01404142434445464748494a4b4c4d4e4f",
  copy: "01675dd574ed7789310b3d2e7681f3790b466c773b1521fecf36577958371ea52f"
    + "a91ae49d1fe676aba0a2cd6f981e29e1462c20cab01323ca5ddcf6790d75efb452835f4dfd22522648",
};

test("G3 salt is SHA-256 of dmf-copy-prf-v1", async () => {
  assert.equal(toHex(await hpke.prfSalt()), G3.salt);
});

test("G3 private key, public key and digest for the PRF output 00..1f", async () => {
  assert.equal(toHex(await hpke.deriveSecret(PRF)), G3.sk);
  const { pk } = await hpke.deriveKeyPair(PRF);
  assert.equal(toHex(pk), G3.pk);
  assert.equal(await hpke.keyDigest(pk), G3.digest);
});

test("G3 associated data is 0x01 and the credential ID", () => {
  assert.equal(toHex(hpke.copyAad(CREDENTIAL)), G3.aad);
});

test("G3 copy for the ephemeral key 60..7f is the literal, and the key opens it", async () => {
  const pair = await hpke.deriveKeyPair(PRF);
  const copy = await hpke.sealCopy(pair.pk, CREDENTIAL, utf8("dmf-copy-vector-plaintext"), range(0x60, 32));
  assert.equal(toHex(copy), G3.copy);
  assert.equal(new TextDecoder().decode(await hpke.openCopy(pair, CREDENTIAL, fromHex(G3.copy))), "dmf-copy-vector-plaintext");
});

test("RFC 9180 A.1: DeriveKeyPair, Encap and the key schedule", async () => {
  const rfc = {
    ikmR: "6db9df30aa07dd42ee5e8181afdb977e538f5e1fec8a06223f33f7013e525037",
    skRm: "4612c550263fc8ad58375df3f557aac531d26850903e55a9f23f21d8534e8ac8",
    pkRm: "3948cfe0ad1ddb695d780e59077195da6c56506b027329794ab02bca80815c4d",
    ikmE: "7268600d403fce431561aef583ee1613527cff655c1343f29812e66706df3234",
    skEm: "52c4a758a802cd8b936eceea314432798d5baf2d7e9235dc084ab1b9cfa2f736",
    pkEm: "37fda3567bdbd628e88668c3c8d7e97d1d1253b6d4ea6d44c150f741f1bf4431",
    shared: "fe0e18c9f024ce43799ae393c7e8fe8fce9d218875e8227b0187c04e7d2ea1fc",
    info: "4f6465206f6e2061204772656369616e2055726e",
    aes128: "4531685d41d65f03dc48f6b8302c05b0",
    nonce: "56d890e5accaaf011cff4b7d",
  };
  assert.equal(toHex(await hpke.deriveSecret(fromHex(rfc.ikmR))), rfc.skRm);
  assert.equal(toHex(await hpke.deriveSecret(fromHex(rfc.ikmE))), rfc.skEm);
  assert.equal(toHex((await hpke.deriveKeyPair(fromHex(rfc.ikmR))).pk), rfc.pkRm);
  const { enc, shared } = await hpke.encapsulate(fromHex(rfc.skEm), fromHex(rfc.pkRm));
  assert.equal(toHex(enc), rfc.pkEm);
  assert.equal(toHex(shared), rfc.shared);
  const schedule = await hpke.keySchedule(fromHex(rfc.shared), fromHex(rfc.info), { id: 1, keyLength: 16 });
  assert.equal(toHex(schedule.key), rfc.aes128);
  assert.equal(toHex(schedule.nonce), rfc.nonce);
});

test("a PRF output of 31 or 33 bytes is refused", async () => {
  for (const size of [0, 31, 33]) await assert.rejects(hpke.deriveSecret(new Uint8Array(size)));
});

test("an altered copy fails: version, enc, ciphertext, tag, length, other credential ID", async () => {
  const pair = await hpke.deriveKeyPair(PRF);
  const good = fromHex(G3.copy);
  const flip = (at) => Uint8Array.from(good, (value, i) => (i === at ? value ^ 1 : value));
  for (const at of [0, 1, 40, good.length - 1]) await assert.rejects(hpke.openCopy(pair, CREDENTIAL, flip(at)));
  await assert.rejects(hpke.openCopy(pair, CREDENTIAL, good.subarray(0, good.length - 1)));
  await assert.rejects(hpke.openCopy(pair, CREDENTIAL, Uint8Array.from([...good, 0])));
  await assert.rejects(hpke.openCopy(pair, range(0x41, 16), good));
});

test("a version other than 1 and a length outside 50 to 4096 are refused before decryption", async () => {
  const pair = await hpke.deriveKeyPair(PRF);
  for (const bad of [Uint8Array.from([2, ...new Array(60).fill(7)]), new Uint8Array(49).fill(1),
    Uint8Array.from([1, ...new Array(4100).fill(7)])]) {
    await assert.rejects(hpke.openCopy(pair, CREDENTIAL, bad), /another version or length/);
  }
});

test("an all-zero Diffie-Hellman output gives no shared secret, and a low-order key gives no copy", async () => {
  await assert.rejects(hpke.kemSecret(new Uint8Array(32), range(0, 32), range(0, 32)), /all zero/);
  await assert.rejects(hpke.sealCopy(new Uint8Array(32), CREDENTIAL, utf8("x")));
});

test("a plaintext of 4,047 bytes seals to a 4,096-byte copy and opens, and 4,048 bytes is refused", async () => {
  const pair = await hpke.deriveKeyPair(PRF);
  const longest = new Uint8Array(4047).fill(5);
  const copy = await hpke.sealCopy(pair.pk, CREDENTIAL, longest, range(0x60, 32));
  assert.equal(copy.length, 4096);
  assert.deepEqual(await hpke.openCopy(pair, CREDENTIAL, copy), longest);
  await assert.rejects(hpke.sealCopy(pair.pk, CREDENTIAL, new Uint8Array(4048)), /at most 4047 bytes/);
});

// ---- the fingerprint, G9 ----

const X = "6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296";
const Y = "4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5";
const COSE = fromHex(`a5010203262001215820${X}225820${Y}`);
const SPKI = fromHex(`3059301306072a8648ce3d020106082a8648ce3d030107034200 04${X}${Y}`.replace(" ", ""));
const SESSION = "AAECAwQFBgcICQoLDA0ODw";
const INPUT = `0010404142434445464748494a4b4c4d4e4f04${X}${Y}000102030405060708090a0b0c0d0e0f`;

test("G9 input is 99 bytes and the text is P24O MYH5 FW4E RT4P, from the COSE key", async () => {
  const point = pointFromCose(COSE);
  assert.equal(toHex(fingerprintInput(CREDENTIAL, point, SESSION)), INPUT);
  assert.equal(INPUT.length / 2, 99);
  assert.equal(await fingerprint(CREDENTIAL, point, SESSION), "P24O MYH5 FW4E RT4P");
});

test("the SPKI route gives the same 65 bytes and the same text", async () => {
  assert.equal(toHex(pointFromSpki(SPKI)), toHex(pointFromCose(COSE)));
  assert.equal(await fingerprint(CREDENTIAL, pointFromSpki(SPKI), SESSION), "P24O MYH5 FW4E RT4P");
});

test("a rule that differs in any G9 input gives another text", async () => {
  const point = pointFromCose(COSE);
  const base = "P24O MYH5 FW4E RT4P";
  assert.notEqual(await fingerprint(range(0x40, 17), point, SESSION), base);
  assert.notEqual(await fingerprint(CREDENTIAL, point, "AAECAwQFBgcICQoLDA0ODg"), base);
  assert.notEqual(await fingerprint(CREDENTIAL, point.map((v, i) => (i === 64 ? v ^ 1 : v)), SESSION), base);
  assert.throws(() => fingerprintInput(CREDENTIAL, COSE, SESSION));
  assert.throws(() => fingerprintInput(CREDENTIAL, point, `${SESSION}A`));
});

test("only the exact COSE and SPKI forms are read", () => {
  assert.throws(() => pointFromCose(COSE.subarray(0, 76)));
  assert.throws(() => pointFromCose(COSE.map((v, i) => (i === 3 ? 0x27 : v))));
  assert.throws(() => pointFromSpki(SPKI.subarray(0, 90)));
  assert.throws(() => pointFromSpki(SPKI.map((v, i) => (i === 26 ? 3 : v))));
});
