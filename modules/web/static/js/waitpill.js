import { $, el, lookSig } from "./dom.js";
import { go } from "./dialogs.js";
import { t } from "./i18n.js";
import { already, setAttr } from "./still.js";

// the pill in the search row, before ☰: a red "Waiting for you · N" — shown when someone is stopped without you, hidden
// otherwise. A click goes to the first such session. There is no green "To review" pill (unread only) any more: unread
// is visible as a dot on the row and in "Now". waiting — the sessions that wait for the owner (sidebar.js waitsOwner)
export function attentionPill(waiting) {
  const p = $("wpill"), label = t("web.sidebar.pill_waiting"), text = `${label}: ${waiting.length}`;
  if (!p) return;
  p.hidden = !waiting.length;
  if (!waiting.length) return;
  if (!already(p, lookSig() + text)) {
    p.className = "wpill alarm";
    p.replaceChildren(el("span", "wl", label), el("span", "ws", "·"), el("b", "wn", String(waiting.length)));   // a narrow header hides the label, the number stays
    p.setAttribute("aria-label", text);
  }
  p.onclick = () => go(waiting[0].name);
  setAttr(p, "title", `${label}: ${waiting.map((s) => s.name).join(", ")}`);
}
