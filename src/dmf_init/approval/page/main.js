// The page: reads the session and the screen's name from the link, takes the person through one
// role, and shows each outcome. It keeps nothing in storage, a cookie or the address bar. The
// link's fragment is `#<session ID>` or `#<session ID>.<name>`. The page puts no fragment in
// any request, and removes it from the address bar as soon as it has read it. No call carries
// the name. The code goes in one field and only in the body of the register `begin` request.
//
// Roles: set up the first passkey or add a passkey on this device (the installer's code or not),
// approve a new passkey from an enrolled device, remove a passkey, and unlock the secret store. The removal's first
// `begin remove-approve` lists the enrolled passkeys, and its second names the one to remove.

import { runEnrolled } from "./enrolled.js";
import { messageFor } from "./errortext.js";
import { runNewDevice } from "./newdevice.js";
import { runUnseal } from "./unseal.js";
import { Screens } from "./screens.js";
import { statusSlot } from "./info.js";
import { say } from "./text.js";

export { messageFor };

const NAMES = ["first", "new", "approve", "remove", "unseal"];

/**
 * The session ID and the screen's name of a link fragment, or null when no 22-character session
 * ID comes first. `name` is null when the link has none or has one outside the five names.
 */
export function readLink(fragment) {
  const found = /^#?([A-Za-z0-9_-]{22})(?:\.(.*))?$/s.exec(fragment);
  if (!found) return null;
  return { session: found[1], name: NAMES.includes(found[2]) ? found[2] : null };
}

/**
 * Show the page for one session. `flows` holds the roles, so a test can stand in for them.
 * `isCurrent` turns false when a newer link replaced this session, and then nothing more is drawn.
 */
export function start(doc, win, link, flows = { runNewDevice, runEnrolled, runUnseal }, isCurrent = () => true) {
  const screens = new Screens(doc, win, link, flows, isCurrent);
  screens.open();
  return screens;
}

/**
 * Show the page for the link in the address. The address loses its fragment as soon as the
 * page has read it, and a link opened in this tab later changes the fragment without a reload,
 * so the page reads the address again then and starts over for that session. The replaced
 * session keeps no answer. Returns a function that gives the `Screens` object on show (for tests).
 */
export function mount(doc, win, flows) {
  let generation = 0;
  let shown = null;
  const open = () => {
    const link = readLink(win.location.hash);
    win.history.replaceState(null, "", win.location.pathname);
    const mine = ++generation;
    shown?.drop();
    shown = link ? start(doc, win, link, flows, () => mine === generation) : null;
    if (!link) {
      const slot = statusSlot(doc);
      slot.set(say("noLink"));
      doc.getElementById("app").replaceChildren(slot.node);
    }
  };
  win.addEventListener("hashchange", () => { if (readLink(win.location.hash)) open(); });
  open();
  return () => shown;
}

if (typeof document !== "undefined") mount(document, window);
