// The feed's pictures and videos are the same nodes across redraws (feed.js pic, player). Kept after their chat is left, such
// a node kept the whole feed it stood in — a node holds its tree — so every chat visited with a picture in it stayed in the
// page's memory. A second after a chat is left its media are taken out of their old rows, and only the OFF_PAGE used last
// are kept, so that going back does not load them anew; a tab in the background keeps none.
import { building } from "./ahead.js";
import { S } from "./state.js";

const OFF_PAGE = 40;
export const pics = new Map();      // key → nodes
export const players = new Map();   // event seq → <video>

const letGo = (node) => {
  if (node.tagName !== "VIDEO") return;
  node.pause();
  node.removeAttribute("src");   // a video off the page keeps what it has buffered until it is told to let go
  node.load();
};
export function tidyMedia(most = OFF_PAGE) {
  if (building()) return tidySoon(most);
  const off = [];
  for (const [map, key, list] of [...[...pics].map(([k, l]) => [pics, k, l]), ...[...players].map(([k, v]) => [players, k, [v]])])
    if (!list.some((n) => n.isConnected)) off.push([map, key, list]);
  off.forEach(([map, key, list], i) => {
    for (const n of list) n.remove();
    if (i >= off.length - most) return;
    map.delete(key);
    list.forEach(letGo);
  });
}
// also called by the feed when it holds many (feed.js pic): the rows of a chat open for days leave its feed one by one
let soon = 0;
export const tidySoon = (most) => { clearTimeout(soon); soon = setTimeout(tidyMedia, 1000, most); };
addEventListener("hashchange", () => tidySoon());
document.addEventListener("visibilitychange", () => { if (document.hidden && S.snap) tidyMedia(0); });
