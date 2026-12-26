// A long feed's rows are built ahead of a redraw the hub asked for (state.js renderSoon), a few at a time: built in one go they
// kept the page busy for a tenth of a second and more on a loaded machine, and a click or a key waited for it. The redraw
// itself then takes the ready rows (row) and only puts them in. Rows built ahead are good for that one redraw: an action of
// the owner draws everything anew (drop). What came from the hub in the meantime gets a redraw of its own right after
import { steady } from "./keptturns.js";
import { S } from "./state.js";

const SLICE_MS = 12;
let drawn = [], rows = null, using = false, inside = false, collecting = false;
let port = null;
const queue = [];
// the next task: input that waits goes first (a timer would be held to a second in a background tab)
export function nextTask(fn) {
  if (!port) { port = new MessageChannel(); port.port1.onmessage = () => queue.shift()?.(); }
  queue.push(fn);
  port.port2.postMessage(0);
}

// make() is a whole build of the feed: the entries it makes rows of are the ones to build ahead of the next redraw
export function collect(make) {
  drawn = [];
  collecting = true;
  try { return make(); } finally { collecting = false; }
}
// the row of an entry: the one built ahead, if there is one, or a new one. A row inside another row (a group's) is its part
export function row(it, make) {
  if (inside) return make(it);
  if (collecting) drawn.push(it);
  const had = using && collecting ? rows?.get(it) : null;
  if (had && had.resolved === it._resolved) { rows.delete(it); return had.node; }
  inside = true;
  try { return make(it); } finally { inside = false; }
}
// something has come since the rows were begun (data, or a redraw asked for): they may say what was before it
let snap = null, asked = 0;
export const aged = () => using && !!rows && (S.snap !== snap || S.anew !== asked);
export function drop() { rows = null; }
// done() runs with the rows ready; dropped on the way, it does not run. make(it) builds a row, within(portion, first) runs a
// portion of them the way the feed's build runs (lent.js)
// Entries made for one redraw (a group, a thread joined with its answer) are not built ahead
export function ahead(make, within, done) {
  snap = S.snap;
  asked = S.anew;
  const mine = rows = new Map(), list = steady() ? [] : drawn.filter((it) => it.kind !== "group" && !it._req);
  let i = 0;
  const step = () => {
    if (rows !== mine) return;
    if (i >= list.length || document.hidden) return done();   // nobody waits for the page: the rest is built by the redraw
    const until = performance.now() + SLICE_MS, first = !i;
    within(() => {
      do {
        const it = list[i++], resolved = it._resolved;
        try { mine.set(it, { node: make(it), resolved }); } catch { /* not ready: the redraw builds this row itself, and says what is wrong */ }
      } while (i < list.length && performance.now() < until);
    }, first);
    nextTask(step);
  };
  step();
}
// fn is the redraw the rows were built for
export function withRows(fn) {
  using = true;
  try { return fn(); } finally { using = false; rows = null; }
}
export const hasRows = () => using && !!rows?.size;
