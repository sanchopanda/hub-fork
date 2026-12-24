// The limits of the four engines, one row each at the top of the sidebar: name, a thin bar, the percent. The reset ("in 3 d 15 h")
// and the age of a stale reading are in the row's tooltip. The data is the core's board (snapshot.provider_limits: what each
// engine said last, core/limitsboard.py); nothing here warns or acts, it only shows. `plate` keeps the one-line text the model
// window and the cut card use.
import { el, lookSig, time } from "./dom.js";
import { already } from "./still.js";
import { clock } from "./clock.js";
import { S } from "./state.js";
import { locale, t } from "./i18n.js";
import { selectedProvider } from "./modelprovider.js";

const NAMES = { claude: "Claude", codex: "Codex", agy: "Antigravity", opencode: "OpenCode" };
const ORDER = ["claude", "codex", "agy", "opencode"];
const STALE = 1800;   // s: an older reading is dimmed and says how old it is
const GROUPS = { gemini: "Gemini", "3p": "Claude/GPT" };

function when(ts) {
  const d = new Date(ts * 1000), now = new Date();
  if (d.toDateString() === now.toDateString()) return t("web.limits.at_time", { time: time(ts) });
  return clock(ts, locale, { day: "numeric", month: "short" });
}
function left(ts, now) {
  const mins = Math.max(0, Math.round((ts - now) / 60));
  if (mins >= 2880) return t("web.limbar.in_d", { d: Math.floor(mins / 1440), h: Math.floor((mins % 1440) / 60) });
  if (mins >= 60) return t("web.limbar.in_h", { h: Math.floor(mins / 60), m: String(mins % 60).padStart(2, "0") });
  return t("web.limbar.in_m", { m: mins });
}
function ago(age) {
  const mins = Math.round(age / 60);
  if (mins < 60) return t("web.limbar.age", { min: mins });
  if (mins < 2880) return t("web.limbar.age_h", { h: Math.round(mins / 60) });
  return t("web.limbar.age_d", { d: Math.round(mins / 1440) });
}
const reset = (ts, now) => t("web.limbar.reset", { when: when(ts), left: left(ts, now) });
const tokens = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} M` : n >= 1e3 ? `${Math.round(n / 1e3)} k` : String(n));

function windowName(w) {
  const m = /^(gemini|3p)_(five_hour|seven_day)$/.exec(w.key);
  const win = (k) => (k === "five_hour" ? t("web.limbar.w_five_hour") : k === "seven_day" ? t("web.limbar.w_seven_day") : null);
  if (m) return `${GROUPS[m[1]]} · ${win(m[2])}`;
  return win(w.key) || w.label || w.key;
}

// the short name of a window for the row's second line: "5 h", "week", "Gemini · week"
function windowShort(w) {
  const m = /^(?:(gemini|3p)_)?(five_hour|seven_day)$/.exec(w.key);
  if (!m) return w.label || w.key;
  const win = m[2] === "five_hour" ? t("web.limbar.w5") : t("web.limbar.w7");
  return m[1] ? `${GROUPS[m[1]]} · ${win}` : win;
}

// one plate: {text, title, level, stale}; pure — the page and its tests call it with the row and the clock (seconds)
export function plate(provider, row, now) {
  const name = NAMES[provider] || provider;
  const wins = (row?.windows || []).map((w) => ({ ...w, gone: !!w.resets && w.resets <= now }));
  const age = row?.ts ? now - row.ts : null;
  const old = age !== null && age > STALE ? ago(age) : "";
  const err = row?.error ? t("web.limbar.error", { error: row.error }) : "";
  let text, level = "none";
  const lines = wins.map((w) => `${windowName(w)}: ${w.gone ? t("web.limbar.passed") : `${Math.round(w.used * 100)}%`}${!w.gone && w.resets ? `, ${left(w.resets, now)}` : ""}`);
  let pct = null, note = "", info = "";
  if (wins.length) {
    const live = wins.filter((w) => !w.gone), top = (live.length ? live : wins).reduce((a, b) => (b.used > a.used ? b : a));
    const used = top.gone ? null : Math.round(top.used * 100);
    level = used === null ? "ok" : used >= 80 ? "high" : used >= 60 ? "warn" : "ok";
    pct = used;
    info = top.gone ? `${windowShort(top)} · ${t("web.limbar.passed")}`
      : t(top.resets ? "web.limbar.row_reset" : "web.limbar.row_win", { window: windowShort(top), left: top.resets ? left(top.resets, now) : "" });
    text = `${name} ${used === null ? "—" : used + "%"}` + (!top.gone && top.resets ? ` · ${reset(top.resets, now)}` : "");
  } else if (row?.spend) {
    const day = row.spend.day.in + row.spend.day.out, week = row.spend.week.in + row.spend.week.out;
    note = t("web.limbar.spend", { tokens: tokens(day) });
    text = `${name} · ${note}`;
    lines.push(t("web.limbar.spend_week", { day: tokens(day), week: tokens(week) }));
    level = "ok";
  } else {
    note = t("web.limbar.none");
    text = `${name} · ${note}`;
  }
  if (old) text += ` · ${old}`;
  const short = text.startsWith(name) ? text.slice(name.length).replace(/^ · | /, "") : text;   // the same without the engine's name (the model window)
  const age_line = old ? t("web.limbar.stale", { age: old }) : "";
  return { text, short, name, pct, note, info, title: [age_line, ...lines, err].filter(Boolean).join("\n"), level, stale: !!old || !!err };
}

// what is left on the accounts of OpenCode's providers (the snapshot's opencode_balance, core/opencodeaccounts.py): lines
// "DeepSeek: ¥110.50", "OpenRouter: $12.30"; an ask that failed is "no data", never a zero
const SIGN = { USD: "$", CNY: "¥", EUR: "€" };
const money = (n, cur) => (SIGN[cur] ? `${SIGN[cur]}${n.toFixed(2)}` : `${n.toFixed(2)} ${cur}`.trim());
export function balanceLines() {
  return Object.values(S.snap?.opencode_balance || {}).map((b) => ({
    provider: b.label,
    text: !b.ok ? t("web.limbar.balance_none", { provider: b.label })
      : t("web.limbar.balance", { provider: b.label, left: money(b.left, b.currency) }),
  }));
}

// the strip at the top of the sidebar: a head with an arrow, then one plate per engine, whether or not it has said anything yet.
// Folded, it is one short line — the central hub's current engine. The fold is the browser's (a look, not a setting).
const FOLD = "hub.limbar.folded";
const folded = () => { try { return localStorage.getItem(FOLD) === "1"; } catch { return false; } };
// Older snapshots have the same process states, with parked/retired flags, but no explicit process/provider fields.
const live = (s) => s.process_live ?? (!s.parked && !s.retired && ["starting", "idle", "busy", "dialog"].includes(s.state));
const current = (s) => !live(s) ? null : s.current_provider !== undefined ? s.current_provider
  : s.info?.host || s.provider || (s.info?.model ? "claude" : null);

function summary(hub, board, now) {
  const p = hub && selectedProvider(hub, S.snap);
  if (!NAMES[p]) return { text: t("web.limbar.label"), title: "" };
  const pl = plate(p, board[p], now);
  if (p === "opencode") {
    const model = hub.model && hub.model !== "default" ? hub.model
      : hub.info?.host === p ? hub.info?.model || "" : "";
    const vendor = model.replace(/^opencode\//, "").split("/")[0];
    const b = S.snap?.opencode_balance?.[vendor];
    const note = b ? (!b.ok ? t("web.limbar.balance_none", { provider: b.label })
      : t("web.limbar.balance", { provider: b.label, left: money(b.left, b.currency) })) : t("web.limbar.none");
    return { text: `${pl.name} · ${note}`, title: pl.title };
  }
  return { text: pl.note ? `${pl.name} · ${pl.note}` : `${pl.name} ${pl.pct ?? "—"}${pl.pct === null ? "" : "%"}`, title: pl.title };
}

export function renderLimbar(host) {
  if (!host) return;
  const board = S.snap?.provider_limits;
  if (!board) { host.hidden = true; return; }
  host.hidden = false;
  host.setAttribute("aria-label", t("web.limbar.label"));
  const now = Date.now() / 1000;
  const have = S.snap?.engines_installed || {};   // only the engines whose program is on this machine (an older core: all four)
  const plates = ORDER.filter((p) => have[p] !== false).map((p) => ({ p, pl: plate(p, board[p], now) }));
  const shut = folded();
  const sessions = S.snap?.sessions || [];
  const counts = new Map();
  for (const s of sessions) if (live(s)) {
    const p = current(s);
    if (p) counts.set(p, (counts.get(p) || 0) + 1);
  }
  const sum = summary(sessions.find((s) => s.kind === "hub"), board, now);
  const head = el("button", "limhead");
  head.type = "button";
  head.setAttribute("aria-expanded", String(!shut));
  head.title = [t(shut ? "web.limbar.expand" : "web.limbar.collapse"), shut ? sum.title : ""].filter(Boolean).join("\n");
  head.append(el("span", "limarrow", shut ? "▸" : "▾"), el("span", "limsum", shut ? sum.text : t("web.limbar.label")));
  head.addEventListener("click", () => {
    try { localStorage.setItem(FOLD, shut ? "0" : "1"); } catch { /* a browser without storage keeps it until the reload */ }
    renderLimbar(host);
  });
  host.classList.toggle("folded", shut);
  const nodes = [head, ...(shut ? [] : plates.map(({ p, pl }) => {
    const b = el("div", "limplate");
    const n = counts.get(p) || 0, count = el("span", "limcount", String(n));
    count.title = t("web.limbar.session_count", { count: n });
    count.setAttribute("aria-label", count.title);
    b.append(el("span", "limn", pl.name), count);
    if (pl.note) {
      if (p !== "opencode" || !board[p]?.spend) b.append(el("span", "limnote", pl.note));
    } else {
      const bar = el("span", "limtrack"), fill = el("span", "limfill");
      fill.style.width = `${pl.pct ?? 0}%`;
      bar.append(fill);
      bar.setAttribute("role", "meter");
      bar.setAttribute("aria-label", pl.name);
      bar.setAttribute("aria-valuemin", "0");
      bar.setAttribute("aria-valuemax", "100");
      if (pl.pct !== null) bar.setAttribute("aria-valuenow", String(pl.pct));
      b.append(bar, el("span", "limp", pl.pct === null ? "—" : `${pl.pct}%`));
      if (pl.info) b.append(el("span", "limin", pl.info));
    }
    if (p === "opencode") for (const l of balanceLines()) b.append(el("span", "limbal", l.text));   // OpenCode has no limit: its accounts are what runs out
    b.dataset.provider = p;
    b.dataset.level = pl.level;
    if (pl.stale) b.classList.add("stale");
    if (pl.title) b.title = pl.title;
    return b;
  }))];
  // the strip is built on every snapshot and changes now and then: the same one stays on the page (still.js). The head's
  // handler reads only what its markup says (folded or not), so a node kept does what a new one would
  if (!already(host, lookSig() + nodes.map((n) => n.outerHTML).join(""))) host.replaceChildren(...nodes);
}
