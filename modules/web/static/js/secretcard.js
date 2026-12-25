// The value field of a secret card (core/secretcard.py, modules/web/secretcardweb.py): a session asked for a key with
// `hub secret ask`, the owner types the value here and it goes into the hub's vault — POST /api/secrets/card, one request
// straight to the page's process. The value and the login live only in these fields' nodes: no draft, no answer queue, no
// localStorage, never moved into the message field (dock.js typed() skips the .secret-field); the card's answer the core
// records names the secret, never the value. Only on a way that carries values (GET /api/secrets `values`: this computer —
// the home network through a gate included —, the tailnet) is there a field; elsewhere the card says where to type it,
// and its button "Won't give it" works as on any card. A new secret takes an optional login; for a name already in the
// vault an empty login keeps the previous one. Pasted text is checked as copied: JSON is squeezed into one line, a text of
// several lines or longer than the vault keeps is refused before the field could cut it.
import { el } from "./dom.js";
import { post } from "./api.js";
import { t } from "./i18n.js";

const MIN = 4, MAX = 4096;     // modules/secrets/vault.VALUE_MIN, VALUE_MAX
const focused = new Set();     // cards whose field took the cursor once: a later redraw does not take it from the owner
let gate = null;               // GET /api/secrets once per page load: {values, on, cards_done}

// -> the state, or null when the request failed (not kept: the next look asks again)
function info() {
  if (!gate) {
    const p = fetch("/api/secrets", { headers: { "X-Hub": "1" } }).then((r) => (r.ok ? r.json() : null)).catch(() => null)
      .then((g) => {
        if (!g && gate === p) gate = null;
        return g;
      });
    gate = p;
  }
  return gate;
}

function field(type, label, cls) {
  const i = el("input", cls);
  i.type = type;
  i.autocomplete = "off";
  i.spellcheck = false;
  i.setAttribute("autocapitalize", "off");
  i.setAttribute("autocorrect", "off");
  i.setAttribute("aria-label", label);
  return i;
}

function row(label, node) {
  const r = el("div", "sc-row");
  r.append(el("span", "sc-label", label), node);
  return r;
}

// what a paste becomes: null — let the browser paste it; {text} to put in instead; {refused} — nothing goes in
export function pasted(raw) {
  const text = String(raw ?? "").replace(/[\r\n]+$/, "");
  const tooBig = { refused: t("web.secretcard.too_big", { min: MIN, max: MAX }) };
  if (/[\r\n]/.test(text.trim())) {
    try {
      const one = JSON.stringify(JSON.parse(text));
      if (one.length >= MIN && one.length <= MAX) return { text: one, note: t("web.secretcard.json") };
    } catch { /* not JSON: several lines the vault cannot keep */ }
    return tooBig;
  }
  return text.length > MAX ? tooBig : null;
}

export function secretField(f, asker, req, block) {
  const box = el("div", "secret-field");
  box.dataset.item = block.item;
  const load = () => info().then((g) => draw(box, f, asker, req, block, g, load));
  load();
  return box;
}

function draw(box, f, asker, req, block, g, load) {
  box.replaceChildren();
  if (!g) {
    const again = el("button", "btn small", t("web.secretcard.retry"));
    again.type = "button";
    again.addEventListener("click", load);
    box.append(el("p", "error-text", t("web.secretcard.unreachable")), again);
    return;
  }
  if (!g.on || !g.values) {
    box.append(el("p", "sc-remote", t(!g.on ? "web.secretcard.off" : "web.secrets.no_values_remote")));
    return;
  }
  const err = el("p", "error-text"), note = el("p", "sc-note");
  err.setAttribute("role", "alert");
  const login = field("text", t("web.secretcard.login"), "sc-login");
  const value = field("password", t("web.secretcard.value"), "sc-value");
  value.autocomplete = "new-password";   // as the tab's value fields: browsers ignore "off" on a password field
  const eye = el("button", "btn small sc-eye", t("web.secretcard.show"));   // to check what was pasted
  eye.type = "button";
  eye.addEventListener("click", () => {
    value.type = value.type === "password" ? "text" : "password";
    eye.textContent = t(value.type === "password" ? "web.secretcard.show" : "web.secretcard.hide");
  });
  const save = el("button", "btn primary sc-save", t("web.secretcard.save"));
  save.type = "button";
  let json = false, busy = false;
  const check = () => {
    const v = value.value;
    note.textContent = v !== v.trim() ? t("web.secretcard.spaces") : json ? t("web.secretcard.json") : "";
    save.disabled = busy || v.length < MIN || v.length > MAX;
  };
  value.addEventListener("paste", (e) => {
    const got = pasted(e.clipboardData?.getData("text"));
    if (!got) return;
    e.preventDefault();
    if (!got.refused) {
      value.value = got.text;
      value.dispatchEvent(new Event("input", { bubbles: true }));   // counted as typed: an update waits (api.js unsaved)
      json = !!got.note;
    }
    err.textContent = got.refused || "";
    check();
  });
  value.addEventListener("input", () => { json = false; err.textContent = ""; check(); });
  // Enter saves; without preventDefault it would submit the card's form, whose button is "Won't give it"
  for (const x of [login, value]) {
    x.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || e.isComposing) return;
      e.preventDefault();
      if (!save.disabled) save.click();
    });
  }
  const valueRow = el("div", "sc-value-row");
  valueRow.append(value, eye);
  const btns = el("div", "btns sc-btns");
  btns.append(save);
  box.append(row(t("web.secretcard.login"), login), row(t("web.secretcard.value"), valueRow), note, err, btns);
  check();
  let rev;   // after a refusal "changed meanwhile": the version now, the next press writes over it
  save.addEventListener("click", async () => {
    busy = true;
    err.textContent = "";
    check();
    const body = { session: asker, request_id: req.request_id, value: value.value };
    if (login.value) body.login = login.value;
    if (rev !== undefined) body.rev = rev;
    const res = await post("/api/secrets/card", body);
    busy = false;
    if (!res.error) return done(f, box, [login, value]);
    if (typeof res.data?.rev === "string") rev = res.data.rev;
    err.textContent = res.error;
    check();
  });
  // the server fell between the vault and the fact (or the page lost the answer): the card finishes itself, no value
  if ((g.cards_done || []).includes(req.request_id)) {
    post("/api/secrets/card", { session: asker, request_id: req.request_id }).then((res) => {
      if (!res.error) done(f, box, [login, value]);
    });
  }
  takeCursor(f, value, req.request_id);
}

// the cursor goes into the value once, unless the owner is typing a message (a paste there would go to the chat)
function takeCursor(f, value, rid, later = false) {
  if (focused.has(rid)) return;
  const msg = document.getElementById("msg");
  if (!f.isConnected) {   // drawn before the card is on screen: once more after it is
    if (!later) requestAnimationFrame(() => takeCursor(f, value, rid, true));
    return;
  }
  if (msg && msg.value) return;
  focused.add(rid);
  value.focus({ preventScroll: true });
}

// the card folds as an answered one: a sent card shows only its line (.sent-line, dock.css), here the saved one
function done(f, box, inputs) {
  for (const x of inputs) x.value = "";
  box.replaceChildren();
  if (!f.querySelector(".sc-done")) {
    const line = el("p", "sent-line sc-done", t("web.secretcard.saved"));
    line.setAttribute("role", "status");
    f.append(line);
  }
  f.classList.add("sent");
  gate = null;   // the next card asks again: cards_done changed
}
