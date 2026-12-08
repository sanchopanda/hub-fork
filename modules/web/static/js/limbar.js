// The limits of the four engines, one plate each (fork stage 3): "Claude 62% · resets Thu 09:00 (in 2 h 10 min)". The data is the
// core's board (snapshot.provider_limits: what each engine said last, core/limitsboard.py); nothing here warns or acts, it only shows.
import { el, time } from "./dom.js";
import { clock } from "./clock.js";
import { S } from "./state.js";
import { locale, t } from "./i18n.js";

const NAMES = { claude: "Claude", codex: "Codex", agy: "Antigravity", opencode: "OpenCode" };
const ORDER = ["claude", "codex", "agy", "opencode"];
const STALE = 600;   // s: older than this the plate says how old it is
const GROUPS = { gemini: "Gemini", "3p": "Claude/GPT" };

function when(ts) {
  const d = new Date(ts * 1000), now = new Date();
  if (d.toDateString() === now.toDateString()) return t("web.limits.at_time", { time: time(ts) });
  return clock(ts, locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}
function left(ts, now) {
  const mins = Math.max(0, Math.round((ts - now) / 60));
  if (mins >= 2880) return t("web.limbar.in_d", { d: Math.floor(mins / 1440), h: Math.floor((mins % 1440) / 60) });
  if (mins >= 60) return t("web.limbar.in_h", { h: Math.floor(mins / 60), m: String(mins % 60).padStart(2, "0") });
  return t("web.limbar.in_m", { m: mins });
}
const reset = (ts, now) => t("web.limbar.reset", { when: when(ts), left: left(ts, now) });
const tokens = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} M` : n >= 1e3 ? `${Math.round(n / 1e3)} k` : String(n));

function windowName(w) {
  const m = /^(gemini|3p)_(five_hour|seven_day)$/.exec(w.key);
  const win = (k) => (k === "five_hour" ? t("web.limbar.w_five_hour") : k === "seven_day" ? t("web.limbar.w_seven_day") : null);
  if (m) return `${GROUPS[m[1]]} · ${win(m[2])}`;
  return win(w.key) || w.label || w.key;
}

// one plate: {text, title, level, stale}; pure — the page and its tests call it with the row and the clock (seconds)
export function plate(provider, row, now) {
  const name = NAMES[provider] || provider;
  const wins = (row?.windows || []).map((w) => ({ ...w, gone: !!w.resets && w.resets <= now }));
  const age = row?.ts ? now - row.ts : null;
  const old = age !== null && age > STALE ? t("web.limbar.age", { min: Math.round(age / 60) }) : "";
  const err = row?.error ? t("web.limbar.error", { error: row.error }) : "";
  let text, level = "none";
  const lines = wins.map((w) => `${windowName(w)}: ${w.gone ? t("web.limbar.passed") : `${Math.round(w.used * 100)}%`}${!w.gone && w.resets ? `, ${reset(w.resets, now)}` : ""}`);
  if (wins.length) {
    const live = wins.filter((w) => !w.gone), top = (live.length ? live : wins).reduce((a, b) => (b.used > a.used ? b : a));
    const used = top.gone ? null : Math.round(top.used * 100);
    level = used === null ? "ok" : used >= 80 ? "high" : used >= 60 ? "warn" : "ok";
    text = `${name} ${used === null ? "—" : used + "%"}` + (!top.gone && top.resets ? ` · ${reset(top.resets, now)}` : "");
  } else if (row?.spend) {
    const day = row.spend.day.in + row.spend.day.out, week = row.spend.week.in + row.spend.week.out;
    text = `${name} · ${t("web.limbar.spend", { tokens: tokens(day) })}`;
    lines.push(t("web.limbar.spend_week", { day: tokens(day), week: tokens(week) }));
    level = "ok";
  } else text = `${name} · ${t("web.limbar.none")}`;
  if (old) text += ` · ${old}`;
  const short = text.startsWith(name) ? text.slice(name.length).replace(/^ · | /, "") : text;   // the same without the engine's name (the model window)
  return { text, short, title: [...lines, err].filter(Boolean).join("\n"), level, stale: !!old || !!err };
}

// the strip at the top of the sidebar: one plate per engine, whether or not it has said anything yet
export function renderLimbar(host) {
  if (!host) return;
  const board = S.snap?.provider_limits;
  if (!board) { host.hidden = true; return; }
  host.hidden = false;
  host.setAttribute("aria-label", t("web.limbar.label"));
  const now = Date.now() / 1000;
  host.replaceChildren(...ORDER.map((p) => {
    const pl = plate(p, board[p], now), b = el("div", "limplate", pl.text);
    b.dataset.provider = p;
    b.dataset.level = pl.level;
    if (pl.stale) b.classList.add("stale");
    if (pl.title) b.title = pl.title;
    return b;
  }));
}
