// where a tall message is cut, px from its top: after the last block that fits the budget, and the whole lines of the next
// paragraph when at least two fit — as in the app, the fold does not end on half a line or two and a half lines
export function cutAt(box, budget) {
  const top = box.getBoundingClientRect().top, lineOf = (n) => parseFloat(getComputedStyle(n).lineHeight) || 24;
  let cut = 0;
  // a list goes item by item; a paragraph or an item is cut on whole lines; a block that does not fit ends the walk
  const walk = (blocks) => {
    for (const b of blocks) {
      const r = b.getBoundingClientRect();
      if (r.bottom - top <= budget) { cut = r.bottom - top; continue; }
      if (b.tagName === "UL" || b.tagName === "OL") return walk(b.children);
      const lines = b.tagName === "P" || b.tagName === "LI" ? Math.floor((budget - (r.top - top)) / lineOf(b)) : 0;
      if (lines >= 2) cut = r.top - top + lines * lineOf(b);
      return true;
    }
  };
  walk(box.firstElementChild?.children || []);
  // a short first paragraph before a long table or code: not one line and "more", the budget on whole lines
  if (cut < budget / 2) cut = Math.max(3, Math.floor(budget / lineOf(box))) * lineOf(box);
  return Math.ceil(cut);
}
