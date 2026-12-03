// A small stand-in for the browser's document and window: just what the page's main module
// touches. Nodes keep their children, attributes and listeners, and `click` runs the listeners.

class Node {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.value = "";
    this.own = "";
    this.parent = null;
    this.focused = 0; // how many times `focus()` ran
    this.removed = 0; // how many times this node was taken out of its parent: by remove(), or by replaceChildren on the parent
  }

  get textContent() { return this.own + this.children.map((c) => (typeof c === "string" ? c : c.textContent)).join(""); }

  set textContent(text) { this.own = text; this.children = []; }

  setAttribute(name, value) { this.attributes[name] = value; }

  append(...nodes) { this.adopt(nodes); this.children.push(...nodes); }

  replaceChildren(...nodes) {
    for (const old of this.children) if (typeof old !== "string") old.removed += 1;
    this.own = "";
    this.adopt(nodes);
    this.children = nodes;
  }

  remove() {
    if (!this.parent) return;
    this.parent.children = this.parent.children.filter((c) => c !== this);
    this.parent = null;
    this.removed += 1;
  }

  adopt(nodes) { for (const node of nodes) if (typeof node !== "string") node.parent = this; }

  addEventListener(name, listener) { (this.listeners[name] ??= []).push(listener); }

  /** A click runs the listeners. On a `summary` the browser's own action follows: its `details` toggles. */
  click() {
    for (const listener of this.listeners.click ?? []) listener();
    if (this.tag === "summary" && this.parent) this.parent.open = !this.parent.open;
  }

  /** A key press on this node: the `keydown` listeners of the node and of each parent run, as in a browser. */
  press(key) {
    for (let node = this; node; node = node.parent) for (const listener of node.listeners.keydown ?? []) listener({ key });
  }

  focus() { this.focused += 1; }

  find(match) {
    const own = match(this) ? [this] : [];
    return own.concat(this.children.flatMap((c) => (typeof c === "string" ? [] : c.find(match))));
  }
}

/**
 * A controllable clock for the page's timers: `win.setTimeout`, `win.clearTimeout` and
 * `win.performance.now`. `advance(ms)` runs each timer that falls due, in order, and lets the
 * promise callbacks that a timer starts finish before the next one runs.
 */
export function fakeClock() {
  let now = 0;
  let nextId = 1;
  const timers = new Map();
  const flush = () => new Promise((resolve) => setImmediate(resolve));
  const nextDue = (limit) => [...timers].filter(([, t]) => t.at <= limit).sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
  return {
    performance: { now: () => now },
    setTimeout: (fn, ms) => { const id = nextId++; timers.set(id, { at: now + ms, fn }); return id; },
    clearTimeout: (id) => { timers.delete(id); },
    get waiting() { return timers.size; },
    /** The time left on each pending timer, in milliseconds. */
    get delays() { return [...timers.values()].map((t) => t.at - now); },
    flush,
    async advance(ms) {
      await flush(); // answers that are already on their way arrive before time moves
      const target = now + ms;
      for (let due = nextDue(target); due; due = nextDue(target)) {
        timers.delete(due[0]);
        now = Math.max(now, due[1].at);
        due[1].fn();
        await flush();
      }
      now = target;
      await flush();
    },
  };
}

export function fakePage(hash = "") {
  const clock = fakeClock();
  const app = new Node("div");
  const doc = { getElementById: () => app, createElement: (tag) => new Node(tag) };
  const listeners = {};
  const win = {
    location: { hash, pathname: "/", hostname: "approve.dmf.example.com", origin: "https://approve.dmf.example.com" },
    history: { replaceState: (_s, _t, path) => { win.location.hash = ""; win.location.path = path; } },
    addEventListener: (name, listener) => { (listeners[name] ??= []).push(listener); },
    fetch: async () => { throw new Error("no network in this test"); },
    navigator: { credentials: {} }, Date,
    performance: clock.performance, setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout,
  };
  /** Open a link in the same tab: the fragment changes and the page isn't reloaded. */
  const follow = (fragment) => { win.location.hash = fragment; for (const l of listeners.hashchange ?? []) l(); };
  const buttons = () => app.find((n) => n.tag === "button");
  const press = (label) => buttons().find((b) => b.textContent === label).click();
  return { app, doc, win, follow, buttons, press, clock };
}
