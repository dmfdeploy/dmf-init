// The screens of the approval page and the moves between them (the plan's "The link names the
// screen"). One `Screens` object serves one session. Once a newer link replaces it, no click,
// timer or late answer draws a screen, sends a request or makes a credential call.

import { createApi } from "./api.js";
import { waitForDetails } from "./details.js";
import { isPromptFailure, messageFor } from "./errortext.js";
import { checkLabel, proposeLabel } from "./label.js";
import { Removal } from "./removal.js";
import { watchResult } from "./result.js";
import { PROMPT, TEXT, approveLine, compareLine, makeLine, nameLine } from "./text.js";
import { secondPasskeyWarning } from "./warning.js";
import { PageError } from "./webauthn.js";

export function element(doc, tag, text, attributes = {}) {
  const node = doc.createElement(tag);
  node.textContent = text;
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

export class Screens {
  /** `link` is `{ session, name }`. `flows` holds the two roles, so a test can stand in. */
  constructor(doc, win, link, flows, isCurrent) {
    Object.assign(this, { doc, win, flows, isCurrent, session: link.session, name: link.name });
    this.root = doc.getElementById("app");
    this.status = element(doc, "p", "", { role: "status" });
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

  show(text) { if (this.isCurrent()) this.status.textContent = text; }

  draw(...nodes) { if (this.isCurrent()) this.root.replaceChildren(...nodes); }

  async run(task, first = false) {
    try {
      await task();
    } catch (error) {
      this.show(messageFor(error, this.win.location.hostname, first));
      // W17's screen has no button: the person starts again from the console.
      if (error instanceof PageError && error.key === "secondPasskey") this.draw(this.status);
    }
  }

  /** Open the screen that a link's name gives. A link with no readable name opens S. */
  open() {
    const screens = {
      first: () => this.codeScreen(), new: () => this.makeScreen(false), approve: () => this.approveScreen(),
      remove: () => this.removal.open(),
    };
    (screens[this.name] ?? (() => this.choose()))();
  }

  choose() {
    this.draw(this.el("p", "What do you want to do?"),
      this.button("Set up the first passkey", () => this.codeScreen()),
      this.button("Add a passkey on this device", () => this.makeScreen(false)),
      this.button("Approve a new device", () => this.approveScreen()),
      this.button("Remove a passkey", () => this.removal.open()));
  }

  codeScreen() {
    const field = this.el("input", "", { id: "code", autocomplete: "off", maxlength: "8" });
    const next = this.button("Continue", () => {
      const code = field.value.trim().toUpperCase();
      if (code === "") return; // no code: nothing is sent and P1 stays
      this.code = code;
      field.value = "";
      this.makeScreen(true);
    });
    this.draw(this.el("label", "Enter the code that the installer shows.", { for: "code" }), field, next);
  }

  makeScreen(first) {
    const label = this.el("input", "", { id: "label", autocomplete: "off", maxlength: "40" });
    label.value = proposeLabel(this.win.navigator.userAgent, new this.win.Date());
    this.status.textContent = "";
    const make = this.button("Make passkey", () => {
      if (this.making) return; // a click while a flow runs starts nothing
      try {
        checkLabel(label.value);
      } catch {
        this.show(TEXT.label); // the code stays in memory and the button keeps working
        return;
      }
      this.making = true;
      this.run(async () => {
        try {
          this.show(TEXT.making);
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
      }, first);
    });
    this.draw(this.el("p", makeLine(this.win.location.hostname)),
      this.el("label", "Name for this passkey", { for: "label" }), label,
      this.el("p", nameLine(this.win.location.hostname)), make, this.status);
  }

  /**
   * N1b or N2: the sentence and its button. The tap shows the wait text and runs `stage`, and
   * `next` gets what it returns. A failed prompt keeps the button for another tap. Any other
   * failure keeps the sentence and the text and drops the button.
   */
  promptScreen({ sentence, button, wait }, stage, next, first) {
    const line = this.el("p", sentence);
    let running = false;
    const tap = this.button(button, () => {
      if (running) return; // a tap while the stage runs starts nothing
      running = true;
      this.show(wait);
      this.run(async () => {
        let result;
        try {
          result = await stage();
        } catch (error) {
          if (isPromptFailure(error)) running = false;
          else this.draw(line, this.status);
          throw error;
        }
        next(result);
      }, first);
    });
    this.status.textContent = "";
    this.draw(line, tap, this.status);
  }

  /** N3: the 16 characters stay on screen while the page asks for the result. */
  waitForResult({ fingerprint, credentialId }, first) {
    const sentence = this.el("p", compareLine(fingerprint, first), { id: "fingerprint" });
    let watch = null;
    const cancel = this.button("Cancel", () => {
      watch?.stop();
      this.status.textContent = TEXT.differ;
      this.draw(sentence, this.status);
    });
    // Draw N3 before the watcher starts: a watcher past the 10 minutes ends at once, and W2 must be
    // the last screen drawn.
    this.status.textContent = TEXT.waiting;
    this.draw(sentence, this.status, cancel);
    watch = watchResult({
      env: this.env, win: this.win, session: this.session, credentialId, startedAt: this.startedAt,
      isCurrent: this.isCurrent, budget: this.budget,
      onDone: () => { this.status.textContent = TEXT.enrolledHere; this.draw(this.status); }, // N4
      onEnded: () => { this.status.textContent = TEXT.ended; this.draw(sentence, this.status); },
    });
  }

  approveScreen() {
    this.draw(this.status);
    this.run(async () => {
      this.env.confirm = (text) => this.confirmation(text);
      this.env.approve = (failure) => this.approval(failure);
      this.env.waitForCredential = (path, body) => waitForDetails(this, path, body);
      let groups;
      try {
        ({ groups } = await this.flows.runEnrolled(this.env, this.session));
      } catch (error) {
        if (this.approving) this.draw(this.approving, this.status); // A2 keeps its sentence, not its button
        throw error;
      }
      this.show(TEXT.enrolled);
      const found = secondPasskeyWarning(groups);
      const warning = found ? [this.el("p", `${found.icon} ${found.word}: ${found.text}`, { class: "warning" })] : [];
      this.draw(this.status, ...warning); // A3
    });
  }

  /** A2: resolves at the tap on "Approve". `failure` is the error of a failed prompt, shown under the button. */
  approval(failure) {
    return new Promise((resolve) => {
      if (!this.isCurrent()) throw this.replaced();
      this.approving = this.el("p", PROMPT.a2.sentence);
      const tap = this.button(PROMPT.a2.button, () => { this.show(PROMPT.a2.wait); resolve(); });
      this.status.textContent = failure ? messageFor(failure, this.win.location.hostname) : "";
      this.draw(this.approving, tap, this.status);
    });
  }

  confirmation(text) {
    return new Promise((resolve, reject) => {
      if (!this.isCurrent()) throw this.replaced();
      const yes = this.el("button", "They match");
      const no = this.el("button", "They differ, cancel");
      this.root.append(this.el("p", approveLine(text), { id: "fingerprint" }), yes, no);
      // A click on a button of a replaced session ends the flow instead of answering it.
      const answer = (value) => () => (this.isCurrent() ? resolve(value) : reject(this.replaced()));
      yes.addEventListener("click", answer(true));
      no.addEventListener("click", answer(false));
    });
  }
}
