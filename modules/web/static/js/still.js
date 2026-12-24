// The list and the header are built anew on every snapshot, and most of what they say stays the same. A write of what is
// already there is still a change of the page: the browser restyles everything a rule may tie to the changed node (Clean's
// :has() rules reach most of the page), and the next read of a size waits for it. So: write only what differs. No imports:
// Clean's code takes it too, and its tests load that outside a page.
export const setAttr = (n, k, v) => { if (v == null) n.removeAttribute(k); else if (n.getAttribute(k) !== v) n.setAttribute(k, v); };

// For a node a theme rewrites after the core drew it (a number cut off, a label put in a span): what is on the page no
// longer equals what was drawn, so what it was drawn from is kept beside the node. True — it was drawn from the same key,
// leave it; false — draw it now (the key is remembered). The core's keys begin with the look (dom.js lookSig): another
// theme gets the node drawn for it
const drawn = new WeakMap();
export function already(n, key) {
  if (drawn.get(n) === key) return true;
  drawn.set(n, key);
  return false;
}
