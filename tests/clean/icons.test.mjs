// Icons of Clean: every icon is listed in icons8.json with its source and its Lucide name, so where a drawing comes from
// reads from the list; the account icon is the Lucide "user-round", not a drawing made by hand. Browserless: the files are
// read as text.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const root = path.join(import.meta.dirname, "..", "..", "modules", "web", "static", "clean");
const read = (f) => fs.readFileSync(path.join(root, f), "utf8");
const icons = JSON.parse(read("icons8.json")).icons;
const items = icons.items;

test("the account, failed and compass icons are listed with their Lucide names", () => {
  assert.equal(icons.pack, "lucide");
  assert.deepEqual(items.account, { source: "Lucide", name: "user-round" });
  assert.deepEqual(items.failed, { source: "Lucide", name: "circle-alert" });
  assert.deepEqual(items.compass, { source: "Lucide", name: "compass" });
  for (const [key, item] of Object.entries(items)) assert.deepEqual(Object.keys(item).sort(), ["name", "source"], key);
});

test("account.svg is the Lucide drawing: a round head over the shoulders, a stroke with no fill", () => {
  const svg = read("account.svg");
  assert.match(svg, /^<svg xmlns="http:\/\/www\.w3\.org\/2000\/svg" class="lucide lucide-user-round"/);
  assert.match(svg, /viewBox="0 0 24 24" fill="none"/);
  assert.match(svg, /<circle cx="12" cy="8" r="5" \/>/);
  assert.match(svg, /<path d="M20 21a8 8 0 0 0-16 0" \/>/);
});
