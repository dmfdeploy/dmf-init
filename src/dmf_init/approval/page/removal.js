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
import { removalWarning } from "./warning.js";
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
    this.count = 0; // how many entries the page's own list held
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
    this.count = entries.length;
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
    // Case 78: the warning shows only when the list held exactly two entries, because the removal leaves one.
    const found = this.count === 2 ? removalWarning() : null;
    const warning = found ? [this.s.el("p", `${found.icon} ${found.word}: ${found.text}`, { class: "warning" })] : [];
    this.s.draw(this.s.el("p", removeLine(subject)), ...warning, this.s.button("Remove", () => this.remove()), this.s.status);
  }

  /**
   * The tap on "Remove". Part one is the check, up to the prompt: an error there, of any type, shows
   * W18 (nothing was asked or sent). Part two is the prompt and the commit: an error there goes to
   * `failed`, because a credential call may already have happened.
   */
  async remove() {
    if (this.phase !== "confirm" || this.busy) return;
    this.busy = true;
    this.s.show(TEXT.removing);
    let ask;
    try {
      ask = await this.check();
    } catch {
      if (this.replaced() || this.phase !== "confirm") return;
      this.stop(TEXT.removeNotDone); // W18
      return;
    }
    if (this.replaced()) return; // the check ended after a newer link: no prompt, and nothing kept
    try {
      const taken = await assertion(ask);
      this.response = taken.response;
      await this.finish();
    } catch (error) {
      this.failed(error, "confirm");
    }
  }

  /** Part one of `remove`: the message check, then the arguments of the one prompt. No credential call. */
  async check() {
    const { env, session } = this.s;
    const { message, challenge, options } = this.begun;
    await deviceCheck(message, challenge, {
      purpose: STEP, rpId: env.rpId, session, registryVersion: message.registry_version,
      credentialId: fromB64url(this.chosen.id), recipient: "",
    });
    return {
      credentials: env.credentials, now: env.now, rpId: env.rpId, salt: await prfSalt(),
      challenge: fromB64url(challenge), allowed: options.map(fromB64url),
    };
  }

  /** "Try again" after `unknown`: one call with the kept response, and no second prompt. */
  async retry() {
    if (this.phase !== "unknown" || this.busy) return;
    this.busy = true;
    await this.finish();
  }

  /** The `finish` call, for the first try and for "Try again". It never throws: `settle` takes every outcome. */
  async finish() {
    const { env, session } = this.s;
    let answer = null;
    let error = null;
    try {
      answer = await env.post(FINISH, { session, step: STEP, response: this.response });
    } catch (caught) {
      error = caught;
    }
    this.settle(answer, error);
  }

  /**
   * The one rule for what `finish` gave back. A plain object with the result `done` is success: the
   * removed text. A refusal that is not `NoAnswer` is W12. Everything else leaves the outcome open,
   * because the service may have committed the removal: W16 stays with "Try again", and the kept
   * response is resent as it is.
   */
  settle(answer, error) {
    if (this.replaced()) return;
    if (error instanceof Refused && !(error instanceof NoAnswer)) { this.stop(TEXT.removeRefused); return; }
    if (!error && plain(answer) && answer.result === "done") { this.stop(TEXT.removed); return; }
    this.busy = false;
    this.pending();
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
    // W12. Before `finish`, nothing is committed, so in `loading` and `choosing` every error from a
    // current flow ends here, a refusal or not (a body that isn't JSON, for one).
    if (error instanceof Refused || phase === "loading" || phase === "choosing") { this.stop(TEXT.removeRefused); return; }
    this.busy = false;
    // R2 stays, and "Remove" works again. W18 is never shown here: `remove` shows it for its check alone.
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
