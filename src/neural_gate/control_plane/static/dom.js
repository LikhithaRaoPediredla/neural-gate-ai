// Small DOM helpers. Text always goes in as text nodes, because team names, prompts and
// model answers are untrusted.

export function h(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (value === true) node.setAttribute(name, "");
    else if (value !== false && value != null) node.setAttribute(name, value);
  }
  node.append(...children.flat().filter((child) => child != null));
  return node;
}

export function table(columns, rows, onRow) {
  const align = (column) => (column.num ? { class: "num" } : {});
  const body = rows.map((row) => {
    const cells = columns.map((column) => h("td", align(column), column.get(row) ?? "–"));
    if (!onRow) return h("tr", {}, cells);
    const open = () => onRow(row);
    const onKey = (event) => event.key === "Enter" && open();
    return h("tr", { class: "link", tabindex: 0, onclick: open, onkeydown: onKey }, cells);
  });
  const head = h("tr", {}, columns.map((column) => h("th", align(column), column.name)));
  return h("div", { class: "scroll" }, h("table", {}, h("thead", {}, head), h("tbody", {}, body)));
}

export function card(title, note, ...children) {
  const heading = h("div", {}, h("h2", {}, title), note ? h("p", { class: "muted" }, note) : null);
  return h("section", { class: "card" }, h("div", { class: "head" }, heading), children);
}

const ICONS = { ok: "✓", error: "✕", rejected: "!" };
export function status(kind, label = kind) {
  return h("span", { class: `status ${kind}`, "data-icon": ICONS[kind] ?? "•" }, label);
}

export const count = (value) => Number(value ?? 0).toLocaleString("en-IN");
export const percent = (value) => `${(100 * (value ?? 0)).toFixed(1)}%`;
export function rupees(value) {
  const digits = value !== 0 && Math.abs(value) < 1 ? { maximumSignificantDigits: 3 } : { minimumFractionDigits: value ? 2 : 0, maximumFractionDigits: 2 };
  return `₹${Number(value ?? 0).toLocaleString("en-IN", digits)}`;
}
export function duration(ms) {
  if (ms == null) return "–";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(2)} s`;
}
