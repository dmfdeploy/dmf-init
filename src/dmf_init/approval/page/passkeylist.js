// The removal's list: what the service's listing answers, read into entries the page can draw.
// An entry keeps its credential ID in memory for the choice call. Nothing here draws or sends.

import { Refused } from "./api.js";
import { fromB64url, toB64url } from "./bytes.js";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export const plain = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const idShape = (value) => typeof value === "string" && /^[A-Za-z0-9_-]+$/.test(value) && toB64url(fromB64url(value)) === value;

/** The day, short month and year of a UTC `%Y-%m-%dT%H:%M:%SZ` string, or "" for any other text. */
export function shortDate(text) {
  const found = /^(\d{4})-(\d{2})-(\d{2})T\d{2}:\d{2}:\d{2}Z$/.exec(typeof text === "string" ? text : "");
  const month = found ? MONTHS[Number(found[2]) - 1] : undefined;
  const day = found ? Number(found[3]) : 0;
  return month && day >= 1 && day <= 31 ? `${day} ${month} ${found[1]}` : "";
}

/** The entries of the listing's answer. Anything else is treated as a refusal, and so is one entry without a label or a date. */
export function readList(answer) {
  const list = plain(answer) && Object.keys(answer).length === 1 ? answer.passkeys : null;
  if (!Array.isArray(list) || list.length === 0) throw new Refused("the listing has no passkeys");
  return list.map((entry) => {
    if (!plain(entry) || !idShape(entry.id)) throw new Refused("an entry is outside its shape");
    const date = shortDate(entry.date);
    if (typeof entry.label !== "string" || entry.label === "" || date === "") throw new Refused("an entry has no label or no date");
    return { id: entry.id, label: entry.label, date };
  });
}
