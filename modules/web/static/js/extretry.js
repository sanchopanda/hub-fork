// A plugin's file that did not come (no network, the hub restarting, a 502 of something in between — the phone app's proxy) is
// asked for again with the page's growing pause (backoff.js), up to 60 s. Before, one lost request left the plugin out until
// the page was reloaded. The hub's own answer ends it: a 4xx at once, or the file served MISSES times in a row while the code still
// does not load (a file it imports is not there). ext.js says what a plugin is and what to do with the code.
import { pauseSec } from "./backoff.js";

const MISSES = 8, ANSWER_MS = 30000;
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

// the hub's answer about a file (the status only, a big file on a slow line takes its time in the import): 0 — ask later
async function answer(url) {
  const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), ANSWER_MS);
  try {
    const { status } = await fetch(url, { signal: ctl.signal });
    return status >= 500 || [408, 425, 429].includes(status) ? 0 : status;
  } catch { return 0; } finally { clearTimeout(timer); ctl.abort(); }
}

// until take() says it is done: url() — what to ask for, gone() — nobody needs it any more, idle() — not now, refuse(status) — the hub answers and
// the file is still of no use (status: its 4xx, or 200)
async function untilServed({ url, gone, idle = () => false, take, refuse }) {
  for (let n = 0, misses = 0; !gone(); n += 1) {
    const status = idle() ? 0 : await answer(url());
    if (gone()) return;
    if (status >= 400) return refuse(status);
    if (status && await take()) return;
    misses = status ? misses + 1 : 0;
    if (misses === MISSES) return refuse(status);
    await sleep(pauseSec(n) * 1000);
  }
}

// a plugin's module: { mod }, or { err, own }. own — the file came and its code failed (never run again): the browser gives back
// the very same error for the same address, and a fresh TypeError for a file that did not come
export async function load(url) {
  let err;
  for (let i = 0; i < 2; i += 1) {
    try { return { mod: await import(url) }; } catch (e) {
      if (!(e instanceof TypeError) || e === err) return { err: e, own: true };
      err = e;
    }
  }
  return { err };
}

// the code of a plugin whose first load failed with `err`. A browser may remember a failed module for the life of the page,
// a file imported by main.js too, so every try that did not load is followed by an address not used before, of two kinds in
// turn. "main.js?again=N": the same folder to the browser, so "../../static/…" imported from main.js still leads out of it.
// "./" in the address, its slash escaped (else the browser drops it): the same folder for the hub, another one for the
// browser, so a remembered "./lib.js" is asked for anew (not with a file outside the folder: one level deeper to the browser)
const made = new Map();   // plugin -> how many such addresses were made: one that comes back does not meet a remembered one
export function codeAgain(name, err, { record, came, failed }) {
  const next = () => made.set(name, (made.get(name) || 0) + 1);
  next();
  const url = () => {
    const n = made.get(name), { base, main } = record();
    return n % 2 ? `${base}${main}?again=${n}` : `${base}${".%2F".repeat(n / 2)}/${main}`;
  };
  return untilServed({ url, gone: () => !record(), refuse: () => failed(err),
    take: async () => {
      const got = await load(url());
      if (!record()) return true;
      if (got.mod) came(got.mod); else if (got.own) failed(got.err); else { err = got.err; next(); }
      return !!(got.mod || got.own);
    } });
}

// did this <link> fail already? The browser's own record of the request says (a failed sheet looks like an empty one); a
// browser without a status in it leaves the look of the sheet: no rules — asked about once
function lost(link) {
  const status = performance.getEntriesByName(link.href).at(-1)?.responseStatus;
  if (status !== undefined) return status === 0 || status >= 400;
  try { return !link.sheet?.cssRules.length; } catch { return true; }
}

// a plugin's stylesheet: the same <link> put in its place again is a new request, and its address stays the one hub.addStyle and
// the record of switched-off sheets (ext.js) know it by
const watched = new WeakSet();
export function watchSheet(link, { fresh, idle, failed }) {
  if (watched.has(link)) return;
  watched.add(link);
  let busy = false;
  const again = () => {
    if (busy) return;
    busy = true;
    untilServed({ url: () => link.href, gone: () => !link.isConnected, idle, refuse: (status) => failed(new Error(`${link.getAttribute("href")} (${status})`)),
      take: () => new Promise((done) => {
        link.addEventListener("load", () => done(true), { once: true });
        link.addEventListener("error", () => done(false), { once: true });
        link.parentNode.insertBefore(link, link.nextSibling);
      }) }).finally(() => { busy = false; });
  };
  link.addEventListener("error", again);
  if (fresh) return;   // just put in by the caller
  // the page's own <link> may have failed before this code ran; one still on its way is looked at when the page has loaded
  const look = () => { if (lost(link)) again(); };
  if (link.sheet || document.readyState === "complete") look(); else addEventListener("load", look, { once: true });
}
