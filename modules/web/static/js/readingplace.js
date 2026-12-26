// Where the reader is in a chat above its bottom, kept for a page that loads anew: the hub was updated, or the system took the
// tab out of memory while it was in the background — hours later as well. The place is a row of the feed and where it stood
// in the window: the chat has grown meanwhile, and a distance from its bottom would lead to another place. A row that is no
// longer among the loaded ones is looked for in the past. It goes to the storage (synchronous, slow in a phone's WebView)
// not on every scroll event but once in a while, and at once when the page is left.
import { OWN } from "./dom.js";
import { S, ownerScrolled, renderLive } from "./state.js";
import { drawnWhile } from "./unseen.js";

const KEY = "hub.scroll", KEEP_MS = 864e5, WAIT_MS = 10000, BEHIND_MS = 120000, PAGES = 10, LEAVE = 60;

const rowsOf = (f) => [...f.querySelectorAll(`[data-key]${OWN}`)];
const numOf = (key) => parseInt(key, 10);   // a row's key starts with its event's number; a question card's has none — NaN
// the row at the top of the feed window and its offset: after a redraw the same row stays at the same place (everything above
// it may have changed). lasting — a row that is there after a page loaded anew too: not a card, which goes once it is answered
export function rowAt(f, lasting = false) {
  const top = f.getBoundingClientRect().top;
  for (const n of rowsOf(f)) {
    const r = n.getBoundingClientRect();
    if (r.bottom > top && !(lasting && isNaN(numOf(n.dataset.key)))) return { key: n.dataset.key, y: r.top - top };
  }
  return null;
}

function saved() {
  try {
    const v = JSON.parse(sessionStorage.getItem(KEY) || "null");
    return v && Date.now() - v.ts < KEEP_MS ? v : null;
  } catch { return null; }
}
// {name, gap, key, y, ts}, until — it waits for the feed: the snapshot arrives in parts; at — since when (a scroll of the
// reader's after it calls it off). now() — the place the page still waits for
export function savedPlace(now) {
  const v = saved();
  drawnWhile(() => stands(now()) && S.cur?.name === now().name);
  // a tab opened or left in the background goes on looking for it, slowly (its timers are held back); seen again, it waits anew
  document.addEventListener("visibilitychange", () => { const p = now(); if (p?.until && !document.hidden) p.until = Date.now() + WAIT_MS; });
  return v && { ...v, at: 0, until: Date.now() + WAIT_MS, pages: 0 };
}
export const stands = (p) => !!p?.until && Date.now() < p.until + (document.hidden ? BEHIND_MS : 0);
// so much came at once that the feed is put in anew without the rows being read: the same way back as after a reload. p —
// the place the page is on its way to already
export const lose = (p, name) => (p?.name === name && stands(p) && !ownerScrolled(p.at) ? p : { name, lost: true });
// the row is taken by the redraw that puts the new feed in (f — the feed still on the page, null — nobody reads it above its
// bottom): it waits for a scroll to settle, and the reader's place is where that scroll has led
export function found(p, f) {
  if (!p?.lost) return p;
  const at = f && rowAt(f, true);
  return at ? { name: p.name, gap: f.scrollHeight - f.scrollTop - f.clientHeight, ...at, live: true, at: Date.now(), until: Date.now() + WAIT_MS, pages: 0 } : null;
}

const notes = new Map();   // name -> {f, gap, away}: the last reading of that feed, in the order the feeds spoke
let timer = 0;
function flush() {
  clearTimeout(timer); timer = 0;
  const all = [...notes];
  notes.clear();
  try {
    for (const [name, { f, gap, away, line }] of all) {
      if (away && gap > 4) sessionStorage.setItem(KEY, JSON.stringify({ name, gap: Math.round(gap), ts: Date.now(), line, ...(f.isConnected ? rowAt(f, true) : null) }));
      else if (saved()?.name === name) sessionStorage.removeItem(KEY);
    }
  } catch { /* storage is unavailable — no restoring */ }
}
addEventListener("pagehide", flush);
// the reader went elsewhere: the chat opens anew from there, and its place must not wait for a page loaded hours later
addEventListener("hashchange", () => {
  let at = location.hash;
  try { at = decodeURIComponent(at); if (!(at + "/").startsWith(`#/s/${saved()?.name}/`)) sessionStorage.removeItem(KEY); } catch { /* storage is unavailable */ }
  for (const name of [...notes.keys()]) if (!(at + "/").startsWith(`#/s/${name}/`)) notes.delete(name);
});
document.addEventListener("visibilitychange", () => { if (document.hidden) flush(); });
// line — the page holds the feed at its "New" line, the reader has not scrolled: while the line is there, it is gone to
export function notePlace(f, name, away, line, gap = f.scrollHeight - f.scrollTop - f.clientHeight) {
  notes.delete(name);   // the latest speaks last
  notes.set(name, { f, gap, away, line });
  if (!timer) timer = setTimeout(flush, 250);
}

// the scroll that puts the reader back, -1 — not yet: the feed is still too short, or the row is in the past, a page of which
// more() asks for (false — there is none, null — one is on its way)
export function placeTop(f, back, more) {
  const rows = rowsOf(f), want = numOf(back.key), top = f.getBoundingClientRect().top;
  let n = rows.find((x) => x.dataset.key === back.key), y = back.y;
  if (!n && !isNaN(want)) {
    const first = rows.map((x) => numOf(x.dataset.key)).find((k) => !isNaN(k));
    if (first === undefined) return -1;
    const asked = want < first && back.pages < PAGES && more();
    if (asked === null) return -1;
    if (asked) { back.pages++; back.until = Date.now() + WAIT_MS; return -1; }
    // not found in the past either: the chat opens as usual
    if (want < first) { back.until = 0; setTimeout(renderLive); return -1; }
    // folded into another row now: the nearest one before it (by number: a message that waited in the queue stands lower)
    for (const x of rows) { const k = numOf(x.dataset.key); if (k <= want && !(k < numOf(n?.dataset.key))) n = x; }
    y = 0;
  }
  if (!n) return f.scrollHeight - f.clientHeight - back.gap;
  const r = n.getBoundingClientRect();
  // the row may be shorter now (its steps folded): it stays in the window
  return Math.max(0, f.scrollTop + r.top - top - Math.max(y, Math.min(0, LEAVE - r.height)));
}
