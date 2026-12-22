// Several tabs of one hub. A browser keeps at most six connections per host (Chromium counts them per scheme, host and
// port: hubs on other ports have their own six), and every tab used to hold its own /api/stream: with six tabs open any
// request of the page (a voice message, the feed, a send) waited in the browser's queue forever. So a tab streams only
// while it is in front; in the background one tab leads (a Web Lock held for the tab's life, the next one in the queue
// takes over when it closes) and keeps the stream for all: the other background tabs get from it what they still show
// without a stream — the number of open questions in their title and icon (sidebar.js tabSignal) — over a
// BroadcastChannel. Locks and channels belong to one origin, so another hub on another port is not affected. A browser
// without them (a page over plain http from another machine has no navigator.locks) keeps a stream in every tab, as before
const channel = typeof BroadcastChannel === "function" && navigator.locks ? new BroadcastChannel("hub.tabs") : null;
let leader = !channel;   // this tab keeps the stream in the background too
let live = true;         // this tab holds /api/stream now (api.js)
let told = null;         // the count this tab last shared
let heard = null;        // the count from a tab that streams, while this one does not
const listeners = [];

export const leads = () => leader;

// queue for the lead; when it comes (at once for the first tab), `onLead` brings the stream back if it was let go
export function lead(onLead) {
  if (leader) return;
  navigator.locks.request("hub.stream", () => { leader = true; onLead(); return new Promise(() => {}); }).catch(() => {});
}

// api.js: this tab has let its stream go (false) or holds it again (true). A tab that lets go asks the streaming ones
// for the current count at once, not on the next change
export function setLive(on) {
  live = on;
  heard = null;
  told = null;   // the count other tabs hold may be older than the one this tab told: the next one is shared in any case
  if (!on) channel?.postMessage({ ask: 1 });
}

// the number of open questions this tab should show: its own while it streams (shared with the other tabs when it
// changes), else the one heard from a streaming tab
export function waitsShown(n) {
  if (live) {
    if (n !== told) { told = n; channel?.postMessage({ waits: n }); }
    return n;
  }
  return heard ?? n;
}

// redraw the title when another tab tells a new count
export function onWaits(fn) { listeners.push(fn); }

if (channel) channel.onmessage = (e) => {
  const m = e.data || {};
  if (m.ask && live && told !== null) channel.postMessage({ waits: told });
  else if (typeof m.waits === "number" && !live && m.waits !== heard) {
    heard = m.waits;
    for (const fn of listeners) fn();
  }
};
