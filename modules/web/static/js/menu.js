// The "More" menu: dangerous and secondary actions — kept away from the main action. A real menu:
// aria-haspopup, role=menu / menuitem, arrow keys, Home/End, Esc returns focus to the button, a click outside closes it.
// The page redraws the header on every snapshot, so the open menu is remembered here, not in the node.
import { el } from "./dom.js";
import { render, renderPane } from "./state.js";
import { t } from "./i18n.js";

// the menus of the chat pane (the header's, the model and the parallel ones under the input field) redraw only the chat;
// any other menu — a row of the list on the left, the Settings — sits outside it and needs the full redraw; keys — the
// menu pressed and the one open before it (a press on another menu's button is inside a .menu-wrap: no close() ran)
const redraw = (...keys) => {
  const ks = keys.filter(Boolean);
  return ks.length && ks.every((k) => /^(head|model|effort|par):/.test(k)) ? renderPane() : render();
};

let openKey = null;       // which menu is open
let focusIdx = -1;        // the focused item: after a redraw focus returns to it
let justOpened = false;   // the entrance animates once, not on every snapshot redraw
let bound = false;
let query = "";           // what the open menu's search field holds (a menu with `search`); it starts empty with every opening
let fresh = false;        // the menu was just opened and nothing is focused yet: a search field that appears now (the list was still loading) gets the cursor
let typing = false;       // the cursor is in the search field: a redraw puts it back there (the field is a new node each time)

// what the search field of the menu under this key holds now ("" for a menu that is not open)
export const menuQuery = (key) => (openKey === key ? query : "");

function close(refocus) {
  const key = openKey;
  openKey = null;
  focusIdx = -1;
  query = "";
  typing = false;
  fresh = false;
  redraw(key);
  if (refocus) document.querySelector(`.menu-btn[data-key="${CSS.escape(key)}"]`)?.focus();
}

function bind() {
  if (bound) return;
  bound = true;
  document.addEventListener("pointerdown", (e) => { if (openKey && !e.target.closest(".menu-wrap")) close(false); });
  // Esc with the menu open closes the menu and nothing else (otherwise it would also stop the session's turn)
  window.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !openKey) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    close(true);
  }, true);
}

// items: {label, onClick, title?, checked?, disabled?} — an item (checked — a tick: menuitemcheckbox; disabled — visible,
// focusable and has a tooltip with the reason, but a click does nothing); {text} — an explanation without an action;
// {sep: true} — a separator; cls on any of them — the node's class (an item hidden by its style is skipped by the arrow keys);
// pin: {on, title, onClick} on an item — a push-pin beside it (the menu stays open, the pin is not in the arrow-key order);
// search: a placeholder — a search field on top: the menu is opened with the cursor in it, the caller filters the items
// by menuQuery(key) (the field is drawn anew with every redraw, its text and cursor are kept here)
export function moreMenu(key, items, label = t("web.menu.more"), { up = false, focusChecked = false, search = "" } = {}) {
  bind();
  const wrap = el("div", "menu-wrap");
  const open = openKey === key;
  const btn = el("button", "btn quiet menu-btn", label);
  btn.type = "button";
  btn.dataset.key = key;
  btn.setAttribute("aria-haspopup", "menu");
  btn.setAttribute("aria-expanded", String(open));
  btn.addEventListener("click", () => {
    const before = openKey;
    openKey = open ? null : key;
    justOpened = !open;
    query = "";
    fresh = !open;
    typing = !open && !!search;
    focusIdx = open || search ? -1 : !focusChecked ? 0   // focusChecked — a pick from a list: focus goes to the chosen one
      : Math.max(0, items.filter((it) => !it.text && !it.sep).findIndex((it) => it.checked));
    redraw(key, before);
  });
  wrap.append(btn);
  if (!open) return wrap;
  const menu = el("div", "menu" + (up ? " up" : "") + (justOpened ? " enter" : ""));   // up — above the button (the row is at the bottom)
  justOpened = false;
  menu.setAttribute("role", "menu");
  menu.setAttribute("aria-label", label);
  const acts = [];
  let box = null;
  if (search) {
    box = el("input", "menu-search");
    box.type = "search";
    box.placeholder = search;
    box.value = query;
    box.setAttribute("aria-label", search);
    box.autocomplete = "off";
    box.addEventListener("input", () => { query = box.value; typing = true; redraw(key); });
    box.addEventListener("focus", () => { typing = true; focusIdx = -1; });
    box.addEventListener("blur", () => queueMicrotask(() => { if (box.isConnected) typing = false; }));   // a redraw removes the node: that is not leaving the field
    menu.append(box);
    if (fresh) { typing = true; fresh = false; }
  }
  for (const it of items) {
    const cls = it.cls ? " " + it.cls : "";
    if (it.sep) { const s = el("div", "menu-sep" + cls); s.setAttribute("role", "separator"); menu.append(s); continue; }
    if (it.text) { const t = el("div", "menu-text" + cls, it.text); t.setAttribute("role", "presentation"); menu.append(t); continue; }
    const b = el("button", "menu-item" + (it.checked !== undefined ? " check" : "") + cls, it.label);
    b.type = "button";
    b.tabIndex = -1;
    b.setAttribute("role", it.checked !== undefined ? "menuitemcheckbox" : "menuitem");
    if (it.checked !== undefined) b.setAttribute("aria-checked", String(!!it.checked));
    if (it.title) b.title = it.title;
    if (it.disabled) b.setAttribute("aria-disabled", "true");
    const at = acts.length;
    b.addEventListener("click", () => { if (it.disabled) return; close(false); it.onClick(); });
    b.addEventListener("focus", () => { focusIdx = at; typing = false; fresh = false; });
    acts.push(b);
    if (!it.pin) { menu.append(b); continue; }
    const rowEl = el("div", "menu-row" + cls), pin = el("button", "menu-pin" + (it.pin.on ? " on" : ""));
    pin.type = "button";
    pin.tabIndex = -1;
    pin.title = it.pin.title;
    pin.dataset.model = it.pin.id;
    pin.setAttribute("aria-label", it.pin.title);
    pin.setAttribute("aria-pressed", String(!!it.pin.on));
    pin.append(it.pin.icon());
    pin.addEventListener("click", (e) => { e.stopPropagation(); e.preventDefault(); it.pin.onClick(); });
    rowEl.append(b, pin);
    menu.append(rowEl);
  }
  menu.addEventListener("keydown", (e) => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (e.key === "Tab") return close(false);   // Tab moves on through the page, the menu closes
    if (!step && (e.key !== "Home" && e.key !== "End" || e.target === box)) return;   // Home and End in the field move its cursor
    const seen = acts.filter((b) => b.getClientRects().length), at = seen.indexOf(acts[focusIdx]);
    if (!seen.length) return;
    const to = step ? (Math.max(at, step > 0 ? -1 : 0) + step + seen.length) % seen.length : e.key === "Home" ? 0 : seen.length - 1;
    e.preventDefault();
    seen[to]?.focus();
  });
  // the header's menu is a sheet on a phone in Clean (clean.css): this layer takes the press beside it, so it closes the
  // sheet and reaches nothing under the finger (the dimming is only the sheet's shadow). Elsewhere the style hides it
  if (key.startsWith("head:")) {
    const dim = el("div", "menu-dim");
    dim.addEventListener("click", (e) => { e.stopPropagation(); close(false); });
    dim.addEventListener("contextmenu", (e) => e.preventDefault());
    wrap.append(dim);
  }
  wrap.append(menu);
  // the menu is aligned to the button's right edge; if the button wrapped to the start of the line and there is no room
  // on the left, open it to the right of the button (in a narrow window the menu went under the side panel and its items were clipped)
  requestAnimationFrame(() => {
    const pane = wrap.closest("main") || document.body;
    const m = menu.isConnected && menu.getBoundingClientRect(), p = pane.getBoundingClientRect();
    // a right-to-left page aligns it to the button's left edge (inset-inline-end): there the overflow is on the right
    if (m && (getComputedStyle(menu).direction === "rtl" ? m.right > p.right : m.left < p.left)) menu.classList.add("from-left");
  });
  // the node is not on the page yet; an item hidden by its style (the head's switches on a wide screen) cannot take the focus: the first one shown does
  if (box && typing) queueMicrotask(() => { box.focus(); box.setSelectionRange(box.value.length, box.value.length); });
  else if (focusIdx >= 0) queueMicrotask(() => {
    const want = acts[Math.min(focusIdx, acts.length - 1)];
    (want?.getClientRects().length ? want : acts.find((b) => b.getClientRects().length))?.focus();
  });
  return wrap;
}
