// The info symbol's colours, read from `page.css`: text tokens reach 4.5:1 and the icon and the border
// reach 3:1, in light and in dark. The page's background is the system colour `Canvas`. A test can't read
// it, so the page background here is `#ffffff` in light, and `#121212` and `#1e1e1e` in dark. Safari 27
// reports `#1e1e1e` for `Canvas` in dark mode (read in the look); `#121212` is the console's dark background.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const css = readFileSync(new URL("../../src/dmf_init/approval/page/page.css", import.meta.url), "utf8");
const tokens = (block) => Object.fromEntries([...block.matchAll(/--([\w-]+): (#[0-9a-fA-F]{6})/g)].map((m) => [m[1], m[2]]));
const light = tokens(/:root \{([^}]*)\}/.exec(css)[1]);
const dark = { ...light, ...tokens(/prefers-color-scheme: dark\) \{\s*:root \{([^}]*)\}/.exec(css)[1]) };
const PAGE = { light: ["#ffffff"], dark: ["#121212", "#1e1e1e"] };

const luminance = (hex) => {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const ratio = (a, b) => {
  const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
};

for (const [mode, t] of [["light", light], ["dark", dark]]) {
  test(`${mode}: the detail text and the open icon token reach 4.5:1 on the detail fill`, () => {
    assert.ok(ratio(t.info, t["info-fill"]) >= 4.5, `info on fill ${ratio(t.info, t["info-fill"])}`);
    assert.ok(ratio(t["info-open"], t["info-fill"]) >= 4.5, "info-open on fill");
  });

  test(`${mode}: the icon, the border and the focus ring reach 3:1 on the page background`, () => {
    for (const page of PAGE[mode]) {
      for (const name of ["info", "info-open", "info-edge", "info-focus"]) {
        assert.ok(ratio(t[name], page) >= 3, `${name} on ${page}: ${ratio(t[name], page)}`);
      }
    }
  });
}

test("the ratio function gives the known value for black on white", () => {
  assert.equal(Math.round(ratio("#000000", "#ffffff")), 21);
});
