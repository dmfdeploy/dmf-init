// The page's one request function: where a request goes, what it sends along, and how every
// failure becomes the same refusal. No secret may be in a URL, a referrer or a cookie.

import assert from "node:assert/strict";
import test from "node:test";

import { Refused, createApi } from "../../src/dmf_init/approval/page/api.js";

test("a request goes to the exact path with the body only, and sends no referrer or cookie", async () => {
  const seen = [];
  const post = createApi(async (url, options) => {
    seen.push({ url, options });
    return { status: 200, json: async () => ({ ok: true }) };
  });
  assert.deepEqual(await post("/v1/enroll/begin", { session: "S", code: "C" }), { ok: true });
  assert.equal(seen[0].url, "/v1/enroll/begin");
  assert.equal(seen[0].options.method, "POST");
  assert.equal(seen[0].options.referrerPolicy, "no-referrer");
  assert.equal(seen[0].options.credentials, "omit");
  assert.equal(seen[0].options.cache, "no-store");
  assert.equal(JSON.parse(seen[0].options.body).code, "C");
});

test("any status but 200, and a network failure, are one refusal", async () => {
  for (const status of [400, 404, 409, 500]) {
    await assert.rejects(createApi(async () => ({ status }))("/v1/x", {}), Refused);
  }
  await assert.rejects(createApi(async () => { throw new TypeError("offline"); })("/v1/x", {}), Refused);
});
