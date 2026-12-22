// The model window (fork stage 2): provider, model and level as three rows, for one session. The provider's models and
// levels come from GET /api/engines (each engine lists its own); the choice goes through /api/session/model with the model
// string (core/engines.py: claude has no prefix, the others `<provider>/<model>`) and the level, the session is restarted
// with the same conversation. Nothing here chooses for the owner: the window opens on what the session has. The choice goes
// down to the executors the session raised (core/switch.py): the line under the rows says who follows, and for each one whose
// model the owner chose himself the window asks (keep / move), marked beforehand by its provider's limit.
import { el } from "./dom.js";
import { banner, post } from "./api.js";
import { t } from "./i18n.js";
import { S, render } from "./state.js";
import { plate, balanceLines } from "./limbar.js";
import { searchable, matching, split, pinButton } from "./modelpins.js";
import { parseModel, selectedProvider } from "./modelprovider.js";
export { parseModel } from "./modelprovider.js";

const NAMES = { claude: "Claude", codex: "Codex", agy: "Antigravity", opencode: "OpenCode" };
const ORDER = ["claude", "codex", "agy", "opencode"];
export const providerName = (p) => NAMES[p] || p;
// how to get an engine that is not on this machine: one line (shown as the hint of its button and its row in the menu)
export const installHint = (p) => ({ claude: t("web.engines.how_claude"), codex: t("web.engines.how_codex"),
  agy: t("web.engines.how_agy"), opencode: t("web.engines.how_opencode") })[p] || "";
// whether the engine's program is installed; unknown (an older core) — yes
export const isInstalled = (p) => S.snap?.engines_installed?.[p] !== false;
export const routeBlocked = (p) => p === "claude" && !(S.snap?.claude_routable ?? !S.snap?.commands?.codex);
// what the engine of the session said about itself (session.info) — unless it is the word of another engine: a session that was
// switched from Codex to Antigravity keeps Codex's model there until its new process starts (the core drops it too; an old state)
export function infoOf(s) {
  const info = s?.info, p = selectedProvider(s, S.snap);
  const reported = info?.host || s?.current_provider;
  return info && (!reported || reported === p) ? info : null;
}
// the level to take when nothing says which one the engine runs on: the middle one, else the first
export const levelDefault = (levels) => (levels.includes("medium") ? "medium" : levels[0] || "");
// Display names are localized; the selected value remains the engine's unchanged level id.
export function levelLabel(level) {
  switch (level) {
    case "low": return t("web.dock.effort_low");
    case "medium": return t("web.dock.effort_medium");
    case "high": return t("web.dock.effort_high");
    case "xhigh": return t("web.dock.effort_xhigh");
    case "max": return t("web.dock.effort_max");
    case "ultra": return t("web.dock.effort_ultra");
    default: return level;
  }
}
// the row of a list the running model is: the id itself, the id without the level the engine names in it (gemini-4-neon-low), or
// the alias inside a full id (claude-opus-5-5 — opus)
export function listedId(listed, run) {
  const base = String(run || "").replace(/^(codex|agy|opencode)\//, "");
  return (listed.find((m) => m.id === base) || listed.find((m) => base.startsWith(m.id + "-") && /^(low|medium|high|xhigh)$/.test(base.slice(m.id.length + 1)))
    || listed.find((m) => /^claude-/.test(base) && base.includes(m.id)))?.id || "";
}

// a model string as the core keeps it -> {provider, model}; an old extension string is read as what it meant
// the string the core takes for a provider and a model; the provider alone is its default model
export const modelString = (provider, model) => (provider === "claude" ? model || "default" : `${provider}/${model}`);

let cache = null;   // {at, data}: one list per minute is plenty, the server caches five
async function engines() {
  if (cache && Date.now() - cache.at < 60000) return cache.data;
  const r = await fetch("/api/engines", { headers: { "X-Hub": "1" } });
  if (!r.ok) throw new Error(String(r.status));
  cache = { at: Date.now(), data: await r.json() };
  return cache.data;
}
// the models of one provider for the menu under the input field (modelpicker.js): what the list holds now (null — not read yet).
// The first ask starts the reading and `again` is called when it is in, so the menu is drawn anew with the models
let asking = false;
export function modelsOf(provider, again) {
  if (cache?.data?.[provider]) { if (Date.now() - cache.at >= 60000) engines().then(again, () => {}); return cache.data[provider].models || []; }
  if (!asking) { asking = true; engines().then(again, () => {}).finally(() => { asking = false; }); }
  return null;
}

function row(label, ...kids) {
  const r = el("div", "eng-row");
  r.append(el("div", "eng-label", label), ...kids);
  return r;
}

// project: the window is for a project (stage 5): its default model and the cascade over its directions; s is then the project
// itself ({slug, name, model, effort}), the plan and the choice go to /api/project/…
export function openEnginePicker(s, project = false) {
  const label = s.name, planPath = project ? "/api/project/model_plan" : "/api/session/model_plan",
    planBody = project ? { project: s.slug } : { session: s.name }, setPath = project ? "/api/project/model" : "/api/session/model",
    setBody = project ? { project: s.slug } : { session: s.name };
  const run = project ? null : infoOf(s);
  const now = parseModel(s.model || run?.model), pick = { provider: project ? now.provider : selectedProvider(s, S.snap),
    model: now.model, effort: s.effort || run?.effort || "" };
  const ownProvider = pick.provider;   // the engine the session is on: only it has said what it runs
  const saved = s.model && routeBlocked(ownProvider) ? t("web.engines.saved_unroutable", { model: s.model }) : "";
  const dlg = el("dialog", "eng-dlg");
  dlg.setAttribute("aria-label", t("web.engines.title", { name: label }));
  const providers = el("div", "eng-choices"), models = el("div", "eng-models"), levels = el("div", "eng-choices");
  const search = el("input", "eng-search");   // a long list (more than SEARCH_MIN models, any provider): the models that hold the words
  search.type = "search";
  search.placeholder = search.title = t("web.engines.search");
  search.setAttribute("aria-label", search.placeholder);
  search.autocomplete = "off";
  search.hidden = true;
  search.addEventListener("input", () => draw());
  const modelBox = el("div", "eng-modelbox");
  modelBox.append(search, models);
  const status = el("div", "eng-status"), follow = el("div", "eng-follow"), apply = el("button", "btn", t("web.engines.apply")), cancel = el("button", "btn ghost", t("web.engines.cancel"));
  apply.type = cancel.type = "button";
  apply.disabled = !project;   // a session's window opens on the real model: until the list is in there is nothing to mark
  let data = null, plan = null;
  const decisions = {};   // pinned name -> "keep" | "move": the owner's answers, marked beforehand by the plan
  function drawFollow() {
    follow.replaceChildren();
    if (!plan) return;
    // an executor on the owner's setting for executors leaves it only for another provider (core/switch.followers)
    const moves = plan.moves.filter((n) => plan.own?.[n] !== pick.provider);
    if (!moves.length && !plan.pinned.length) { follow.append(el("div", "eng-follow-line", t("web.engines.follow_none"))); return; }
    if (moves.length) follow.append(el("div", "eng-follow-line", t("web.engines.follow", { n: moves.length, names: moves.join(", ") })));
    if (!plan.pinned.length) return;
    const head = el("div", "eng-follow-line eng-pin-head", t("web.engines.pinned_head"));
    const all = el("span", "eng-pin-all");
    for (const [answer, key] of [["keep", "web.engines.keep_all"], ["move", "web.engines.move_all"]]) {
      const b = el("button", "btn ghost", t(key));
      b.type = "button";
      b.onclick = () => { for (const p of plan.pinned) decisions[p.name] = answer; drawFollow(); };
      all.append(b);
    }
    head.append(all);
    follow.append(head);
    for (const p of plan.pinned) {
      const line = el("div", "eng-pin"), lim = plate(p.provider, S.snap?.provider_limits?.[p.provider], Date.now() / 1000);
      line.append(el("span", "eng-pin-name", `${p.name} · ${providerName(p.provider)} · ${lim.short}`));
      for (const [answer, text] of [["keep", t("web.engines.keep")], ["move", t("web.engines.move", { to: providerName(pick.provider) })]]) {
        const b = el("button", "eng-opt" + (decisions[p.name] === answer ? " on" : ""), text);
        b.type = "button";
        b.setAttribute("aria-pressed", decisions[p.name] === answer ? "true" : "false");
        b.onclick = () => { decisions[p.name] = answer; drawFollow(); };
        line.append(b);
      }
      follow.append(line);
    }
  }

  const modelsOf = () => data?.[pick.provider]?.models || [];
  const levelsOf = () => {
    const m = modelsOf().find((x) => x.id === pick.model);
    if (m && pick.provider === "claude") return m.efforts || [];   // Claude Code says it per model: none is an answer too
    return (m?.efforts?.length ? m.efforts : data?.[pick.provider]?.efforts) || [];
  };
  const choice = (parent, text, on, onClick, title) => {
    const b = el("button", "eng-opt" + (on ? " on" : ""), text);
    b.type = "button";
    b.setAttribute("aria-pressed", on ? "true" : "false");
    if (title) b.title = title;
    b.onclick = onClick;
    parent.append(b);
    return b;
  };
  // nothing is "default" in a session's window: the row marked is the model and the level the session runs on (what its engine
  // said, if it is the same engine), otherwise the first model of the list and the middle level — they are what Apply sends
  function settle() {
    const listed = modelsOf();
    if (listed.length && !listed.some((m) => m.id === pick.model)) {   // what the session runs on (its engine's word) as a row of the list, else the first
      const mapped = pick.provider === ownProvider && !s.model && listedId(listed, run?.model);
      if (mapped || !pick.model) pick.model = mapped || listed[0].id;
    }
    const have = levelsOf();
    if (!have.includes(pick.effort)) pick.effort = levelDefault(have);
    apply.disabled = false;
  }
  function draw() {
    providers.replaceChildren();
    for (const p of ORDER) {
      const c = data?.[p], missing = (c ? c.installed : S.snap?.engines_installed?.[p]) === false;
      const blocked = routeBlocked(p);
      const dead = missing || blocked || !c || !c.ok && !c.models.length;
      const cell = el("div", "eng-prov" + (missing ? " missing" : ""));
      providers.append(cell);
      const reason = missing ? installHint(p) : blocked ? t("web.engines.unroutable") : dead ? c?.error : "";
      const b = choice(cell, providerName(p), !blocked && pick.provider === p, () => { pick.provider = p; pick.model = ""; pick.effort = ""; draw(); drawFollow(); }, reason);
      b.disabled = !!dead;
      if (dead) b.classList.add("off");
      if (missing) {   // not on this machine: pale, said in words, how to get it (a line), cannot be chosen
        const cap = el("div", "eng-lim", t("web.engines.not_installed"));
        cap.title = installHint(p);
        cell.append(cap);
        continue;
      }
      if (blocked) {
        cell.append(el("div", "eng-lim", reason));
        continue;
      }
      const lim = plate(p, S.snap?.provider_limits?.[p], Date.now() / 1000);   // the engine's limit under it
      const cap = el("div", "eng-lim", lim.short);
      cap.dataset.level = lim.level;
      if (lim.title) cap.title = lim.title;
      cell.append(cap);
      if (p === "opencode") for (const l of balanceLines()) cell.append(el("div", "eng-lim eng-bal", l.text));   // what is left on each provider's account
    }
    const blocked = routeBlocked(pick.provider);
    if (!project && !blocked) settle();
    apply.disabled = blocked;
    models.replaceChildren();
    if (project) choice(models, t("web.engines.model_default"), !pick.model, () => { pick.model = ""; draw(); });   // a project may have no model of its own
    if (blocked && !project && s.process_live !== false && s.info?.model) {
      models.append(el("span", "eng-none", t("web.engines.running_model", { model: s.info.model })));
    }
    const listed = blocked ? [] : modelsOf();
    search.hidden = !searchable(listed);
    const found = search.hidden ? listed : matching(listed, search.value);
    const [pinned, others] = split(found, pick.provider);
    // a model is a button and its pin; with pins there are two groups — "Pinned" (in the order of pinning) and "All models"
    const add = (m) => {
      const cell = el("span", "eng-m");
      choice(cell, m.label || m.id, pick.model === m.id, () => { pick.model = m.id; pick.effort = ""; draw(); }, m.id);
      cell.append(pinButton(pick.provider, m.id, draw));
      models.append(cell);
    };
    if (pinned.length) models.append(el("div", "eng-head", t("web.engines.pins_head")));
    pinned.forEach(add);
    if (pinned.length && others.length) models.append(el("div", "eng-head", t("web.engines.all_head")));
    others.forEach(add);
    if (!found.length && listed.length) models.append(el("span", "eng-none", t("web.engines.no_match")));
    if (!blocked && pick.model && !listed.some((m) => m.id === pick.model)) choice(models, pick.model, true, () => {});
    levels.replaceChildren();
    levels.parentElement.hidden = blocked;
    const have = blocked ? [] : levelsOf();
    if (have.length) {
      if (project) choice(levels, t("web.engines.effort_default"), !pick.effort, () => { pick.effort = ""; draw(); });
      for (const e of have) choice(levels, levelLabel(e), pick.effort === e, () => { pick.effort = e; draw(); });
    } else levels.append(el("span", "eng-none", t("web.engines.effort_none")));
    const c = data?.[pick.provider];
    const none = data && ORDER.every((p) => data[p]?.installed === false);
    if (none) { status.textContent = t("web.engines.none_installed"); return; }
    status.textContent = blocked ? saved || t("web.engines.unroutable")
      : c && !c.ok ? t("web.engines.unavailable", { why: c.error || "" }) : c?.age > 60 ? t("web.engines.age", { min: Math.round(c.age / 60) }) : "";
  }
  cancel.onclick = () => dlg.close();
  apply.onclick = async () => {
    if (!data || routeBlocked(pick.provider)) return;
    apply.disabled = true;
    const model = modelString(pick.provider, pick.model);
    const r = await post(setPath, { ...setBody, model, ...(pick.effort ? { effort: pick.effort } : {}),
      ...(Object.keys(decisions).length ? { decisions } : {}) });
    if (r.error) { banner(r.error); apply.disabled = false; return; }
    if (r.data?.queued) banner(r.data.text);
    dlg.close();
    render();
  };
  dlg.addEventListener("close", () => dlg.remove());
  const foot = el("div", "eng-foot");
  foot.append(cancel, apply);
  dlg.append(el("h3", "eng-title", t("web.engines.title", { name: label })),
    row(t("web.engines.provider"), providers), row(t("web.engines.model"), modelBox), row(t("web.engines.effort"), levels), follow, status, foot);
  document.body.append(dlg);
  dlg.showModal();
  status.textContent = t("web.engines.loading");
  engines().then((d) => { data = d; draw(); }, () => {
    const commands = S.snap?.commands;
    const models = (commands?.models || []).filter((id) => id.startsWith("codex/"))
      .map((id) => ({ id: id.slice(6), label: commands.titles?.[id], efforts: commands.model_efforts?.[id] }));
    if (!saved || !models.length) { status.textContent = t("web.engines.load_failed"); return; }
    data = { codex: { models, ok: true, efforts: commands.efforts } };
    draw();
  });
  post(planPath, planBody).then((r) => {   // who follows: from the snapshot, nothing is sent yet
    if (r.error || !r.data?.moves) return;
    plan = r.data;
    for (const p of plan.pinned) decisions[p.name] = p.preset;   // the window marks the choice beforehand: a limit — keep, used up — move
    drawFollow();
  });
  return dlg;
}
