// Search and pins of a long list of models (the model window and the menu under the input field). The pins are the hub's
// setting (core/modelpins.py): the snapshot carries them (model_pins), a click goes to /api/engines/pin, every tab sees
// the same. A list is searchable from SEARCH_MIN models up, for any provider.
import { S, render } from "./state.js";
import { banner, post } from "./api.js";
import { t } from "./i18n.js";

export const SEARCH_MIN = 12;
export const searchable = (rows) => rows.length > SEARCH_MIN;

// the pins of one provider, in the order they were made
export const pinsOf = (provider) => S.snap?.model_pins?.[provider || "claude"] || [];

// rows {id, label}: those that hold every word of the query, as a substring, in the id or the label, any case
export function matching(rows, query) {
  const words = String(query || "").toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return rows;
  return rows.filter((m) => { const hay = `${m.id} ${m.label || ""}`.toLowerCase(); return words.every((w) => hay.includes(w)); });
}

// pinned rows first (in pin order), then the rest: [pinned, others]
export function split(rows, provider) {
  const pins = pinsOf(provider), by = new Map(rows.map((m) => [m.id, m]));
  const first = pins.map((id) => by.get(id)).filter(Boolean);
  return [first, rows.filter((m) => !pins.includes(m.id))];
}

// pin or unpin; until the snapshot with the new order comes, this tab shows the core's answer
export async function togglePin(provider, id) {
  const on = !pinsOf(provider).includes(id);
  const r = await post("/api/engines/pin", { provider: provider || "claude", model: id, on });
  if (r.error) { banner(r.error); return; }
  if (S.snap && r.data?.pins) S.snap.model_pins = r.data.pins;
  render();
}

// a push-pin, the drawing only
export function pinIcon() {
  const ns = "http://www.w3.org/2000/svg", s = document.createElementNS(ns, "svg"), p = document.createElementNS(ns, "path");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("aria-hidden", "true");
  s.setAttribute("class", "icon");
  p.setAttribute("d", "M16 9V4h1c.55 0 1-.45 1-1s-.45-1-1-1H7c-.55 0-1 .45-1 1s.45 1 1 1h1v5c0 1.66-1.34 3-3 3v2h5.97v7l1 1 1-1v-7H19v-2c-1.66 0-3-1.34-3-3z");
  s.append(p);
  return s;
}
export const pinTitle = (provider, id) => t(pinsOf(provider).includes(id) ? "web.engines.pin_off" : "web.engines.pin_on");

// the pin of a row in the model window: a button beside the model's
export function pinButton(provider, id, after) {
  const on = pinsOf(provider).includes(id), b = document.createElement("button");
  b.type = "button";
  b.className = "pin-btn" + (on ? " on" : "");
  b.tabIndex = -1;
  b.title = pinTitle(provider, id);
  b.setAttribute("aria-label", b.title);
  b.setAttribute("aria-pressed", String(on));
  b.dataset.model = id;
  b.append(pinIcon());
  b.addEventListener("click", (e) => { e.stopPropagation(); e.preventDefault(); togglePin(provider, id).then(after); });
  return b;
}
