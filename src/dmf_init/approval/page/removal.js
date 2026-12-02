// The removal view: R1 lists the enrolled passkeys, R2 asks to remove the chosen one, and the
// page commits the removal with one assertion by an enrolled passkey (the plan's row D8).
//
// The service lists once, so the page asks once. It keeps each credential ID in memory and puts it
// in no text and no attribute. The page's own clock ends R1 at the 10 minutes. R2 has no clock. A
// session holds one removal: a tap while a call or a prompt is open starts nothing. A flow that a
// newer link replaced sends no request and makes no credential call, because `env` checks it
// before and after each one, and draws nothing, because `Screens.draw` and `show` check it. It
// keeps no answer and no timer either: `drop` clears them when the link is replaced, and each call
// that returns late finds the flow replaced and ends there.

import { NoAnswer, Refused } from "./api.js";
import { fromB64url } from "./bytes.js";
import { prfSalt } from "./hpke.js";
import { deviceCheck } from "./message.js";
import { plain, readList } from "./passkeylist.js";
import { SESSION_MS } from "./result.js";
import { TEXT, noPasskeyText, removeLine } from "./text.js";
import { PageError, assertion } from "./webauthn.js";

const BEGIN = "/v1/enroll/begin";
const FINISH = "/v1/enroll/finish";
const STEP = "remove-approve";
const NO_PASSKEY = ["noPrompt", "cancelled", "failed"]; // W11's keys

export class Removal {
  constructor(screens) {
    this.s = screens;
    this.started = false;
    this.phase = "idle"; // loading, list, choosing, confirm, unknown, ended, done
    this.busy = false; // a call or a prompt is open
    this.clock = null;
    this.begun = null; // the answer of the choice call: message, challenge, options
    this.chosen = null;
    this.response = null; // the assertion, kept in memory only for "Try again" after `unknown`
  }

  /** R1. The listing call goes out once for each `Screens` object. */
  async open() {
    if (this.started) return;
    this.started = true;
    this.phase = "loading";
    const { win, startedAt, status } = this.s;
    this.clock = win.setTimeout(() => this.end(), Math.max(SESSION_MS - (win.performance.now() - startedAt), 0));
    status.textContent = TEXT.removeLoading;
    this.s.draw(status);
    try {
      const entries = readList(await this.s.env.post(BEGIN, { session: this.s.session, step: STEP }));
      if (!this.replaced() && this.phase === "loading") this.list(entries);
    } catch (error) {
      this.failed(error, "loading");
    }
  }

  list(entries) {
    if (entries.length === 1) { this.stop(TEXT.removeLast); return; } // W13: the page offers no entry
    this.phase = "list";
    this.s.status.textContent = "";
    // An entry is drawn as the label and date that it shows. Entries that show the same text are
    // plain text with no control, so that no tap can remove one of them. The others keep a button.
    // A browser draws a run of spaces as one, so the comparison collapses them.
    const line = (label, date) => [label || "No label", date].filter(Boolean).join(", ");
    const shown = entries.map((entry) => line(entry.label, entry.date));
    const read = entries.map((entry) => line(entry.label?.replace(/\s+/g, " ").trim(), entry.date));
    const alike = read.map((text) => read.indexOf(text) !== read.lastIndexOf(text));
    const rows = entries.map((entry, i) => (alike[i] ? this.s.el("p", shown[i]) : this.s.button(shown[i], () => this.choose(entry))));
    const note = alike.includes(true) ? [this.s.el("p", TEXT.removeAlike)] : [];
    this.s.draw(this.s.el("p", TEXT.removeList), ...rows, ...note, this.s.status);
  }

  /** The 10 minutes pass while R1 shows: W2, and nothing more is sent. */
  end() {
    if (!["loading", "list", "choosing"].includes(this.phase)) return;
    this.phase = "ended";
    this.s.show(TEXT.otherEnded);
    this.s.draw(this.s.status);
  }

  /** R2's `begin`, from a tap on an entry. */
  async choose(entry) {
    if (this.phase !== "list") return;
    this.phase = "choosing";
    this.s.show(TEXT.removeLoading);
    try {
      const answer = await this.s.env.post(BEGIN, { session: this.s.session, step: STEP, credential: entry.id });
      if (this.replaced() || this.phase !== "choosing") return;
      if (!plain(answer) || !plain(answer.message) || typeof answer.challenge !== "string" || !Array.isArray(answer.options)) {
        throw new Refused("the choice has no message");
      }
      this.begun = answer;
      this.chosen = entry;
      this.confirm();
    } catch (error) {
      this.failed(error, "choosing");
    }
  }

  /** R2. It has no clock, so R1's timer stops here. */
  confirm() {
    this.s.win.clearTimeout(this.clock);
    this.phase = "confirm";
    const { label, date } = this.chosen;
    const subject = [label || "the passkey with no label", date && `added ${date}`].filter(Boolean).join(", ");
    this.s.status.textContent = "";
    this.s.draw(this.s.el("p", removeLine(subject)), this.s.button("Remove", () => this.remove()), this.s.status);
  }

  /** The tap on "Remove": the message check, one prompt, then the commit. */
  async remove() {
    if (this.phase !== "confirm" || this.busy) return;
    this.busy = true;
    this.s.show(TEXT.removing);
    try {
      const { env, session, win } = this.s;
      const { message, challenge, options } = this.begun;
      await deviceCheck(message, challenge, {
        purpose: STEP, rpId: env.rpId, session, registryVersion: message.registry_version,
        credentialId: fromB64url(this.chosen.id), recipient: "",
      });
      const taken = await assertion({
        credentials: env.credentials, now: env.now, rpId: env.rpId, salt: await prfSalt(),
        challenge: fromB64url(challenge), allowed: options.map(fromB64url),
      });
      this.response = taken.response;
      let answer;
      try {
        answer = await env.post(FINISH, { session, step: STEP, response: this.response });
      } catch (error) {
        if (error instanceof Refused && !(error instanceof NoAnswer)) throw error;
        // `finish` was sent and its answer is lost or can't be read, so the change may have happened.
        if (this.replaced() || this.phase !== "confirm") return;
        this.busy = false;
        this.pending();
        return;
      }
      this.settle(answer);
    } catch (error) {
      this.failed(error, "confirm");
    }
  }

  /** "Try again" after `unknown`: one call with the kept response, and no second prompt. */
  async retry() {
    if (this.phase !== "unknown" || this.busy) return;
    this.busy = true;
    try {
      const { env, session } = this.s;
      this.settle(await env.post(FINISH, { session, step: STEP, response: this.response }));
    } catch (error) {
      this.failed(error, "unknown");
    }
  }

  /** The answer of `finish`. Any word but `done` and `unknown` leaves the screen as it is. */
  settle(answer) {
    if (this.replaced()) return;
    const result = plain(answer) ? answer.result : null;
    if (result === "done") { this.stop(TEXT.removed); return; }
    this.busy = false;
    if (result === "unknown") this.pending();
    else if (this.phase === "confirm") this.s.show(""); // R2 stays and the waiting line goes
  }

  /** W16, with "Try again". */
  pending() {
    this.phase = "unknown";
    this.s.show(TEXT.removePending);
    this.s.draw(this.s.status, this.s.button("Try again", () => this.retry()));
  }

  /** A call or a check ended with `error` while the view was in `phase`. */
  failed(error, phase) {
    if (this.replaced()) return;
    if (this.phase !== phase) return;
    if (error instanceof NoAnswer && phase === "unknown") { this.busy = false; return; } // W16 stays on screen
    if (error instanceof Refused) { this.stop(TEXT.removeRefused); return; } // W12
    this.busy = false;
    if (phase === "loading" || phase === "choosing") { this.phase = "ended"; return; } // a replaced flow: nothing shows
    if (phase === "unknown") return; // W16 stays on screen
    // R2 stays, and "Remove" works again. A failed check shows no cause.
    const key = error instanceof PageError ? error.key : null;
    if (NO_PASSKEY.includes(key)) this.s.show(noPasskeyText(this.s.win.location.hostname));
    else this.s.show(key === "attachment" ? TEXT.attachment : "");
  }

  /** Forget every kept answer and stop R1's timer. The page calls this when a newer link replaces the flow. */
  drop() {
    this.s.win.clearTimeout(this.clock);
    this.begun = null;
    this.chosen = null;
    this.response = null;
  }

  /** True once a newer link replaced the flow. Then the kept answers are gone and the caller stops. */
  replaced() {
    if (this.s.isCurrent()) return false;
    this.drop();
    return true;
  }

  /** The last screen of the view: no timer runs and nothing is kept. */
  stop(text) {
    this.s.win.clearTimeout(this.clock);
    this.phase = "done";
    this.response = null;
    this.s.show(text);
    this.s.draw(this.s.status);
  }
}
