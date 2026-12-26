// The freshly built feed is merged into the one on the page.
import { lookId, lookSig, unticked } from "./dom.js";
import { adopt } from "./feed.js";
import { settle } from "./keptturns.js";
import { sameMedia, takeMedia, wholeMarkup } from "./lent.js";
import { S } from "./state.js";

// The feed's rows are built anew on every snapshot (during a turn — once a second), and most of them are the same. Put in
// whole, a feed of a few thousand nodes was styled and laid out again each time, and the page stayed busy. A row whose
// new markup equals the markup it was put in with stays the same node (its layout, its images and a theme's marks stay);
// a changed one is replaced by the new one. Rows are matched by the entry key, the working rows, the "New" line and "Show
// earlier" by kind and order; the stopwatch's text does not count (it ticks by itself, main.js), the look does (a theme marks the rows
// it shows and does not take its marks off: another look puts the feed in anew). A row with an image or a video stays too, if the
// build used the very same media nodes: they stay where they are, and the build has markers for them (lent.js); a row whose
// media node is another one (a failed picture is made anew) is the new one. The other rows
// (the reconnect countdown) are always new. The rows of a turn that has not changed are not even built (keptturns.js)
// Question cards stay in place: new cards and those that changed order are placed from the end — a card already standing
// where it should does not move (a second question in the middle of answering the first does not pull the first out).
// aria-live matches the freshly built feed (an excerpt has none), set before insertion: otherwise entering an excerpt would
// be read out in full
// the sessions' icons are a part of the look: a theme draws a replier's icon from the snapshot (Clean's reply avatars)
const faces = () => (S.snap?.sessions || []).filter((s) => s.icon).map((s) => s.name + "=" + s.icon).sort().join("|");
export function stamp(nodes) {
  const seen = new Map(), look = lookId(lookSig() + "\0" + faces());
  for (const n of nodes) {
    if (n.nodeType !== 1 || !(n.dataset.key || n.matches(".row.working, .row.newdiv, .row.older"))) continue;
    const i = seen.get(n.className) || 0;
    if (!n.dataset.key) seen.set(n.className, i + 1);
    n.__slot = n.dataset.key ? "k" + n.dataset.key : n.className + "#" + i;
    n.__built = look + "\0" + unticked(wholeMarkup(n.outerHTML));
  }
}
// hold — the browser has no scroll anchoring of its own (lent.js takeMedia)
export function mergeFeed(live, inner, cards, hold) {
  if (inner.hasAttribute("aria-live")) live.setAttribute("aria-live", "polite"); else live.removeAttribute("aria-live");
  const had = new Map();
  for (const o of live.children) if (o.__slot && !cards.includes(o)) had.set(o.__slot, o);
  const want = [...inner.childNodes];
  stamp(want);
  want.forEach((n, i) => {
    if (n.kept) { want[i] = n.kept; had.delete(n.kept.__slot); return; }
    const o = had.get(n.__slot);
    if (o && o.__built === n.__built && sameMedia(n, o)) { adopt(o, n); want[i] = n.__at = o; had.delete(n.__slot); }
  });
  takeMedia([...want.filter((n) => n.parentNode !== live), ...cards], had, hold);
  const keep = new Set([...want, ...cards]);
  for (const o of [...live.childNodes]) if (!keep.has(o)) o.remove();
  let at = live.firstChild;
  for (const n of want) {
    if (n === at) at = at.nextSibling;
    else live.insertBefore(n, at);
  }
  for (let i = cards.length - 1, next = null; i >= 0; next = cards[i--]) {
    if (cards[i].parentNode !== live || cards[i].nextSibling !== next) live.insertBefore(cards[i], next);
  }
  settle();
}
