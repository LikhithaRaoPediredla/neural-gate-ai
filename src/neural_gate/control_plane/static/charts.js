// Line and bar charts in plain SVG. Every chart can also be shown as a table.

import { card, h, table } from "./dom.js";

const WIDTH = 560;
const tooltip = document.getElementById("tooltip");

function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value);
  }
  node.append(...children.flat().filter((child) => child != null));
  return node;
}

function showTooltip(title, rows, x, y) {
  const lines = rows.map((row) =>
    h("div", {}, row.color ? h("span", { class: `key ${row.color}` }) : null, h("strong", {}, row.value), row.name));
  tooltip.replaceChildren(h("div", { class: "muted" }, title), ...lines);
  tooltip.hidden = false;
  const box = tooltip.getBoundingClientRect();
  tooltip.style.left = `${Math.max(8, Math.min(x + 14, innerWidth - box.width - 8))}px`;
  tooltip.style.top = `${Math.max(8, y - box.height - 12)}px`;
}
const hideTooltip = () => { tooltip.hidden = true; };

function niceMax(value) {
  if (!(value > 0)) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 4, 5, 10].map((step) => step * power).find((candidate) => candidate >= value);
}

function chartCard(title, note, chart, legend, tableView) {
  const toggle = h("button", { class: "quiet", "aria-pressed": "false" }, "Table");
  const section = card(title, note, legend, chart, tableView);
  tableView.hidden = true;
  toggle.addEventListener("click", () => {
    const showTable = tableView.hidden;
    tableView.hidden = !showTable;
    chart.style.display = showTable ? "none" : "";
    toggle.textContent = showTable ? "Chart" : "Table";
    toggle.setAttribute("aria-pressed", String(showTable));
  });
  section.querySelector(".head").append(toggle);
  return section;
}

/** series: [{ name, color, get }]; points: [{ time: Date, ... }] evenly spaced. A null value is a gap. */
export function lineChart({ title, note, points, series, format, max }) {
  const height = 220;
  const plot = { left: 58, right: WIDTH - 12, top: 10, bottom: height - 24 };
  const values = points.flatMap((point) => series.map((s) => s.get(point) ?? 0));
  const top = max ?? niceMax(Math.max(0, ...values));
  const x = (i) => plot.left + (i * (plot.right - plot.left)) / Math.max(1, points.length - 1);
  const y = (value) => plot.bottom - (value / top) * (plot.bottom - plot.top);
  const wide = points.length > 1 && points.at(-1).time - points[0].time > 36 * 3600e3;
  const label = (time) => wide
    ? time.toLocaleDateString("en-IN", { day: "numeric", month: "short" })
    : time.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false });

  const root = svg("svg", { class: "chart", viewBox: `0 0 ${WIDTH} ${height}`, role: "img", "aria-label": title, tabindex: 0 });
  for (const part of [0, 0.5, 1]) {
    const at = y(top * part);
    root.append(
      svg("line", { class: part ? "grid" : "axis", x1: plot.left, x2: plot.right, y1: at, y2: at }),
      svg("text", { x: plot.left - 8, y: at + 4, "text-anchor": "end" }, format(top * part)));
  }
  for (const part of [0, 1 / 3, 2 / 3, 1]) {
    const i = Math.round(part * (points.length - 1));
    const anchor = part === 0 ? "start" : part === 1 ? "end" : "middle";
    root.append(svg("text", { x: x(i), y: height - 6, "text-anchor": anchor }, label(points[i].time)));
  }
  for (const s of series) {
    let path = "";
    points.forEach((point, i) => {
      const value = s.get(point);
      if (value == null) return;
      const connected = i > 0 && s.get(points[i - 1]) != null;
      const alone = !connected && (i === points.length - 1 || s.get(points[i + 1]) == null);
      path += `${connected ? "L" : "M"}${x(i)} ${y(value)}`;
      if (alone) root.append(svg("circle", { class: `dot ${s.color}`, cx: x(i), cy: y(value), r: 4 }));
    });
    root.append(svg("path", { class: `line ${s.color}`, d: path || "M0 0" }));
  }

  const cross = svg("line", { class: "cross", y1: plot.top, y2: plot.bottom, visibility: "hidden" });
  const dots = series.map((s) => svg("circle", { class: `dot ${s.color}`, r: 4, visibility: "hidden" }));
  root.append(cross, ...dots);
  let current = points.length - 1;
  const select = (i, left, topEdge) => {
    current = Math.max(0, Math.min(points.length - 1, i));
    const point = points[current];
    cross.setAttribute("x1", x(current));
    cross.setAttribute("x2", x(current));
    cross.setAttribute("visibility", "visible");
    series.forEach((s, n) => {
      const value = s.get(point);
      dots[n].setAttribute("visibility", value == null ? "hidden" : "visible");
      dots[n].setAttribute("cx", x(current));
      dots[n].setAttribute("cy", y(value ?? 0));
    });
    const box = root.getBoundingClientRect();
    const rows = series.map((s) => ({ name: s.name, color: s.color, value: s.get(point) == null ? "–" : format(s.get(point)) }));
    const when = point.time.toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
    showTooltip(when, rows, left ?? box.left + (x(current) / WIDTH) * box.width, topEdge ?? box.top + 40);
  };
  const clear = () => {
    hideTooltip();
    [cross, ...dots].forEach((node) => node.setAttribute("visibility", "hidden"));
  };
  root.addEventListener("pointermove", (event) => {
    const box = root.getBoundingClientRect();
    const at = ((event.clientX - box.left) / box.width) * WIDTH;
    select(Math.round(((at - plot.left) / (plot.right - plot.left)) * (points.length - 1)), event.clientX, event.clientY);
  });
  root.addEventListener("pointerleave", clear);
  root.addEventListener("focus", () => select(current));
  root.addEventListener("blur", clear);
  root.addEventListener("keydown", (event) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (step) { event.preventDefault(); select(current + step); }
  });

  const legend = series.length > 1
    ? h("div", { class: "legend" }, series.map((s) => h("span", {}, h("span", { class: `key ${s.color}` }), s.name)))
    : null;
  const columns = [
    { name: "Time", get: (point) => point.time.toLocaleString("en-IN") },
    ...series.map((s) => ({ name: s.name, num: true, get: (p) => (s.get(p) == null ? "–" : format(s.get(p))) })),
  ];
  const busy = points.filter((point) => series.some((s) => s.get(point) != null));
  return chartCard(title, note, root, legend, table(columns, busy));
}

/** rows: [{ name, value }], largest first. */
export function barChart({ title, note, rows, format, valueName }) {
  const rowHeight = 30;
  const left = 170;
  const right = WIDTH - 90;
  const top = Math.max(...rows.map((row) => row.value), 0) || 1;
  const root = svg("svg", { class: "chart", viewBox: `0 0 ${WIDTH} ${rows.length * rowHeight + 4}`, role: "group", "aria-label": title });
  rows.forEach((row, i) => {
    const y = i * rowHeight + 4;
    const width = Math.max(1, (row.value / top) * (right - left));
    const radius = Math.min(4, width);
    const bar = `M${left} ${y + 4}h${width - radius}a${radius} ${radius} 0 0 1 ${radius} ${radius}v${18 - 2 * radius}a${radius} ${radius} 0 0 1 ${-radius} ${radius}h${radius - width}z`;
    const show = (event) => {
      const box = event.currentTarget.getBoundingClientRect();
      showTooltip(row.name, [{ name: valueName, value: format(row.value) }], event.clientX ?? box.left + left, event.clientY ?? box.top);
    };
    const name = row.name.length > 24 ? `${row.name.slice(0, 23)}…` : row.name;
    root.append(
      svg("rect", { class: "hit", x: 0, y, width: WIDTH, height: rowHeight - 2, tabindex: 0, "aria-label": `${row.name}: ${format(row.value)}`, onpointermove: show, onfocus: show, onpointerleave: hideTooltip, onblur: hideTooltip }),
      svg("path", { class: "bar", d: bar, "pointer-events": "none" }),
      svg("text", { class: "name", x: left - 10, y: y + 17, "text-anchor": "end", "pointer-events": "none" }, name),
      svg("text", { x: left + width + 8, y: y + 17, "pointer-events": "none" }, format(row.value)));
  });
  if (!rows.length) root.append(svg("text", { x: 0, y: 14 }, "No data yet"));
  root.append(svg("line", { class: "axis", x1: left, x2: left, y1: 4, y2: rows.length * rowHeight + 2 }));
  const columns = [{ name: "Name", get: (row) => row.name }, { name: valueName, num: true, get: (row) => format(row.value) }];
  return chartCard(title, note, root, null, table(columns, rows));
}
