// The chosen provider is not necessarily the one finishing a turn. Old snapshots lack the provider field.
export function parseModel(str) {
  const s = String(str || "");
  for (const p of ["codex", "agy", "opencode"]) if (s.startsWith(p + "/")) return { provider: p, model: s.slice(p.length + 1) };
  if (s.startsWith("claude-agy")) return { provider: "agy", model: s.replace(/^claude-agy-?/, "").replace(/-(low|medium|high|xhigh)$/, "") };
  if (/^claude-(deepseek|kimi|qwen)$/.test(s)) return { provider: "opencode", model: "" };
  return { provider: "claude", model: s === "default" ? "" : s };
}

export function selectedProvider(s, snap) {
  if (s?.provider) return s.provider;
  if (s?.model && s.model !== "default") return parseModel(s.model).provider;
  return s?.info?.host || (snap?.commands?.codex ? "codex" : s?.current_provider || "claude");
}
