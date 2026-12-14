// The screens of the approval page and the moves between them (the plan's "The link names the
// screen"). One `Screens` object serves one session. Once a newer link replaces it, no click,
// timer or late answer draws a screen, sends a request or makes a credential call.

import { createApi } from "./api.js";
import { waitForDetails } from "./details.js";
import { RegisterRefused, isPromptFailure, messageFor } from "./errortext.js";
import { element, messageNodes, statusSlot } from "./info.js";
import { checkLabel, proposeLabel } from "./label.js";
import { Removal } from "./removal.js";
import { SESSION_MS, watchResult } from "./result.js";
import { ANSWER_TEXT } from "./unseal.js";
import { PROMPT, TEXT, approveLine, compareLine, makeLine, nameLine, say } from "./text.js";
import { secondPasskeyWarning, warningBox } from "./warning.js";
import { PageError } from "./webauthn.js";

export class Screens {
  /** `link` is `{ session, name }`. `flows` holds the two roles, so a test can stand in. */
  constructor(doc, win, link, flows, isCurrent) {
    Object.assign(this, { doc, win, flows, isCurrent, session: link.session, name: link.name });
    this.root = doc.getElementById("app");
    this.slot = statusSlot(doc); // the one place that shows a message: the short line and its detail
    this.status = this.slot.node;
    this.startedAt = win.performance.now(); // the page's own clock starts when it reads the link
    this.code = ""; // the installer's code: in memory only, sent in one request's body
    this.making = false; // one new-device flow per session at a time
    this.budget = { calls: 0 }; // the result calls of this session
    this.env = this.makeEnv();
    this.removal = new Removal(this);
  }

  makeEnv() {
    const { win, isCurrent } = this;
    const replaced = () => new Error("this session was replaced by a newer link");
    const live = () => { if (!isCurrent()) throw replaced(); };
    const post = createApi(win.fetch.bind(win));
    const guard = (name) => async (...args) => {
      live();
      const result = await win.navigator.credentials[name](...args);
      live();
      return result;
    };
    this.replaced = replaced;
    return {
      post: async (path, body) => { live(); return post(path, body); },
      credentials: { create: guard("create"), get: guard("get") },
      now: () => win.performance.now(), rpId: win.location.hostname, origin: win.location.origin,
    };
  }

  el(tag, text, attributes) { return element(this.doc, tag, text, attributes); }

  button(text, onClick) {
    const node = this.el("button", text);
    node.addEventListener("click", () => { if (this.isCurrent()) onClick(); });
    return node;
  }

  /** Show `message` (`{ line, detail, reference }`, from `say`) in the status place. No argument clears it. */
  show(message) { if (this.isCurrent()) this.slot.set(message); }

  draw(...nodes) { if (this.isCurrent()) this.root.replaceChildren(...nodes); }

  /** Run `task` and show its failure. Returns the error that it caught, and nothing after a success. */
  async run(task, first = false, confirm = false) {
    try {
      await task();
    } catch (error) {
      this.show(messageFor(error, this.win.location.hostname, first, confirm));
      // W17's screen has no button: the person starts again from the console.
      if (error instanceof PageError && error.key === "secondPasskey") this.draw(this.status);
      return error;
    }
    return undefined;
  }

  /** Open the screen that a link's name gives. A link with no readable name opens S. */
  open() {
    const screens = {
      first: () => this.codeScreen(), new: () => this.makeScreen(false), approve: () => this.approveScreen(),
      remove: () => this.removal.open(), unseal: () => this.unsealScreen(),
    };
    (screens[this.name] ?? (() => this.choose()))();
  }

  choose() {
    this.draw(this.el("p", TEXT.chooseLine),
      this.button(TEXT.startFirstPasskey, () => this.codeScreen()),
      this.button(TEXT.startAddPasskey, () => this.makeScreen(false)),
      this.button(TEXT.startApprove, () => this.approveScreen()),
      this.button(TEXT.startRemove, () => this.removal.open()));
  }

  /** P1. A `name` that the person typed on N1 goes back to N1 after "Continue". */
  codeScreen(name) {
    const field = this.el("input", "", { id: "code", autocomplete: "off", maxlength: "8" });
    const next = this.button(TEXT.codeButton, () => {
      const code = field.value.trim().toUpperCase();
      if (code === "") return; // no code: nothing is sent and P1 stays
      this.code = code;
      field.value = "";
      this.makeScreen(true, name);
    });
    this.draw(this.el("label", TEXT.codeLabel, { for: "code" }), field, next);
  }

  makeScreen(first, name) {
    const label = this.el("input", "", { id: "label", autocomplete: "off", maxlength: "40" });
    label.value = name ?? proposeLabel(this.win.navigator.userAgent, new this.win.Date());
    let again = null; // "Type the code again", shown after a refused register step at a first enrollment
    this.show();
    const make = this.button(TEXT.makeButton, () => {
      if (this.making) return; // a click while a flow runs starts nothing
      again?.remove();
      try {
        checkLabel(label.value);
      } catch {
        this.show(say("label")); // the code stays in memory and the button keeps working
        return;
      }
      this.making = true;
      this.run(async () => {
        try {
          this.show(say("making"));
          // The code stays in memory until the flow reaches N3, so a retry sends it in register begin again.
          const made = await this.flows.runNewDevice(this.env, this.session, this.code, label.value);
          this.code = ""; // the register step was the only one that sent it
          // A success keeps `making` set: the session has its one flow.
          const bind = () => this.promptScreen(PROMPT.n2, made.bind, (done) => this.waitForResult(done, first), first);
          if (made.hasOutput) bind();
          else this.promptScreen(PROMPT.n1b, made.takeOutput, bind, first);
        } catch (error) {
          this.making = false; // a failed flow leaves the button working
          throw error;
        }
      }, first).then((error) => {
        if (!this.isCurrent() || !first || !(error instanceof RegisterRefused)) return;
        again = this.button(TEXT.typeCodeAgain, () => { this.code = ""; this.codeScreen(label.value); });
        this.root.append(again);
      });
    });
    this.draw(this.el("p", makeLine(this.win.location.hostname)),
      this.el("label", TEXT.nameLabel, { for: "label" }), label,
      this.el("p", nameLine(this.win.location.hostname)), make, this.status);
  }

  /**
   * N1b or N2: the sentence and its button. The tap shows the wait text and runs `stage`, and
   * `next` gets what it returns. A failed prompt keeps the button for another tap. Any other
   * failure keeps the sentence and the text and drops the button.
   */
  promptScreen({ sentence, detail, button, wait }, stage, next, first) {
    const lines = messageNodes(this.doc, { line: sentence, detail });
    let running = false;
    const tap = this.button(button, () => {
      if (running) return; // a tap while the stage runs starts nothing
      running = true;
      this.show({ line: wait });
      this.run(async () => {
        let result;
        try {
          result = await stage();
        } catch (error) {
          if (isPromptFailure(error)) running = false;
          else this.draw(...lines, this.status);
          throw error;
        }
        next(result);
      }, first, true);
    });
    this.show();
    this.draw(...lines, tap, this.status);
  }

  /** N3: the 16 characters stay on screen while the page asks for the result. */
  waitForResult({ fingerprint, credentialId }, first) {
    const sentence = this.el("p", compareLine(fingerprint, first), { id: "fingerprint" });
    let watch = null;
    const cancel = this.button(TEXT.cancelButton, () => {
      watch?.stop();
      this.show(say("differ"));
      this.draw(sentence, this.status);
    });
    // Draw N3 before the watcher starts: a watcher past the 10 minutes ends at once, and W2 must be
    // the last screen drawn.
    this.show(say("waiting"));
    this.draw(sentence, this.status, cancel);
    watch = watchResult({
      env: this.env, win: this.win, session: this.session, credentialId, startedAt: this.startedAt,
      isCurrent: this.isCurrent, budget: this.budget,
      onDone: () => { this.show(say("enrolledHere")); this.draw(this.status); }, // N4
      onEnded: () => { this.show(say(first ? "endedFirst" : "endedLater")); this.draw(sentence, this.status); },
    });
  }

  approveScreen() {
    this.draw(this.status);
    this.run(async () => {
      this.env.confirm = (text) => this.confirmation(text);
      this.env.approve = (failure) => this.approval(failure);
      this.env.waitForCredential = (path, body) => waitForDetails(this, path, body);
      this.env.tryAgain = (failure) => this.tryAgain(failure);
      this.env.within = (call) => this.within(call);
      this.env.over = () => this.end();
      let groups;
      try {
        ({ groups } = await this.flows.runEnrolled(this.env, this.session));
      } catch (error) {
        if (this.approving) this.draw(this.approving, this.status); // A2 keeps its sentence, not its button
        throw error;
      } finally {
        this.endA2Wait();
      }
      this.show(say("enrolled"));
      const found = secondPasskeyWarning(groups);
      const warning = found ? [warningBox(this, found)] : [];
      this.draw(this.status, ...warning); // A3
    });
  }

  /**
   * The unlock screen: the sentence and "Unlock". The tap shows the wait text and runs the flow.
   * A failed prompt keeps the sentence and offers the button again, and the answer's text ends the screen.
   */
  unsealScreen() {
    const lines = messageNodes(this.doc, say("unsealSentence"));
    const ask = (failure) => new Promise((resolve) => {
      if (!this.isCurrent()) throw this.replaced();
      const tap = this.button(TEXT.unsealButton, () => {
        this.show(say("unsealWait"));
        this.draw(...lines, this.status);
        resolve();
      });
      this.show(failure ? messageFor(failure, this.win.location.hostname, false, true) : undefined);
      this.draw(...lines, tap, this.status);
    });
    this.env.approve = ask;
    ask().then(() => this.run(async () => {
      this.show(say(ANSWER_TEXT[await this.flows.runUnseal(this.env, this.session)]));
      this.draw(this.status);
    }));
  }

  /** A2: resolves at the tap on "Approve". `failure` is the error of a failed prompt, shown under the button. */
  approval(failure) {
    return new Promise((resolve) => {
      if (!this.isCurrent()) throw this.replaced();
      this.approving = this.el("p", PROMPT.a2.sentence);
      const tap = this.button(PROMPT.a2.button, () => { this.show(say("a2Wait")); resolve(); });
      this.show(failure ? messageFor(failure, this.win.location.hostname) : undefined);
      this.draw(this.approving, tap, this.status);
    });
  }

  /** A2 after a lost answer or "not finished": the text of `failure` and "Try again". Resolves at the tap, which shows the wait text. */
  tryAgain(failure) {
    return new Promise((resolve) => {
      if (!this.isCurrent()) throw this.replaced();
      const tap = this.button(TEXT.tryAgainButton, () => {
        this.show(say("a2Wait"));
        this.draw(this.approving, this.status);
        resolve();
      });
      this.show(messageFor(failure, this.win.location.hostname));
      this.draw(this.approving, this.status, tap);
    });
  }

  /** The error that ends A2 now, or null: a newer link replaced this session, or the page's clock is at the 10 minutes. */
  end() {
    if (!this.isCurrent()) return this.replaced();
    return this.win.performance.now() - this.startedAt >= SESSION_MS ? new PageError("otherEnded") : null;
  }

  /**
   * Race `call` against the end of A2's session, for the requests from the second send on. The page's
   * clock starts when it reads the link. The first call starts a timer for the time left of the 10
   * minutes. The race loses with `otherEnded` at the 10 minutes, or with the replaced error at a newer link.
   * When `call` settles, with an answer or a failure, the page checks the end first: an end that
   * the check finds replaces the answer or the failure.
   */
  within(call) {
    if (!this.a2End) {
      this.a2End = new Promise((_, reject) => {
        this.a2Stop = reject;
        this.a2Timer = this.win.setTimeout(() => reject(new PageError("otherEnded")),
          Math.max(SESSION_MS - (this.win.performance.now() - this.startedAt), 0));
      });
      this.a2End.catch(() => {}); // a loss that no call is waiting on is no unhandled rejection
    }
    const settled = Promise.resolve(call).then(
      (answer) => { const end = this.end(); if (end) throw end; return answer; },
      (error) => { throw this.end() ?? error; },
    );
    return Promise.race([settled, this.a2End]);
  }

  /** Stop A2's clock and forget its ending. The `finally` of the A2 flow calls it however the flow ends. */
  endA2Wait() {
    this.win.clearTimeout(this.a2Timer);
    this.a2Timer = this.a2Stop = this.a2End = null;
  }

  /** A newer link replaces this session: the removal drops its answer, and an A2 flow in `within` ends at once. An earlier A2 step ends at its next check (`env.over`). */
  drop() {
    this.removal.drop();
    this.a2Stop?.(this.replaced());
    this.endA2Wait();
  }

  confirmation(text) {
    return new Promise((resolve, reject) => {
      if (!this.isCurrent()) throw this.replaced();
      const yes = this.el("button", TEXT.matchButton);
      const no = this.el("button", TEXT.differButton);
      this.root.append(this.el("p", approveLine(text), { id: "fingerprint" }), yes, no);
      // A click on a button of a replaced session ends the flow instead of answering it.
      const answer = (value) => () => (this.isCurrent() ? resolve(value) : reject(this.replaced()));
      yes.addEventListener("click", answer(true));
      no.addEventListener("click", answer(false));
    });
  }
}
