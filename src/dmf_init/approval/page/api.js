// The page's one way to talk to the service: `POST` a JSON body to the page's own origin.
//
// The service answers every refusal with the same `404`, so the page can't tell an expired link
// from a stale registry version. Any status other than `200`, and any network failure, becomes
// one `Refused` error, and the page shows one message for it. A network failure is the subclass
// `NoAnswer`, for the view that must tell a lost answer from a refusal. Secrets only ever go in
// the body: no URL carries them, and the request sends no referrer and no cookie.

export class Refused extends Error {}
export class NoAnswer extends Refused {}

export function createApi(fetchFn, base = "") {
  return async function post(path, body) {
    let response;
    try {
      response = await fetchFn(`${base}${path}`, {
        method: "POST", body: JSON.stringify(body), cache: "no-store", credentials: "omit",
        referrerPolicy: "no-referrer", headers: { "Content-Type": "application/json" },
      });
    } catch {
      throw new NoAnswer("no answer");
    }
    if (response.status !== 200) throw new Refused("refused");
    return response.json();
  };
}
