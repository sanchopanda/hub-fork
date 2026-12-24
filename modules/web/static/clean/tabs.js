// The "All | Now" chips over the list of sessions, a part of the Clean theme (clean.js). on() — is it chosen; counted() — its
// "Counts in the list" option.
export function mountTabs(on, counted) {
  // "All · 38" → "All" and a "38" badge; the "Counts in the list" option off (the default) — the tab keeps its word alone: a count
  // of everyone is decoration next to the red "waiting for you" number on a row. What the core wrote (__said, sidebar.js activeBar)
  // stays beside the button: the core writes it again only when it changes, and the option may be turned on in between
  const splitTabs = () => {
    const bar = document.getElementById("active-bar");
    if (!bar || !on()) return;
    const counts = counted();
    for (const b of bar.querySelectorAll(":scope > button")) {
      const badge = b.querySelector(".c-n");
      if (badge) { if (!counts) b.replaceChildren(document.createTextNode(b.firstChild?.textContent || "")); continue; }
      const m = /^(.*?)\s*·\s*(\d+)$/.exec(b.__said || b.textContent || "");
      if (!m || (!counts && b.textContent === m[1])) continue;   // the word already stands alone
      if (!counts) { b.replaceChildren(document.createTextNode(m[1])); continue; }
      const n = document.createElement("span");
      n.className = "c-n";
      n.textContent = m[2];
      b.replaceChildren(document.createTextNode(m[1]), n);
    }
  };
  return { splitTabs };
}
