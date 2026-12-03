// What a screen shows as a message, read from the stand-in document: the status paragraph (the short line)
// and the `<details>` nodes (the info symbol with its detail).

export const statusNode = (page) => page.app.find((n) => n.attributes.role === "status")[0];

/** The short line: the text of the node with `role="status"`. */
export const statusLine = (page) => statusNode(page).textContent;

/** Every info symbol on the screen. */
export const infoNodes = (page) => page.app.find((n) => n.tag === "details");

/** The detail texts on the screen, in order. */
export const detailsOf = (page) => infoNodes(page).map((node) => node.find((n) => n.tag === "p")[0].textContent);

/** Every paragraph inside each info symbol on the screen: the detail first, then the reference line. */
export const paragraphsOf = (page) => infoNodes(page).map((node) => node.find((n) => n.tag === "p").map((p) => p.textContent));

/** The text of a node without the info symbols in it: the short lines and everything else a screen says. */
export const textWithoutInfo = (node) => (typeof node === "string" ? node
  : node.tag === "details" ? "" : node.own + node.children.map(textWithoutInfo).join(""));

/** What a screen says, apart from its info symbols. */
export const screenText = (page) => textWithoutInfo(page.app);
