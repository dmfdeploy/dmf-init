// The page's one way to talk to the service: `POST` a JSON body to the page's own origin.
//
// The service answers every refusal with the same `404`, so the page can't tell an expired link
// from a stale registry version. Any status other than `200`, and any network failure, becomes
// one `Refused` error, and the page shows one message for it. A network failure is the subclass
// `NoAnswer`, for the view that must tell a lost answer from a refusal. A failure while reading
// the body of a `200` answer is a `NoAnswer` too. A body that is read whole and doesn't parse is
// neither: `JSON.parse`'s own error. Secrets only ever go in the body: no URL carries them, and
// the request sends no referrer and no cookie.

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
    let text;
    try {
      text = await response.text();
    } catch {
      throw new NoAnswer("no answer");
    }
    return JSON.parse(text);
  };
}
