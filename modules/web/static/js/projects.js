// Projects in the session list (fork stage 5, design §8.5): inside the "Directions" group the directions are split by project —
// a header per project with its model and a menu (model window, rename, archive), then "No project". The data is the core's
// (snapshot.projects, snapshot.direction_project); a direction is the session that leads it (session.backlog). Nothing here chooses
// a model: the window is the model window of a session, for the project (enginepicker.js).
import { el } from "./dom.js";
import { banner, post } from "./api.js";
import { t } from "./i18n.js";
import { S, render } from "./state.js";
import { openEnginePicker, parseModel, providerName } from "./enginepicker.js";

export const projectsOf = () => Object.values(S.snap?.projects || {}).filter((p) => !p.archived);
export const projectOfDirection = (slug) => (S.snap?.direction_project || {})[slug] || null;

// "Codex · gpt-6.2-sol · high" of a project's choice, "" when it has none
export function modelNote(p) {
  if (!p.model) return "";
  const c = parseModel(p.model);
  return [providerName(c.provider), c.model, p.effort].filter(Boolean).join(" · ");
}

// the split of the rows of the directions group: [{id, title, note, project, rows}]; null when there is no project to split by
export function projectSubgroups(group, rows) {
  if (group !== "directions") return null;
  const mine = projectsOf();
  if (!mine.length) return null;
  const by = new Map(mine.map((p) => [p.slug, []])), loose = [];
  for (const r of rows) {
    const slug = r.backlog ? projectOfDirection(r.backlog) : null;
    (slug && by.has(slug) ? by.get(slug) : loose).push(r);
  }
  const out = mine.map((p) => ({ id: "proj-" + p.slug, title: p.name, note: modelNote(p), project: p, rows: by.get(p.slug) }));
  if (loose.length) out.push({ id: "proj-none", title: t("web.project.none"), note: "", project: null, rows: loose });   // no empty "No project"
  return out;
}

async function send(body) {
  const r = await post("/api/project", body);
  if (r.error) { banner(r.error); return false; }
  if (r.data?.queued) banner(r.data.text);
  render();
  return true;
}

function ask(title, fields, onOk) {
  const dlg = el("dialog", "eng-dlg proj-dlg"), inputs = {};
  dlg.setAttribute("aria-label", title);
  const form = el("div", "proj-form");
  for (const [key, label, value] of fields) {
    const input = el("input");
    input.type = "text";
    input.value = value || "";
    input.setAttribute("aria-label", label);
    input.placeholder = label;
    inputs[key] = input;
    form.append(el("label", "proj-field", label), input);
  }
  const ok = el("button", "btn", t("web.project.ok")), cancel = el("button", "btn ghost", t("web.engines.cancel"));
  ok.type = cancel.type = "button";
  cancel.onclick = () => dlg.close();
  ok.onclick = async () => { if (await onOk(Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.value.trim()])))) dlg.close(); };
  const foot = el("div", "eng-foot");
  foot.append(cancel, ok);
  dlg.append(el("h3", "eng-title", title), form, foot);
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
  Object.values(inputs)[0]?.focus();
  return dlg;
}

// a slug for the core from a name typed by a person: Latin lowercase, digits, hyphens
const slugOf = (name) => name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);

export function newProjectDlg() {
  return ask(t("web.project.new_title"), [["name", t("web.project.name"), ""], ["slug", t("web.project.slug"), ""],
    ["repo", t("web.project.repo"), ""]], async ({ name, slug, repo }) => {
    const id = slug || slugOf(name);
    if (!id) { banner(t("web.project.need_name")); return false; }
    return send({ op: "new", slug: id, name: name || id, ...(repo ? { repos: [repo] } : {}) });
  });
}

export function renameDlg(p) {
  return ask(t("web.project.rename_title", { name: p.name }), [["name", t("web.project.name"), p.name]],
    async ({ name }) => (name ? send({ op: "rename", slug: p.slug, name }) : false));
}

// the items of a project header's menu (groups.js draws them)
export function projectItems(p, close) {
  return [
    { label: t("web.project.model_item"), mark: modelNote(p) ? "✓" : "", onClick: () => { close(); openEnginePicker(p, true); } },
    { label: t("web.project.rename_item"), onClick: () => { close(); renameDlg(p); } },
    { label: t("web.project.archive_item"), danger: true, onClick: () => { close(); send({ op: "archive", slug: p.slug }); } },
  ];
}

// "Move to project…" for a direction's row menu: the projects, and out of it
export function moveItems(s, close) {
  if (!s.backlog) return [];
  const cur = projectOfDirection(s.backlog);
  return [
    ...projectsOf().map((p) => ({ label: p.name, mark: p.slug === cur ? "✓" : "", onClick: () => { close(); send({ op: "move", direction: s.backlog, project: p.slug }); } })),
    ...(cur ? [{ label: t("web.project.out"), onClick: () => { close(); send({ op: "move", direction: s.backlog, project: null }); } }] : []),
    ...(projectsOf().length || cur ? [{ sep: true }] : []),
    { label: t("web.project.new_item"), onClick: () => { close(); newProjectDlg(); } },
  ];
}
