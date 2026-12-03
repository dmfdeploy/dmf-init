// The name of a new passkey (decisions 114, 142 and 143; cases 53 and 77).
//
// The page proposes a name from `navigator.userAgent` and the device's clock, and the person may change it. The rule is
// the service's own (`check_label` in the service's enrollment module): 1 to 40 characters from
// the plain set below, the first an ASCII letter or digit. The service's refusal is the check
// that counts; the page checks first so a wrong name stops before any call.

import { TEXT } from "./text.js";
import { PageError } from "./webauthn.js";

const PLAIN = /^[A-Za-z0-9][A-Za-z0-9 ,'.-]{0,39}$/;

// The first match wins, so a more specific word comes before the one its text also contains.
const DEVICES = [
  ["iPad", /iPad/], ["iPhone", /iPhone/], ["Android", /Android/],
  ["Windows", /Windows/], ["Mac", /Macintosh|Mac OS X/], ["Linux", /Linux/],
];
const BROWSERS = [
  ["Edge", /Edg\/|EdgA\/|EdgiOS\//], ["Samsung Internet", /SamsungBrowser\//],
  ["Firefox", /Firefox\/|FxiOS\//], ["Chrome", /Chrome\/|CriOS\//], ["Safari", /Safari\//],
];

const wordFor = (table, agent) => table.find(([, pattern]) => pattern.test(agent))?.[0];

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** The day, the short English month and the 24-hour time of `date` in its local time: "2 Dec 21.45". */
export function dayAndTime(date) {
  const two = (n) => String(n).padStart(2, "0");
  return `${date.getDate()} ${MONTHS[date.getMonth()]} ${two(date.getHours())}.${two(date.getMinutes())}`;
}

/** "<device>, <browser>, <day and time>" from a user agent and a `Date`; "This device" when either can't be read (decision 147 item 6). */
export function proposeLabel(userAgent, date) {
  const agent = typeof userAgent === "string" ? userAgent : "";
  const device = wordFor(DEVICES, agent);
  const browser = wordFor(BROWSERS, agent);
  return `${device && browser ? `${device}, ${browser}` : TEXT.defaultLabelFallback}, ${dayAndTime(date)}`;
}

/** The label with its surrounding ASCII spaces (U+0020) trimmed, or a `PageError` when it breaks the rule. */
export function checkLabel(value) {
  // Not `trim()`: that also removes tabs, line ends and no-break spaces, which the rule refuses.
  const label = typeof value === "string" ? value.replace(/^ +| +$/g, "") : "";
  if (!PLAIN.test(label)) throw new PageError("label");
  return label;
}
