// The page: reads the session from the link, takes the person through one role, and shows each
// outcome. It keeps nothing in storage, a cookie or the address bar. The session ID comes after
// `#` (a fragment is never sent to a server), and the page removes it from the address bar as
// soon as it has read it. The code goes in one field and only in the body of one call.
//
// Roles: add a passkey on this device (a first enrollment with the installer's code, or a later
// one), and approve a new passkey from an enrolled device. A removal view isn't built: the
// service's `begin remove-approve` needs the credential ID, and no route lists the credentials.

import { Refused, createApi } from "./api.js";
import { runEnrolled } from "./enrolled.js";
import { runNewDevice } from "./newdevice.js";
import { TEXT } from "./text.js";
import { secondPasskeyWarning } from "./warning.js";
import { PageError } from "./webauthn.js";

/** The session ID of a link fragment, or null. */
export function readLink(fragment) {
  const id = fragment.replace(/^#/, "");
  return /^[A-Za-z0-9_-]{22}$/.test(id) ? id : null;
}

/** The message for any error. A refusal from the service is one message for every cause. */
export function messageFor(error) {
  if (error instanceof Refused) return TEXT.link;
  if (error instanceof PageError) return TEXT[error.key];
  return TEXT.mismatch; // a check on the service's values failed: no WebAuthn call was involved
}

function element(doc, tag, text, attributes = {}) {
  const node = doc.createElement(tag);
  node.textContent = text;
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

export function start(doc, win, session) {
  const root = doc.getElementById("app");
  const status = element(doc, "p", "", { role: "status" });
  const show = (text) => { status.textContent = text; };
  const env = {
    post: createApi(win.fetch.bind(win)), credentials: win.navigator.credentials,
    now: () => win.performance.now(), rpId: win.location.hostname, origin: win.location.origin,
  };
  const warn = (groups) => {
    const warning = secondPasskeyWarning(groups);
    if (warning) root.append(element(doc, "p", `${warning.icon} ${warning.word}: ${warning.text}`, { class: "warning" }));
  };
  const run = async (task) => {
    try {
      await task();
    } catch (error) {
      show(messageFor(error));
    }
  };
  const code = element(doc, "input", "", { id: "code", autocomplete: "off", maxlength: "8" });
  const add = element(doc, "button", "Add a passkey on this device");
  const approve = element(doc, "button", "Approve a new passkey from this device");
  add.addEventListener("click", () => run(async () => {
    const sent = code.value.trim().toUpperCase();
    code.value = "";
    show("Waiting for the passkey prompt.");
    const text = await runNewDevice(env, session, sent);
    show("Compare this fingerprint with the one on the other screen. If they differ, cancel.");
    root.append(element(doc, "p", text, { id: "fingerprint" }));
    warn(null);
  }));
  approve.addEventListener("click", () => run(async () => {
    env.confirm = (text) => new Promise((resolve) => {
      const yes = element(doc, "button", "They match");
      const no = element(doc, "button", "They differ, cancel");
      root.append(element(doc, "p", text, { id: "fingerprint" }), yes, no);
      yes.addEventListener("click", () => resolve(true));
      no.addEventListener("click", () => resolve(false));
    });
    const { groups } = await runEnrolled(env, session);
    show(TEXT.enrolled);
    warn(groups);
  }));
  root.append(element(doc, "label", "Code from the installer (first passkey only)", { for: "code" }), code, add, approve, status);
}

if (typeof document !== "undefined") {
  const session = readLink(location.hash);
  history.replaceState(null, "", location.pathname);
  if (session) start(document, window, session);
  else document.getElementById("app").textContent = TEXT.noLink;
}
