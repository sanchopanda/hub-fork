// "Asleep or failed" at the end of the list: a group folded by default. On a hub of hundreds of sessions its rows were two
// thirds of the page's nodes, built anew on every event for nobody to see — megabytes of garbage a second, which a tab left
// open for a day grew to hundreds of megabytes on. Folded, it is its heading alone; opening it draws the rows in the same step.
import { chevron, el } from "./dom.js";
import { CLOSED } from "./i18n.js";

// The group opens by itself for a session in it that is open, and for a search (why: which one it is for). Folded by hand
// it stays folded for that one
let foldedFor = null, openFor = null;
export function restOpen(open, why) {
  openFor = why;
  return why === null ? open : foldedFor !== why;
}

// title — the heading's nodes after the chevron; open — restOpen(); fill() — its content; redraw() — the list anew
export function restGroup(title, open, fill, redraw) {
  const det = el("details", "resting"), sum = el("summary", "sgroup-h");   // the same look as group headings
  det.open = open;
  sum.append(chevron(open), ...title);
  det.append(sum);
  if (open) det.append(...fill());
  // the node lives on across redraws (reconcile.js): the handlers read the live one. The press opens it here and not in the
  // browser: "toggle" comes a task later, and the group would stand empty for a frame
  det.addEventListener("click", (e) => {
    if (e.target.closest?.("summary")?.parentElement !== det) return;
    e.preventDefault();
    det.open = !det.open;
    foldedFor = det.open ? null : openFor;
    const at = det.contains(document.activeElement);
    redraw();
    if (at && !det.contains(document.activeElement)) det.querySelector(":scope > summary")?.focus({ preventScroll: true });   // the heading is a new node now
  });
  det.addEventListener("toggle", () => {   // opened by something else than a press
    const c = det.querySelector(":scope > summary .chev");
    if (!c) return;   // taken into the group on the page, this one is left empty (reconcile.js)
    c.textContent = det.open ? "▾" : CLOSED;
    if (det.open) c.dataset.down = "1"; else delete c.dataset.down;
    if (det.open !== !!det.querySelector(":scope > ul")) redraw();
  });
  return det;
}
