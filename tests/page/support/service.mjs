// A scripted stand-in for the approval service's enrollment calls, for the page's tests. It builds
// the messages the way D7 does (twelve fields, G11's digests) and records every request.
// `refuse(key, posts)` makes a call fail as the service's uniform refusal does. `exclude` is the
// excluded list that a later enrollment's register `begin` answers with.

import { Refused } from "../../../src/dmf_init/approval/page/api.js";
import { fromB64url, toB64url } from "../../../src/dmf_init/approval/page/bytes.js";
import { keyDigest } from "../../../src/dmf_init/approval/page/hpke.js";
import { challengeOf, credentialDigest } from "../../../src/dmf_init/approval/page/message.js";

export const RP_ID = "approve.dmf.example.com";
export const ORIGIN = `https://${RP_ID}`;
export const SESSION = "AAECAwQFBgcICQoLDA0ODw";
const ZERO = "0".repeat(64);

export async function offer(purpose, details) {
  const fields = {
    v: 1, purpose, session: SESSION, epoch: "EBESExQVFhcYGRobHB0eHw", entry: purpose, policy_sha256: ZERO,
    request_digest: details.digest, rp_id: RP_ID, registry_version: details.version ?? 3,
    recipient: details.recipient ?? "", nonce: "QEFCQ0RFRkdISUpLTE1OTw", expires_at: 1790000000,
  };
  return { message: fields, challenge: toB64url(await challengeOf(fields)) };
}

export function newDeviceService({ refuse, tamper, exclude } = {}) {
  const posts = [];
  let credentialId;
  const post = async (path, body) => {
    posts.push({ path, body: structuredClone(body) });
    const key = `${path}:${body.step ?? ""}`;
    if (refuse?.(key, posts)) throw new Refused("refused");
    switch (key) {
      case "/v1/enroll/begin:register": {
        const answer = await offer("register", { digest: await registerDigest(), version: 3 });
        return exclude === undefined ? answer : { ...answer, exclude }; // a later enrollment lists IDs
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
      default: throw new Error(`unexpected call ${key}`);
    }
  };
  return { post, posts };
}

// G11's request digest of `register`, a literal of the plan.
const registerDigest = async () => "4f2140ee499ca9b03d7d7914cb59524d57682bd09c8dc568780b68b4cdd87f3a";
