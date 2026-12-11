// The CLI installation and the account/profile are independent. The server discovers and validates choices.
import { el } from "./dom.js";
import { post } from "./api.js";
import { S } from "./state.js";
import { t } from "./i18n.js";
import { codexSection } from "./codex.js";
import { accountsSection } from "./accounts.js";
import { settingRow } from "./settingrow.js";
import { keepOpen } from "./keepopen.js";
import { plate, balanceLines } from "./limbar.js";

const names = { claude: "Claude", codex: "Codex", agy: "Antigravity", opencode: "OpenCode" };
const installHints = { claude: "web.engines.how_claude", codex: "web.engines.how_codex",
  agy: "web.engines.how_agy", opencode: "web.engines.how_opencode" };
const keys = {
  hint: "web.engine_settings.hint", loading: "web.engine_settings.loading", unavailable: "web.engine_settings.unavailable",
  refresh: "web.engine_settings.refresh", installed: "web.engine_settings.installed", missing: "web.engine_settings.missing",
  unknown: "web.engine_settings.unknown", path: "web.engine_settings.path", real_path: "web.engine_settings.real_path",
  version: "web.engine_settings.version", fixed: "web.engine_settings.fixed", installation: "web.engine_settings.installation",
  auto: "web.engine_settings.auto", unverified: "web.engine_settings.unverified", pending: "web.engine_settings.pending",
  profile: "web.engine_settings.profile", active_profile: "web.engine_settings.active_profile", config: "web.engine_settings.config",
  credentials: "web.engine_settings.credentials", auth: "web.engine_settings.auth", auth_unknown: "web.engine_settings.auth_unknown",
  auth_known: "web.engine_settings.auth_known", auth_saved: "web.engine_settings.auth_saved", auth_out: "web.engine_settings.auth_out",
  auth_lost: "web.engine_settings.auth_lost", auth_profile_out: "web.engine_settings.auth_profile_out",
  limits: "web.engine_settings.limits", login_claude: "web.engine_settings.login_claude", login_agy: "web.engine_settings.login_agy",
  login_opencode: "web.engine_settings.login_opencode"
};
const tr = (k) => t(keys[k] || keys.unknown);
let data, loading = false, unavailable = false, saving = false, note = "", sig = "";

function row(label, value) {
  const d = el("div", "engine-fact");
  d.append(el("span", "ac-muted", tr(label)), el("span", "engine-value", value || tr("unknown")));
  return d;
}

// Use the existing allowlisted rows by key, not by "place": a server before this page still advertises them in General.
// The wire contract and the saved config stay exactly the same, including the sandbox warning on the folder.
const claudeKeys = new Set(["claude_config_dir", "fork_subagents"]);
export const engineSetting = (r) => claudeKeys.has(r.key);
let claudeFields = null;
function claudeSettings() {
  const rows = (S.snap?.settings || []).filter(engineSetting);
  const key = JSON.stringify(rows.map(({ value, ...r }) => r));
  if (!claudeFields || claudeFields.key !== key) {
    const node = el("div", "engine-profile-fields");
    const more = el("details", "set-more");
    keepOpen(more, "engine:claude");
    const deep = el("div", "feed-opts");
    more.append(el("summary", null, t("web.settings.advanced")), deep);
    const fields = rows.map((r) => {
      const field = settingRow(r);
      (r.advanced ? deep : node).append(field.node);
      return field;
    });
    if (deep.children.length) node.append(more);
    claudeFields = { key, node, fields };
  }
  rows.forEach((r, i) => claudeFields.fields[i].set(r.value));
  return claudeFields.node;
}

function refreshClaudeAccounts(card) {
  const box = card.querySelector(".engine-accounts");
  if (!box) return;
  // The old tab was redrawn even when the snapshot was unchanged (probe progress/errors are local).
  // accountsSection keeps the gateway control itself across redraws, including its in-flight note.
  box.replaceChildren(...(S.snap?.accounts !== null ? [
    el("h4", "set-sub", t("web.settings.tab.accounts")), accountsSection()
  ] : []));
}

async function load(wrap) {
  if (loading) return;
  loading = true;
  try {
    const r = await fetch("/api/engines/settings", { cache: "no-store" });
    const got = r.ok ? await r.json() : null;
    unavailable = !got?.engines;
    data = got?.engines;
  } catch {
    unavailable = true;
  } finally {
    loading = false;
    sig = "";
    refreshEngines(wrap);
  }
}

function selector(wrap, p, info) {
  const candidates = info?.candidates || [];
  const selectable = candidates.filter((r) => r.selectable);
  if (!info || (!selectable.length && !info.selected)) return null;
  const d = el("div", "engine-choice"), label = el("label", "ac-muted", tr("installation"));
  const select = el("select");
  select.setAttribute("aria-label", names[p] + " · " + tr("installation"));
  select.dataset.engine = p;
  const auto = el("option", null, tr("auto"));
  auto.value = "";
  select.append(auto);
  for (const r of candidates) {
    const o = el("option", null, r.path + (r.version ? " · " + r.version : " · " + tr("unverified")));
    o.value = r.id;
    o.disabled = !r.selectable;
    select.append(o);
  }
  if (info.selected && !candidates.some((r) => r.id === info.selected)) {
    const o = el("option", null, info.selected_path + " · " + tr("unverified"));
    o.value = info.selected;
    o.disabled = true;
    select.append(o);
  }
  select.disabled = !!info.fixed || saving;
  select.value = info.selected || "";
  select.onchange = async () => {
    saving = true;
    select.blur();
    select.disabled = true;
    const result = await post("/api/engines/select", { provider: p, id: select.value || null });
    note = result.error || tr("pending");
    saving = false;
    await load(wrap);
  };
  label.append(select);
  d.append(label);
  if (info.selected && !selectable.some((r) => r.id === info.selected) && !info.fixed)
    d.append(el("p", "ac-note", tr("unverified")));
  else if (info.pending && !info.fixed) d.append(el("p", "ac-note", tr("pending")));
  return d;
}

function engineCard(wrap, p, info) {
  const card = el("section", "engine-settings-card");
  card.dataset.engine = p;
  const installed = info?.installed ?? S.snap?.engines_installed?.[p];
  const head = el("div", "ac-head");
  head.append(el("h3", null, names[p]), el("span", "ac-badge", tr(installed === true ? "installed" : installed === false ? "missing" : "unknown")));
  card.append(head);
  if (info) {
    card.append(row("path", info.path));
    if (info.real_path && info.real_path !== info.path) card.append(row("real_path", info.real_path));
    card.append(row("version", info.version));
    if (info.fixed) card.append(el("p", "ac-note", tr("fixed")));
    else if (info.candidates?.length && !info.candidates.some((r) => r.selectable)) card.append(el("p", "ac-note", tr("unverified")));
    const field = selector(wrap, p, info);
    if (field) card.append(field);
    for (const k of ["profile", "active_profile", "config", "credentials"]) {
      if (info[k] && !(k === "active_profile" && info[k] === info.profile)) card.append(row(k, info[k]));
    }
  } else {
    card.append(row("path", null), row("version", null));
  }
  if (p === "claude") card.append(claudeSettings());
  // The account controls and the live limit readings of the old Codex tab are preserved.
  if (p === "codex" && S.snap?.codex) {
    card.append(codexSection());
    if (installed === false) card.append(el("p", "ac-note", t(installHints[p])));
  } else {
    card.append(row("auth", tr("auth_" + (info?.auth || "unknown"))));
    const lim = plate(p, S.snap?.provider_limits?.[p], Date.now() / 1000);
    card.append(row("limits", lim.title || lim.short));
    if (p === "opencode") for (const b of balanceLines()) card.append(el("p", "ac-sum", b.text));
    if (installed === false) card.append(el("p", "ac-note", t(installHints[p])));
    else if (p === "agy" || p === "opencode") card.append(el("p", "ac-note", tr("login_" + p)));
    if (p === "claude") {
      card.append(el("p", "ac-note", tr("login_claude")));
      card.append(el("div", "engine-accounts"));
    }
  }
  return card;
}

export function enginesSection() {
  const wrap = el("div", "engine-settings");
  sig = "";
  load(wrap);
  return wrap;
}

export function refreshEngines(wrap) {
  const next = JSON.stringify([data, loading, unavailable, saving, note, S.snap?.codex, S.snap?.engines_installed,
    S.snap?.provider_limits, S.snap?.opencode_balance, S.snap?.limits, (S.snap?.settings || []).filter(engineSetting)]);
  const active = document.activeElement;
  if (saving || wrap.contains(active) && active?.matches("input[type=text], select, textarea")) return;
  if (next === sig) {
    const claude = wrap.querySelector('.engine-settings-card[data-engine="claude"]');
    if (claude) refreshClaudeAccounts(claude);
    return;
  }
  sig = next;
  const actions = el("div", "ac-head");
  const refresh = el("button", "btn quiet small", tr("refresh"));
  refresh.type = "button";
  refresh.disabled = loading;
  refresh.onclick = () => { load(wrap); refresh.disabled = true; };
  actions.append(el("p", "ac-note", loading ? tr("loading") : unavailable ? tr("unavailable") : tr("hint")), refresh);
  const cards = el("div", "engine-settings-grid");
  for (const p of Object.keys(names)) cards.append(engineCard(wrap, p, data?.[p]));
  refreshClaudeAccounts(cards.querySelector('.engine-settings-card[data-engine="claude"]'));
  wrap.replaceChildren(actions, ...(note ? [el("p", "ac-note", note)] : []), cards);
}
