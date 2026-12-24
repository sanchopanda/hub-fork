// The window for sessions a provider's limit cut (fork stage 4, design §8.6 rule 8): one card per group in the sidebar under the limit
// plates, and a dialog with the other providers that have room and "Wait for the reset". Nothing is chosen for the owner: until he
// answers the cut turns wait for the reset and continue on the same model (core/limitresume.py). The choice goes to the cascade of
// each cut session (rules 5 and 7): the executors the owner chose a model for himself are asked in the same dialog.
import { el, lookSig, time } from "./dom.js";
import { already } from "./still.js";
import { clock } from "./clock.js";
import { banner, post } from "./api.js";
import { locale, t } from "./i18n.js";
import { S, render } from "./state.js";
import { plate } from "./limbar.js";
import { modelString, modelsOf, providerName } from "./enginepicker.js";

const open = { key: null };

// the card in the sidebar: what was cut, until when, and the way into the dialog
export function renderCutcard(host) {
  if (!host) return;
  const groups = S.snap?.cuts || [];
  // the same cuts as on the page: the cards stay (their buttons hold the group they were built from, so the key is the data)
  if (!groups.length) { host.hidden = true; if (!already(host, "")) host.replaceChildren(); return; }
  host.hidden = false;
  if (already(host, lookSig() + JSON.stringify(groups))) return;
  host.replaceChildren(...groups.map((g) => {
    const card = el("div", "cutcard"), at = g.resets ? `${clock(g.resets, locale, { weekday: "short" })} ${time(g.resets)}` : null;
    card.dataset.key = g.key;
    card.append(el("div", "cutcard-head", t("web.cut.head", { provider: providerName(g.provider) })),
      el("div", "cutcard-line", (at ? t("web.cut.resets", { when: at }) : t("web.cut.no_reset"))),
      el("div", "cutcard-line", t("web.cut.cut", { names: g.sessions.join(", ") })));
    const b = el("button", "btn small", t("web.cut.choose"));
    b.type = "button";
    b.onclick = () => openCut(g);
    card.append(b);
    return card;
  }));
}

async function plansOf(names) {   // who would follow each cut session, and whom to ask: the same plan the model window shows
  const got = await Promise.all(names.map((n) => post("/api/session/model_plan", { session: n })));
  const pinned = new Map();
  for (const r of got) for (const p of r.data?.pinned || []) pinned.set(p.name, p);
  return [...pinned.values()];
}

export function openCut(g) {
  const dlg = el("dialog", "eng-dlg cut-dlg");
  dlg.setAttribute("aria-label", t("web.cut.head", { provider: providerName(g.provider) }));
  const decisions = {}, status = el("div", "eng-status"), pins = el("div", "eng-follow");
  const send = async (choice) => {
    const r = await post("/api/cut", { group: g.key, choice, ...(Object.keys(decisions).length ? { decisions } : {}) });
    if (r.error) { banner(r.error); return; }
    if (r.data?.queued) banner(r.data.text);
    dlg.close();
    render();
  };
  const list = el("div", "cut-options"), models = el("div", "cut-models");
  for (const o of g.options) {
    const lim = plate(o.provider, S.snap?.provider_limits?.[o.provider], Date.now() / 1000);
    const b = el("button", "eng-opt cut-opt", `${providerName(o.provider)} · ${o.pay ? t("web.cut.pay") : lim.short}`);
    b.type = "button";
    b.dataset.provider = o.provider;
    b.onclick = () => {
      const draw = () => {
        const rows = modelsOf(o.provider, draw);
        models.replaceChildren();
        if (!rows) { models.textContent = t("web.engines.loading"); return; }
        if (!rows.length) { models.textContent = t("web.engines.load_failed"); return; }
        for (const m of rows) {
          const button = el("button", "eng-opt cut-model", m.label || m.id);
          button.type = "button";
          button.onclick = () => send(modelString(o.provider, m.id));
          models.append(button);
        }
      };
      draw();
    };
    list.append(b);
  }
  const wait = el("button", "eng-opt cut-opt cut-wait", t("web.cut.wait"));
  wait.type = "button";
  wait.onclick = () => send("wait");
  list.append(wait);
  const cancel = el("button", "btn ghost", t("web.engines.cancel"));
  cancel.type = "button";
  cancel.onclick = () => dlg.close();
  const foot = el("div", "eng-foot");
  foot.append(cancel);
  dlg.append(el("h3", "eng-title", t("web.cut.head", { provider: providerName(g.provider) })),
    el("div", "eng-follow-line", t("web.cut.cut", { names: g.sessions.join(", ") })),
    el("div", "eng-follow-line", t("web.cut.continue_on")), list, models, pins, status, foot);
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
  plansOf(g.sessions).then((rows) => {   // pinned executors below the cut sessions: marked beforehand by their provider's limit
    if (!rows.length) return;
    pins.append(el("div", "eng-follow-line eng-pin-head", t("web.engines.pinned_head")));
    for (const p of rows) {
      decisions[p.name] = p.preset;
      const line = el("div", "eng-pin"), buttons = {};
      line.append(el("span", "eng-pin-name", `${p.name} · ${providerName(p.provider)}`));
      for (const [answer, text] of [["keep", t("web.engines.keep")], ["move", t("web.cut.move")]]) {
        const b = el("button", "eng-opt" + (decisions[p.name] === answer ? " on" : ""), text);
        b.type = "button";
        b.onclick = () => { decisions[p.name] = answer; for (const [a, x] of Object.entries(buttons)) x.classList.toggle("on", a === answer); };
        buttons[answer] = b;
        line.append(b);
      }
      pins.append(line);
    }
  });
  return dlg;
}
