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
  }

  get textContent() { return this.own + this.children.map((c) => (typeof c === "string" ? c : c.textContent)).join(""); }

  set textContent(text) { this.own = text; this.children = []; }

  setAttribute(name, value) { this.attributes[name] = value; }

  append(...nodes) { this.children.push(...nodes); }

  replaceChildren(...nodes) { this.own = ""; this.children = nodes; }

  addEventListener(name, listener) { (this.listeners[name] ??= []).push(listener); }

  click() { for (const listener of this.listeners.click ?? []) listener(); }

  find(match) {
    const own = match(this) ? [this] : [];
    return own.concat(this.children.flatMap((c) => (typeof c === "string" ? [] : c.find(match))));
  }
}

export function fakePage(hash = "") {
  const app = new Node("div");
  const doc = { getElementById: () => app, createElement: (tag) => new Node(tag) };
  const listeners = {};
  const win = {
    location: { hash, pathname: "/", hostname: "approve.dmf.example.com", origin: "https://approve.dmf.example.com" },
    history: { replaceState: (_s, _t, path) => { win.location.hash = ""; win.location.path = path; } },
    addEventListener: (name, listener) => { (listeners[name] ??= []).push(listener); },
    fetch: async () => { throw new Error("no network in this test"); },
    navigator: { credentials: {} },
    performance: { now: () => 0 },
  };
  /** Open a link in the same tab: the fragment changes and the page isn't reloaded. */
  const follow = (fragment) => { win.location.hash = fragment; for (const l of listeners.hashchange ?? []) l(); };
  const buttons = () => app.find((n) => n.tag === "button");
  const press = (label) => buttons().find((b) => b.textContent === label).click();
  return { app, doc, win, follow, buttons, press };
}
