import test from "node:test";
import assert from "node:assert/strict";
import { nestedBy } from "../../modules/web/static/js/nested.js";

test("parents are read once and executor order is preserved", () => {
  let calls = 0;
  const { kidsOf, kidsOfAll } = nestedBy((f) => { calls++; return f.up; });
  const forks = Array.from({ length: 200 }, (_, i) => ({ name: `e${i}`, up: `s${i % 50}` }));
  for (let i = 0; i < 50; i++) assert.deepEqual(kidsOf({ name: `s${i}` }, forks).map((f) => f.name), [0, 1, 2, 3].map((k) => `e${i + 50 * k}`));
  assert.deepEqual(kidsOf({ name: "nobody" }, forks), []);
  assert.deepEqual(kidsOfAll([{ name: "s2" }, { name: "s1" }], forks).slice(0, 3).map((f) => f.name), ["e1", "e2", "e51"]);
  assert.equal(calls, forks.length);
});

test("a new list reads its own parents", () => {
  const { kidsOf } = nestedBy((f) => f.up), one = { name: "e", up: "a" };
  assert.equal(kidsOf({ name: "a" }, [one]).length, 1);
  assert.deepEqual(kidsOf({ name: "a" }, [{ ...one, up: "b" }]), []);
});

test("the index matches filtering for missing parents, cycles, and long chains", () => {
  const sessions = new Map([
    ["lead", { name: "lead" }], ["hub", { name: "hub", kind: "hub" }],
    ["a", { name: "a", runner: true, up: "lead" }],
    ["b", { name: "b", runner: true, up: "a" }],
    ["cycle1", { name: "cycle1", runner: true, up: "cycle2" }],
    ["cycle2", { name: "cycle2", runner: true, up: "cycle1" }],
    ...Array.from({ length: 7 }, (_, i) => [`long${i}`, { name: `long${i}`, runner: true, up: i < 6 ? `long${i + 1}` : "lead" }]),
  ]);
  const parentOf = (s) => {
    let up = s.runner ? s.up : null, top = null;
    for (let i = 0; up && i < 5; i++) {
      const p = sessions.get(up);
      if (!p || p.kind === "hub") return top;
      if (!p.runner) return up;
      top = up;
      up = p.up;
    }
    return up ? null : top;
  };
  const forks = ["lead", "a", "b", "cycle1", "cycle2", "long0", "long4"].map((n) => sessions.get(n));
  forks.push({ name: "missing", runner: true, up: "absent" }, { name: "hub-child", runner: true, up: "hub" });
  const rows = ["lead", "a", "b", "cycle1", "absent"].map((name) => ({ name }));
  const index = nestedBy(parentOf);
  for (const row of rows) assert.deepEqual(index.kidsOf(row, forks), forks.filter((f) => parentOf(f) === row.name));
  for (const group of [[], rows.slice(0, 2), rows]) {
    assert.deepEqual(index.kidsOfAll(group, forks), forks.filter((f) => group.some((r) => r.name === parentOf(f))));
  }
  assert.equal(parentOf(sessions.get("b")), "lead");
  assert.equal(parentOf(sessions.get("cycle1")), null);
  assert.equal(parentOf(sessions.get("long0")), null);
});
