// The "All | Now" chips of Clean (tabs.js): the core writes a chip only when its words change, so the theme splits what the core
// said (__said), not what is left on the chip — the option turned on later brings the number back without a new write.
import test from "node:test";
import assert from "node:assert/strict";
import { mountTabs } from "../../modules/web/static/clean/tabs.js";

const node = (tag) => ({ tag, kids: [], className: "", get textContent() { return this.text ?? this.kids.map((k) => k.textContent).join(""); },
  set textContent(v) { this.kids = []; this.text = v; },
  get firstChild() { return this.kids[0] || null; },
  replaceChildren(...n) { this.writes = (this.writes || 0) + 1; this.text = undefined; this.kids = n; },
  querySelector(sel) { return this.kids.find((k) => "." + k.className === sel) || null; } });

function stand(counts) {
  const b = node("button"), state = { counts };
  const say = (v) => { b.textContent = b.__said = v; };   // as sidebar.js activeBar does
  globalThis.document = { getElementById: () => ({ querySelectorAll: () => [b] }), createElement: node,
    createTextNode: (v) => ({ textContent: v }) };
  return { b, state, say, ...mountTabs(() => true, () => state.counts) };
}

test("the number is taken off once, and a chip that says the same is not written again", () => {
  const s = stand(false);
  s.say("All · 38");
  s.splitTabs(); s.splitTabs(); s.splitTabs();
  assert.equal(s.b.textContent, "All");
  assert.equal(s.b.writes, 1);
});

test("the option turned on brings the badge back with no word from the core, off — takes it away", () => {
  const s = stand(false);
  s.say("All · 38"); s.splitTabs();
  s.state.counts = true; s.splitTabs(); s.splitTabs();
  assert.equal(s.b.querySelector(".c-n").textContent, "38");
  assert.equal(s.b.writes, 2);
  s.say("All · 39"); s.splitTabs();
  assert.equal(s.b.querySelector(".c-n").textContent, "39");
  s.state.counts = false; s.splitTabs();
  assert.equal(s.b.querySelector(".c-n"), null);
  assert.equal(s.b.textContent, "All");
});
