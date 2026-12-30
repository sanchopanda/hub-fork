// Index the parent of each executor once for each list built by the sidebar.
export function nestedBy(parentOf) {
  const kept = new WeakMap();
  const read = (forks) => {
    let one = kept.get(forks);
    if (!one) {
      kept.set(forks, one = { up: new Map(), by: new Map() });
      for (const f of forks) {
        const name = parentOf(f);
        one.up.set(f, name);
        if (one.by.has(name)) one.by.get(name).push(f); else one.by.set(name, [f]);
      }
    }
    return one;
  };
  return {
    kidsOf: (s, forks) => read(forks).by.get(s.name) || [],
    kidsOfAll: (rows, forks) => {
      const names = new Set(rows.map((r) => r.name)), { up } = read(forks);
      return forks.filter((f) => names.has(up.get(f)));
    },
  };
}
