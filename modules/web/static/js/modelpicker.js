// A session's model and reasoning level under the input field: the model by its full name ("Opus 5.5"), a click opens
// a menu above the row with the current choice marked; the choice goes through the existing /api/session/model and
// /api/session/effort (the session is restarted with the same conversation).
import { S, isRunner, render, renderPane } from "./state.js";
import { moreMenu, menuQuery } from "./menu.js";
import { searchable, matching, split, pinIcon, pinTitle, togglePin } from "./modelpins.js";
import { banner, post } from "./api.js";
import { t } from "./i18n.js";
import { el } from "./dom.js";
import { openEnginePicker, providerName, modelsOf, installHint, isInstalled, infoOf, routeBlocked, levelDefault, levelLabel } from "./enginepicker.js";
import { parseModel, selectedProvider } from "./modelprovider.js";

const providerOf = (s) => selectedProvider(s, S.snap);

const changing = new Set();   // "model|effort" + the session whose change is still waiting for the core's answer: a second choice is not sent

// id → a human-readable name: claude-opus-5-5[-YYYYMMDD] → "Opus 5.5", the old form claude-3-5-sonnet → "Sonnet 3.5",
// the [1m] suffix → "(1M)"; gpt-... → uppercase; an alias and anything else — capitalized
function parse(id) {
  const wide = /\[1m\]$/i.test(id), base = id.replace(/\[1m\]$/i, "");
  const m = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$/.exec(base);
  const old = /^claude-(\d+)(?:-(\d{1,2}))?-([a-z]+)(?:-\d{8})?$/.exec(base);
  const [fam, major, minor] = m ? m.slice(1) : old ? [old[3], old[1], old[2]] : [];
  return fam && { family: fam[0].toUpperCase() + fam.slice(1), version: major + (minor ? "." + minor : ""), wide };
}
// the names the engine itself gives its models (commands.titles): Claude's by the choice's id, with the version it stands
// for now (opus — "Opus 5.6"); a hub entirely on Codex: codex/<id>, while the session reports the bare id it runs on
const saidTitle = (id) => { const said = S.snap?.commands?.titles; return said?.[id] || said?.["codex/" + id]; };
export function modelTitle(id) {
  if (id === "default") return t("web.dock.model_default");
  const said = saidTitle(id);
  if (said) return said;
  const bare = /^(agy|opencode|codex)\/$/.exec(id);   // a provider alone: its default model, not the raw string
  if (bare) return t("web.dock.model_provider_default", { provider: providerName(bare[1]) });
  const other = /^(agy|opencode)\/(.+)$/.exec(id);   // the engines the core drives itself (core/engines.py)
  if (other) return `${providerName(other[1])} · ${other[2]}`;
  if (id.startsWith("codex/")) id = id.slice(6) || id;
  const p = parse(id);
  if (p) return `${p.family} ${p.version}${p.wide ? " (1M)" : ""}`;
  if (/^[a-z]+\[1m\]$/i.test(id)) return id[0].toUpperCase() + id.slice(1, -4) + " (1M)";
  if (/^gpt-[\w.-]+$/.test(id)) return id.toUpperCase();
  return id[0].toUpperCase() + id.slice(1);
}
const shortTitle = (id) => modelTitle(id).replace(/ \(1M\)$/, "");   // keep the version on narrow screens

// the model a Claude session's process runs, when it is older than what its alias stands for now by the list (name:
// "Opus 5.6"): Claude Code updated after the process started. "" — up to date, no process, another engine's session or
// report (infoOf), or a row that is no alias
function stillOn(s, id, name) {
  const run = infoOf(s)?.model, alias = id.replace(/\[1m\]$/i, "");
  if (providerOf(s) !== "claude" || s.process_live === false || !run) return "";
  const has = parse(run), now = /^([A-Z][a-z]+) (\d+(?:\.\d+)?)/.exec(name || "");
  return has && now && has.family.toLowerCase() === alias && now[1] === has.family && now[2] !== has.version ? modelTitle(run) : "";
}

// what to caption the button with: the model the session is running on, while it is also the chosen one (or nothing
// is chosen); if another was chosen and the session has not restarted yet — the chosen one, otherwise the menu and the
// button disagree
function shown(s) {
  const own = s.model || "default", run = infoOf(s)?.model;
  const same = run === own || "codex/" + run === own   // a Codex session reports the bare id
    || parse(run || "")?.family.toLowerCase() === own.replace(/\[1m\]$/i, "");   // an alias matches by family
  return run && (own === "default" || same) ? run : own;
}

// the model a session of another engine runs on, as a row of its provider's list: {id: "<provider>/<model>", level, name}
// (name — from the list, null until it is read). The engine names the level inside the id (gemini-4-neon-low), the list does not
const LEVEL = /-(low|medium|high|xhigh)$/;
const isBare = (id) => id === "default" || /^(agy|opencode|codex)\/$/.test(id);   // nothing specific: "default" is Claude's, `<provider>/` another engine's

// the models of the session's own engine as rows {id, label, efforts}: Claude's from the snapshot, the other engines' from their lists
// (GET /api/engines; null until read). No "Default" row: a session always runs on some model, and the menu says which
function listFor(s) {
  const provider = providerOf(s), commands = S.snap?.commands || {};
  const ids = (commands.models || []).filter((id) => id !== "default" && parseModel(id).provider === provider);
  // The legacy command catalog is global, not the current session's provider. Use it only for its own engine.
  if (ids.length) {
    const all = commands.efforts || [], per = commands.model_efforts;
    return ids.map((id) => ({ id, label: modelTitle(id), efforts: per?.[id] ? all.filter((e) => per[id].includes(e)) : all }));
  }
  const listed = modelsOf(provider, render);
  // Old servers may have only the Codex command catalog and no /api/engines endpoint.
  // Claude's standard aliases are safe to offer while its own catalog is unavailable.
  if (provider === "claude" && !listed?.length) {
    const efforts = ["low", "medium", "high", "xhigh", "max"];
    return ["opus", "sonnet", "fable", "haiku"].map(id => ({ id, label: modelTitle(id), efforts }));
  }
  return listed && listed.map((m) => ({ id: provider === "claude" ? m.id : `${provider}/${m.id}`, label: m.label || m.id, efforts: m.efforts || [] }));
}
function onProvider(s) {
  const provider = providerOf(s), run = infoOf(s)?.model;
  if (provider === "claude" || !run) return null;
  const listed = (listFor(s) || []).map((m) => ({ ...m, id: m.id.slice(provider.length + 1) })), names = new Map(listed.map((m) => [m.id, m.label || m.id]));
  let base = run.startsWith(provider + "/") ? run.slice(provider.length + 1) : run, level = "";
  const m = !names.has(base) && LEVEL.exec(base);
  if (m && (names.has(base.slice(0, -m[0].length)) || !listed.length)) { level = m[1]; base = base.slice(0, -m[0].length); }
  return { id: `${provider}/${base}`, level, name: names.get(base) || null };
}

// what the button says and which row is marked: the model the session really runs on (info.model), while it is the chosen one
// or nothing specific is chosen; until the engine has said, the provider's default; a chosen model the session has not
// restarted on yet — the chosen one
function current(s) {
  const actual = s.info?.model;
  if (routeBlocked(providerOf(s)) && actual && s.process_live !== false) {
    const label = modelTitle(actual);
    return { label, short: shortTitle(actual), marked: "", now: actual };
  }
  const own = s.model || "default", bare = own === "default" || /^(agy|opencode|codex)\/$/.test(own), run = onProvider(s);
  if (run && (bare || own === run.id || own === `${run.id}-${run.level}`)) {
    const name = run.name || modelTitle(run.id);
    const label = run.level ? `${name} · ${levelLabel(run.level)}` : name;
    return { label, short: label, marked: run.id, now: run.id };
  }
  const now = shown(s);
  if (isBare(now)) {   // nothing chosen, and the engine has not said which model it runs: the first of its list stands for it
    const first = listFor(s)?.[0];
    if (first) return { label: first.label, short: providerOf(s) !== "claude" ? first.label : shortTitle(first.id), marked: first.id, now: first.id };
  }
  const named = listFor(s)?.find((m) => m.id === now)?.label || modelTitle(now);   // the engine's own name for the choice (its version)
  return { label: named, short: named.replace(/ \(1M\)$/, ""), marked: own, now };
}
export const modelLabel = (s) => current(s).label;

// items for choosing one of the values, with the chosen one marked; the choice is post(path, {session, ...}); until the
// core answers, this choice's button is disabled and a second choice is not sent
function options(s, { key, own, ids, title, path, body, lock, pin }) {
  const choose = async (id) => {
    if (id === own || changing.has(key + s.name)) return;
    changing.add(key + s.name);
    renderPane();
    const r = await post(path, { session: s.name, ...body(id) });
    changing.delete(key + s.name);
    if (r.error) banner(r.error);
    else if (r.data?.queued) banner(r.data.text);
    renderPane();
  };
  return ids.map((id) => ({ label: title(id), checked: id === own, onClick: () => choose(id), ...(lock && id !== own ? { disabled: true } : {}),
    ...(pin?.(id) || {}) }));
}

// the button under the input field: a caption (shorter when narrow), a menu above the row, focus on the marked item
function button(s, { key, cls, items, label, short, change, aria, search = "" }) {
  const m = moreMenu(key + ":" + s.name, items, label, { up: true, focusChecked: true, search });
  m.classList.add(cls);
  const b = m.querySelector(".menu-btn");
  b.className = "linkbtn menu-btn";
  b.replaceChildren(el("span", "mod-long", label), el("span", "mod-short", short));
  b.disabled = changing.has(key + s.name);
  b.title = change;
  b.setAttribute("aria-label", aria);
  return m;
}

// reasoning level: its own (s.effort) — until the session has restarted with it, the chosen one is captioned; without
// its own — the one the core started the session with (info.effort), marked "Default"; before the first start —
// just "effort"
// the level the session really has: the chosen one, the one the engine reported, the one inside the model's id (agy), and when
// nothing says — "Default effort"
const effortNow = (s) => s.effort || infoOf(s)?.effort || onProvider(s)?.level || levelDefault(levelsOf(s));
export const effortLabel = (s) => levelLabel(effortNow(s)) || t("web.dock.effort_default");
const effortHead = (s) => ({ text: t("web.dock.effort_now", { effort: effortLabel(s) }) });
// the levels the session's model knows (its engine's list; a hub on Codex: commands.model_efforts)
function levelsOf(s) {
  const cur = current(s), row = listFor(s)?.find((m) => m.id === cur.marked);
  if (providerOf(s) !== "claude") return row?.efforts || [];
  const all = (S.snap?.commands?.efforts || []).filter((e) => e !== "ultra");
  return row?.efforts || all;
}
// its own level stays listed even when the model does not know it — the menu shows what is set
const efforts = (s) => [...new Set([...levelsOf(s), ...(effortNow(s) ? [effortNow(s)] : [])])];
const effortOptions = (s) => options(s, { key: "effort", own: effortNow(s), title: levelLabel, ids: efforts(s),
  path: "/api/session/effort", body: (id) => ({ level: id }) });

// the levels are also a section in the model menu (class mod-eff): on a narrow screen there is no level button, and the
// style shows the section only there — so the level can be changed from a phone too
export function modelControl(s) {
  // the choice is only s.model; info.model merely captions the button and the marked row
  const own = s.model || "default", cur = current(s), label = cur.label, provider = providerOf(s), claude = provider === "claude";
  if (routeBlocked(provider)) {
    const items = [{ text: t("web.engines.saved_unroutable", { model: modelTitle(own) }) },
      { label: t("web.engines.open"), onClick: () => openEnginePicker(s) }];
    const m = button(s, { key: "model", cls: "stat-mod", items, label, short: cur.short,
      change: t("web.dock.model_change"), aria: t("web.dock.model_aria", { model: label }) });
    m.querySelector(".menu-btn").classList.add("stat-model");
    return m;
  }
  const listed = listFor(s) || [], ids = listed.map((m) => m.id), names = new Map(listed.map((m) => [m.id, m.label]));
  // the marked row: the model the session runs on; before the engine has said — the first of the list (current())
  let marked = cur.marked;
  const run = infoOf(s)?.model;
  if (claude && run && own === "default") {   // Claude: the alias row of the running model
    const fam = parse(run)?.family.toLowerCase(), wide = /\[1m\]$/i.test(run);
    marked = ids.find((id) => id === run || id === "codex/" + run) || (fam && ids.find((id) => id === fam + (wide ? "[1m]" : ""))) || run;
  }
  if (isBare(marked)) marked = ids[0] || marked;
  for (const id of [own, marked]) if (!isBare(id) && !ids.includes(id)) ids.push(id);   // what the session has and the list lacks — its own row
  const gone = !isInstalled(provider);   // the session's engine is not on this machine: its models cannot be chosen
  // search from SEARCH_MIN rows up; a pin per row; the pinned ones go first (in pin order) under their heading
  const bare = (id) => (claude || !id.startsWith(provider + "/") ? id : id.slice(provider.length + 1));   // pins are kept by the engine's own id
  // a row the engine's list names with a version is named by the list, the marked one too (opus — what it stands for now)
  const listName = (id) => (/\d/.test(names.get(id) || "") ? names.get(id) : null);
  const claudeName = (id) => listName(id) || (id === marked ? label : names.get(id) || modelTitle(id));
  const all = ids.map((id) => ({ id: bare(id), full: id, label: claude ? claudeName(id) : names.get(id) || bare(id) }));
  const long = searchable(all), found = long ? matching(all, menuQuery("model:" + s.name)) : all;
  const [pinned, others] = split(found, provider);
  const shownIds = [...pinned, ...others].map((m) => m.full);
  const pins = (id) => ({ pin: { id: bare(id), on: pinned.some((m) => m.full === id), title: pinTitle(provider, bare(id)), icon: pinIcon, onClick: () => togglePin(provider, bare(id)) } });
  const items = options(s, { key: "model", own: marked, ids: shownIds, lock: gone, pin: gone ? null : pins,
    title: (id) => claude ? claudeName(id) : names.get(id) || bare(id),
    path: "/api/session/model", body: (id) => ({ model: id }) });
  const markedRow = items[shownIds.indexOf(marked)], old = markedRow && stillOn(s, marked, names.get(marked));
  if (pinned.length && others.length) items.splice(pinned.length, 0, { text: t("web.engines.all_head") });
  if (old) items.splice(items.indexOf(markedRow) + 1, 0, { text: t("web.dock.model_until_restart", { model: old }) });   // under its row
  if (pinned.length) items.unshift({ text: t("web.engines.pins_head") });
  if (long && !found.length) items.push({ text: t("web.engines.no_match") });
  if (gone) items.unshift({ text: `${t("web.engines.not_installed")} — ${installHint(provider)}` }, { sep: true });
  items.unshift({ label: t("web.engines.open"), onClick: () => openEnginePicker(s) }, { sep: true });   // provider, model, level
  if (isRunner(s)) items.unshift({ text: t("web.dock.model_executor_note") }, { sep: true });
  items.push(...[{ sep: true }, effortHead(s), ...effortOptions(s)].map((it) => ({ ...it, cls: "mod-eff" })));
  const m = button(s, { key: "model", cls: "stat-mod", items, label, short: cur.short, search: long ? t("web.engines.search") : "",
    change: t("web.dock.model_change"), aria: t("web.dock.model_aria", { model: label }) });
  m.querySelector(".menu-btn").classList.add("stat-model");
  return m;
}

export function effortControl(s) {
  if (routeBlocked(providerOf(s))) {
    const label = levelLabel(s.info?.effort) || t("web.dock.effort_default");
    const m = button(s, { key: "effort", cls: "stat-eff", items: [], label, short: label,
      change: t("web.engines.unroutable"), aria: t("web.dock.effort_aria", { effort: label }) });
    m.querySelector(".menu-btn").disabled = true;
    return m;
  }
  const label = effortLabel(s);
  return button(s, { key: "effort", cls: "stat-eff", items: [effortHead(s), { sep: true }, ...effortOptions(s)],
    label, short: label, change: t("web.dock.effort_change"), aria: t("web.dock.effort_aria", { effort: label }) });
}
