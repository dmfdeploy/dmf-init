// A scripted stand-in for the approval service's enrollment calls, for the page's tests. It builds
// the messages the way D7 does (twelve fields, G11's digests) and records every request.
// `refuse(key, posts)` makes a call fail as the service's uniform refusal does. `exclude` is the
// excluded list that a later enrollment's register `begin` answers with. `result(call, posts)`
// answers each result call: "done", "not-yet", "refuse", `{ raw }` for any other body, or a
// function that returns a promise of one of those (an answer held until a test lets it go).
// Without it, the answer is "not-yet". `credential(call, posts)` answers each `credential` call the same
// way: "refuse", an evidence object, or a function that returns a promise of one of those.
// `register(body, answer)` returns the answer that a register `begin` gets, given its request body and
// the ordinary offer (`{ label: "in-use" }` stands for the service's answer to a name in use).
// `approve` is the answer of `begin` for `enroll-approve`.
// A removal session: `list(call, posts)` answers the listing (an array of passkeys, "refuse", `{ raw }`
// or a function that returns a promise of one), and a second listing is refused as the service does.
// `choice(call, posts)` may return "refuse" for the choice call, or `{ edit(answer) }` to alter its answer, and `removal(call, posts)` answers each
// `finish` of `remove-approve` with "done", "unknown", "refuse" or `{ raw }` (or a promise of one).

import { Refused } from "../../../src/dmf_init/approval/page/api.js";
import { fromB64url, toB64url } from "../../../src/dmf_init/approval/page/bytes.js";
import { keyDigest } from "../../../src/dmf_init/approval/page/hpke.js";
import { challengeOf, credentialDigest } from "../../../src/dmf_init/approval/page/message.js";

export const RP_ID = "approve.dmf.example.com";
export const ORIGIN = `https://${RP_ID}`;
export const SESSION = "AAECAwQFBgcICQoLDA0ODw";
// A stand-in credential ID, built from 16 fixed bytes.
export const CREDENTIAL_ID = toB64url(Uint8Array.from({ length: 16 }, (_, i) => 64 + i));
const ZERO = "0".repeat(64);

export async function offer(purpose, details) {
  const fields = {
    v: 1, purpose, session: SESSION, epoch: "EBESExQVFhcYGRobHB0eHw", entry: purpose, policy_sha256: ZERO,
    request_digest: details.digest, rp_id: RP_ID, registry_version: details.version ?? 3,
    recipient: details.recipient ?? "", nonce: "QEFCQ0RFRkdISUpLTE1OTw", expires_at: 1790000000,
  };
  return { message: fields, challenge: toB64url(await challengeOf(fields)) };
}

export const OTHER_ID = toB64url(Uint8Array.from({ length: 16 }, (_, i) => 96 + i));
export const PASSKEYS = [
  { id: CREDENTIAL_ID, label: "Anna's iPad", date: "2026-11-12T09:30:00Z" },
  { id: OTHER_ID, label: "Work laptop", date: "2026-11-20T18:05:00Z" },
];

export function newDeviceService({ refuse, tamper, exclude, register, result, credential, approve, list, choice, removal } = {}) {
  const posts = [];
  let credentialCalls = 0;
  let credentialId;
  let resultCalls = 0;
  const answerResult = async (body) => {
    resultCalls += 1;
    let answer = await (result ?? (() => "not-yet"))(resultCalls, posts);
    if (typeof answer === "function") answer = await answer();
    if (answer === "refuse") throw new Refused("refused");
    if (answer !== null && typeof answer === "object" && "raw" in answer) return answer.raw;
    return { result: answer };
  };
  const answerCredential = async () => {
    credentialCalls += 1;
    let answer = await (credential ?? (() => "refuse"))(credentialCalls, posts);
    if (typeof answer === "function") answer = await answer();
    if (answer === "refuse") throw new Refused("refused");
    return structuredClone(answer);
  };
  let removalCalls = 0;
  let listings = 0;
  const settled = async (make, call) => {
    let answer = await make(call, posts);
    if (typeof answer === "function") answer = await answer();
    return answer;
  };
  const answerRemoval = async () => {
    removalCalls += 1;
    const answer = await settled(removal ?? (() => "done"), removalCalls);
    if (answer === "refuse") throw new Refused("refused");
    if (answer !== null && typeof answer === "object" && "raw" in answer) return answer.raw;
    return answer === "done" ? { result: "done", registry_version: 4 } : { result: answer };
  };
  const answerListing = async () => {
    listings += 1;
    if (listings > 1) throw new Refused("listed already"); // the service lists once
    const answer = await settled(list ?? (() => PASSKEYS), listings);
    if (answer === "refuse") throw new Refused("refused");
    if (answer !== null && typeof answer === "object" && "raw" in answer) return answer.raw;
    return { passkeys: structuredClone(answer) };
  };
  let choiceCalls = 0;
  const answerChoice = async (body) => {
    choiceCalls += 1;
    const wish = await settled(choice ?? (() => "ok"), choiceCalls);
    if (wish === "refuse") throw new Refused("refused");
    const offered = await offer("remove-approve", {
      digest: await credentialDigest("remove-approve", fromB64url(body.credential)), version: 3, recipient: "" });
    const answer = { ...offered, options: [CREDENTIAL_ID, OTHER_ID].sort() };
    return typeof wish?.edit === "function" ? wish.edit(answer) : answer; // a test may alter the answer
  };
  const post = async (path, body) => {
    posts.push({ path, body: structuredClone(body) });
    const key = `${path}:${body.step ?? ""}`;
    if (refuse?.(key, posts)) throw new Refused("refused");
    switch (key) {
      case "/v1/enroll/begin:register": {
        const answer = await offer("register", { digest: await registerDigest(), version: 3 });
        const offered = exclude === undefined ? answer : { ...answer, exclude }; // a later enrollment lists IDs
        return register ? register(structuredClone(body), offered) : offered;
      }
      case "/v1/enroll/finish:register":
        credentialId = fromB64url(body.response.raw_id);
        return { result: "registered" };
      case "/v1/enroll/begin:bind": {
        const answer = await offer("bind", {
          digest: await credentialDigest("bind", credentialId), version: 3,
          recipient: await keyDigest(fromB64url(body.pk)),
        });
        return tamper ? tamper(answer) : answer;
      }
      case "/v1/enroll/finish:bind": return { result: "bound" };
      case "/v1/enroll/result:": return answerResult(body);
      case "/v1/enroll/credential:": return answerCredential();
      case "/v1/enroll/begin:enroll-approve": return structuredClone(approve);
      case "/v1/enroll/begin:remove-approve": return body.credential === undefined ? answerListing() : answerChoice(body);
      case "/v1/enroll/finish:remove-approve": return answerRemoval();
      default: throw new Error(`unexpected call ${key}`);
    }
  };
  return { post, posts };
}

// G11's request digest of `register`, a literal of the plan.
const registerDigest = async () => "4f2140ee499ca9b03d7d7914cb59524d57682bd09c8dc568780b68b4cdd87f3a";

/**
 * A `fetch` that plays a service's `post`, and records each request's URL, header names and
 * body in `seen`. A `Refused` error becomes the service's uniform `404`.
 */
export function serveFetch(service, seen = []) {
  return async (url, init) => {
    seen.push({ url, headers: init.headers, body: init.body });
    try {
      const answer = await service.post(url, JSON.parse(init.body));
      return { status: 200, text: async () => JSON.stringify(answer), json: async () => answer };
    } catch (error) {
      if (error instanceof Refused) return { status: 404, json: async () => ({}) };
      throw error;
    }
  };
}
