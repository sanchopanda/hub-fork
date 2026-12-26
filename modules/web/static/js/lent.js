// Pictures and videos stay in the feed's rows while the feed is rebuilt. The build gives out one node per picture and per video
// (feed.js pic, player), and that node stands in the row on the page. Taken into the new row and put back into the old one, it
// changed the feed on every snapshot: a few thousand elements were restyled for a feed where nothing had changed. So for a node
// that stands in the feed on the page the build gets a marker; a row that stays keeps its node untouched, and a row that is
// put in anew takes the nodes in place of the markers (main.js mergeFeed)
let live = null, nodes = [];

// make() is a build of the feed that will be merged into `feed`; `on`: it goes on with rows built ahead (ahead.js), whose
// markers are in it
export function lending(feed, make, on) {
  live = feed;
  if (!on) nodes = [];
  try { return make(); } finally { live = null; }
}
export const liveFeed = () => live;
// a node made once and kept through the redraws (a question's card), though it is made in a build of the feed: what it waits for
// comes into it by itself, no redraw will make it anew
let once = false;
export function madeOnce(make) {
  once = true;
  try { return make(); } finally { once = false; }
}
export const madeAnew = () => !!live && !once;
export function lent(node) {
  if (!live?.contains(node)) return node;
  const m = document.createElement("span");
  m.dataset.lent = nodes.push(node) - 1;
  m.standFor = node;
  return m;
}
// a row's markup with the media themselves where the markers are
export const wholeMarkup = (html) => html.replace(/<span data-lent="(\d+)"><\/span>/g, (m, i) => nodes[i]?.outerHTML ?? m);
const mediaOf = (row) => [...row.querySelectorAll("img, video, span[data-lent]")].map((n) => n.standFor || n);
// the fresh row holds the very nodes the old row has (same markup, same media: it is the same row)
export function sameMedia(fresh, old) {
  const now = mediaOf(fresh), had = mediaOf(old);
  return now.length === had.length && now.every((m, i) => m === had[i]);
}
// The rows put in anew take their media in place of the markers. A media node that was moved is laid out again a frame later in
// Safari (a lazy image gets its place later), and until then the row is shorter by the media's height: the layout read that
// keeps the reader's place sees the rows above cut, scrolls up by that height, and a browser without scroll anchoring (Safari)
// does not carry the view back when the media is there again. So there (hold) such a row keeps the height its old row had
// (was: slot -> old row), measured for all of them before anything moves
const HOLD_MAX = 5000;
export function takeMedia(rows, was, hold) {
  const held = new Map(), now = performance.now();
  if (hold) for (const n of rows) {
    const o = n.querySelector?.("img, video, span[data-lent]") && was.get(n.__slot), since = o?.__holdSince || now;
    if (!o?.querySelector("img, video") || now - since >= HOLD_MAX) continue;
    const h = o.getBoundingClientRect().height;
    if (h > 0) held.set(n, { h, since });
  }
  for (const n of rows) for (const m of n.querySelectorAll?.("span[data-lent]") || []) {
    if (!m.standFor) continue;
    if (!m.standFor.dataset.gone) { m.replaceWith(m.standFor); continue; }
    const box = m.parentElement;   // a guess at a picture that failed after its row was built ahead (feed.js thumbs): it stays out
    m.remove();
    if (!box.children.length) box.remove();
  }
  for (const [n, { h, since }] of held) { n.style.minHeight = h + "px"; n.__holdSince = since; }
  for (const t of new Set([...held.values()].map((x) => x.since))) untilLaidOut([...held.keys()].filter((n) => n.__holdSince === t), t);
}
// The height is kept for as long as the row's media is not laid out again: two frames at least, and until every picture is
// loaded and every video has its size (over a network a moved picture is fetched again, it takes hundreds of ms), but not
// longer than HOLD_MAX since the first hold (a row held at the next redraw is measured with its hold: the time carries over,
// otherwise a picture that never loads would keep the row tall for as long as the session has events)
const laidOut = (m) => (m.tagName === "VIDEO" ? m.readyState > 0 || !!m.error : m.complete);
function untilLaidOut(rows, t0) {
  let frames = 0;
  const step = () => {
    if (++frames > 2 && !rows.some((n) => n.isConnected && [...n.querySelectorAll("img, video")].some((m) => !laidOut(m))) || performance.now() - t0 > HOLD_MAX) {
      for (const n of rows) { n.__holdSince = 0; n.style.removeProperty("min-height"); if (!n.getAttribute("style")) n.removeAttribute("style"); }
    } else requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
