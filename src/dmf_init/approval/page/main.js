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
import { proposeLabel } from "./label.js";
import { runNewDevice } from "./newdevice.js";
import { TEXT, nameLine, secondPasskeyText } from "./text.js";
import { secondPasskeyWarning } from "./warning.js";
import { PageError } from "./webauthn.js";

/** The session ID of a link fragment, or null. */
export function readLink(fragment) {
  const id = fragment.replace(/^#/, "");
  return /^[A-Za-z0-9_-]{22}$/.test(id) ? id : null;
}

/**
 * The message for any error. A refusal from the service is one message for every cause. `host`
 * is the page's own host name, which W17 names.
 */
export function messageFor(error, host = "") {
  if (error instanceof Refused) return TEXT.link;
  if (error instanceof PageError) return error.key === "secondPasskey" ? secondPasskeyText(host) : TEXT[error.key];
  return TEXT.mismatch; // a check on the service's values failed: no WebAuthn call was involved
}

function element(doc, tag, text, attributes = {}) {
  const node = doc.createElement(tag);
  node.textContent = text;
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

/**
 * Show the page for one session. `flows` holds the two roles, so a test can stand in for them.
 * `isCurrent` turns false when a newer link replaced this session, and then nothing more is drawn.
 */
export function start(doc, win, session, flows = { runNewDevice, runEnrolled }, isCurrent = () => true) {
  const root = doc.getElementById("app");
  const status = element(doc, "p", "", { role: "status" });
  const show = (text) => { if (isCurrent()) status.textContent = text; };
  // The old session's flow sends nothing more: once a newer link replaced this session, each
  // request and each browser call throws before it starts, and again when a browser call returns.
  const replaced = () => new Error("this session was replaced by a newer link");
  const live = () => { if (!isCurrent()) throw replaced(); };
  const post = createApi(win.fetch.bind(win));
  const guard = (name) => async (...args) => {
    live();
    const result = await win.navigator.credentials[name](...args);
    live();
    return result;
  };
  const env = {
    post: async (path, body) => { live(); return post(path, body); },
    credentials: { create: guard("create"), get: guard("get") },
    now: () => win.performance.now(), rpId: win.location.hostname, origin: win.location.origin,
  };
  const warning = (groups) => {
    const found = secondPasskeyWarning(groups);
    return found ? [element(doc, "p", `${found.icon} ${found.word}: ${found.text}`, { class: "warning" })] : [];
  };
  // A flow that ended in success leaves the message, the warning and nothing to press.
  const finish = (groups, ...kept) => { if (isCurrent()) root.replaceChildren(status, ...kept, ...warning(groups)); };
  const run = async (task) => {
    try {
      await task();
    } catch (error) {
      show(messageFor(error, win.location.hostname));
      // W17's screen has no button: the person starts again from the console.
      if (error instanceof PageError && error.key === "secondPasskey" && isCurrent()) root.replaceChildren(status);
    }
  };
  const code = element(doc, "input", "", { id: "code", autocomplete: "off", maxlength: "8" });
  const label = element(doc, "input", "", { id: "label", autocomplete: "off", maxlength: "40" });
  label.value = proposeLabel(win.navigator.userAgent);
  const add = element(doc, "button", "Add a passkey on this device");
  const approve = element(doc, "button", "Approve a new passkey from this device");
  add.addEventListener("click", () => run(async () => {
    const sent = code.value.trim().toUpperCase();
    code.value = "";
    show("Waiting for the passkey prompt.");
    const text = await flows.runNewDevice(env, session, sent, label.value);
    show("Compare this fingerprint with the one on the other screen. If they differ, cancel.");
    finish(null, element(doc, "p", text, { id: "fingerprint" }));
  }));
  approve.addEventListener("click", () => run(async () => {
    env.confirm = (text) => new Promise((resolve, reject) => {
      live();
      const yes = element(doc, "button", "They match");
      const no = element(doc, "button", "They differ, cancel");
      root.append(element(doc, "p", text, { id: "fingerprint" }), yes, no);
      // A click on a button of a replaced session ends the flow instead of answering it.
      const answer = (value) => () => (isCurrent() ? resolve(value) : reject(replaced()));
      yes.addEventListener("click", answer(true));
      no.addEventListener("click", answer(false));
    });
    const { groups } = await flows.runEnrolled(env, session);
    show(TEXT.enrolled);
    finish(groups);
  }));
  root.replaceChildren(element(doc, "label", "Code from the installer (first passkey only)", { for: "code" }),
    code, element(doc, "label", "Name for this passkey", { for: "label" }), label,
    element(doc, "p", nameLine(win.location.hostname)), add, approve, status);
}

/**
 * Show the page for the link in the address. The address loses its fragment as soon as the
 * page has read it, and a link opened in this tab later changes the fragment without a reload,
 * so the page reads the address again then and starts over for that session.
 */
export function mount(doc, win, flows) {
  let generation = 0;
  const open = () => {
    const session = readLink(win.location.hash);
    win.history.replaceState(null, "", win.location.pathname);
    const mine = ++generation;
    if (session) start(doc, win, session, flows, () => mine === generation);
    else doc.getElementById("app").replaceChildren(TEXT.noLink);
  };
  win.addEventListener("hashchange", () => { if (readLink(win.location.hash)) open(); });
  open();
}

if (typeof document !== "undefined") mount(document, window);
