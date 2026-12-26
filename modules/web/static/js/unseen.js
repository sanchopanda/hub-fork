// A tab nobody sees draws nothing. The one that keeps the hub's stream for the others in the background (tabs.js) used to
// redraw the whole page on every event, for hours: garbage by the gigabyte, collected late in a tab the browser holds back.
// What the hub sent is taken as it comes (S.snap), and one redraw puts it on the page when the tab is seen again. What
// lives without the page — its title and icon, the notifications, the plugins — is told of each skipped redraw (skipped).
let owed = null;
const told = [];
export const skipped = (fn) => { told.push(fn); };
// a page opened in the background draws until it was seen once or has its first feed: it is marked read by what is on it
let settled = false;
// or while the reader is being put back to a place in the past: the pages it is looked for in are asked by the redraws
let coming = () => false;
export const drawnWhile = (fn) => { coming = fn; };
// draw() is owed instead of done now
export function unseen(draw) {
  settled ||= !document.hidden || !!document.querySelector('main .feed [data-key]:not([data-key^="card:"])');   // a question's card comes before the feed
  if (!document.hidden || !settled || coming()) { owed = null; return false; }
  owed = draw;
  for (const fn of told) fn();
  return true;
}
// the stream was let go (api.js): what is held is old by the return, and the new stream's first snapshot draws the page
export const forget = () => { owed = null; };
// in the frame after the return: what main.js does on it comes first (the "New" line of what came meanwhile, before the
// redraw would mark it read)
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && owed) requestAnimationFrame(() => { const draw = owed; if (draw && !document.hidden) { owed = null; draw(); } });
});
