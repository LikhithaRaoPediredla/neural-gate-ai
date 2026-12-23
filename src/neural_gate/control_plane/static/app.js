import { ApiError, api, token } from "./api.js";
import { barChart, lineChart } from "./charts.js";
import { card, count, duration, h, percent, rupees, status, table } from "./dom.js";

const view = document.getElementById("view");
const notice = document.getElementById("notice");
const RANGES = [["1", "Last hour"], ["6", "Last 6 hours"], ["24", "Last 24 hours"], ["168", "Last 7 days"], ["720", "Last 30 days"]];
const STRATEGIES = ["cheapest", "fastest", "best_quality"];
const REFRESH_MS = 10_000;
const TOP_TEAMS = 10;

const state = { tab: "overview", hours: "24", teamId: "", sessionId: "", evalRun: null, customer: "Asha" };
let conversation = { id: null, turns: [] };
let teams = [];
let timer;
let renderId = 0;

const TABS = {
  overview: ["Overview", overview],
  traces: ["Traces", traces],
  teams: ["Teams", teamsPage],
  prompts: ["Prompts", prompts],
  evaluations: ["Evaluations", evaluations],
  agent: ["Refund agent", refundAgent],
};

function notify(message) {
  notice.textContent = message;
  notice.hidden = false;
  clearTimeout(notify.timer);
  notify.timer = setTimeout(() => { notice.hidden = true; }, 6000);
}

function handle(error) {
  if (error instanceof ApiError && error.status === 401) {
    token.clear();
    showLogin("That token was not accepted.");
  } else {
    notify(error.message);
  }
}

/** Run an action from a form or button, then redraw. */
function action(work, done) {
  return async (event) => {
    event.preventDefault();
    try {
      await work(event.target);
      if (done) notify(done);
      await render();
    } catch (error) {
      handle(error);
    }
  };
}

async function render() {
  clearTimeout(timer);
  const id = ++renderId;
  document.getElementById("sign-out").hidden = false;
  document.getElementById("tabs").replaceChildren(...Object.entries(TABS).map(([key, [name]]) =>
    h("button", { "aria-current": key === state.tab ? "page" : null, onclick: () => open({ tab: key }) }, name)));
  view.classList.add("loading");
  try {
    teams = await api("/teams");
    const needsTeam = state.tab === "prompts" || state.tab === "evaluations";
    if (needsTeam && !state.teamId && teams.length) state.teamId = String(teams.at(-1).team_id);
    const content = await TABS[state.tab][1]();
    if (id !== renderId) return;
    view.replaceChildren(...content.filter(Boolean));
    if (state.tab === "overview") timer = setTimeout(render, REFRESH_MS);
  } catch (error) {
    if (id === renderId) handle(error);
  } finally {
    if (id === renderId) view.classList.remove("loading");
  }
}

function open(changes) {
  Object.assign(state, changes);
  render();
}

function choose(label, key, options) {
  const items = options.map(([value, name]) => h("option", { value, selected: String(state[key]) === value }, name));
  return h("label", {}, label, h("select", { onchange: (event) => open({ [key]: event.target.value, evalRun: null }) }, items));
}
const teamOptions = () => [...teams].reverse().map((team) => [String(team.team_id), team.name]);
const filters = (...items) => h("div", { class: "row" }, items);

// Overview

async function overview() {
  const query = { hours: state.hours, team_id: state.teamId };
  const [stats, series] = await Promise.all([api("/stats", { query }), api("/stats/timeseries", { query })]);
  const totals = stats.totals;
  const tile = (name, value, note) => h("div", { class: "card tile" },
    h("div", { class: "muted" }, name), h("div", { class: "value" }, value), h("div", { class: "muted" }, note));

  const start = new Date(series.since).getTime();
  const step = series.bucket_seconds * 1000;
  const found = new Map(series.points.map((point) => [Math.round((new Date(point.start) - start) / step), point]));
  const length = Math.max(2, Math.floor((Date.now() - start) / step) + 1);
  const points = Array.from({ length }, (_, i) => ({ time: new Date(start + i * step), ...found.get(i) }));

  const spend = stats.teams.map((team) => ({ name: team.team_name, value: team.spend_inr }));
  const rest = spend.slice(TOP_TEAMS);
  const bars = spend.slice(0, TOP_TEAMS);
  if (rest.length) bars.push({ name: `${rest.length} other teams`, value: rest.reduce((sum, row) => sum + row.value, 0) });

  return [
    filters(choose("Period", "hours", RANGES), choose("Team", "teamId", [["", "All teams"], ...teamOptions()])),
    h("div", { class: "tiles" },
      tile("Requests", count(totals.requests), `${count(totals.rejected)} refused by limits or rules`),
      tile("Median latency", duration(totals.p50_ms), "p50, answered requests"),
      tile("Slow requests", duration(totals.p95_ms), "p95, answered requests"),
      tile("Error rate", percent(totals.error_rate), `${count(totals.errors)} failed, ${count(totals.fallbacks)} saved by fallback`),
      tile("Spend", rupees(totals.spend_inr), `${count(totals.tokens)} tokens`),
      tile("Cache hit rate", percent(totals.cache_hit_rate), `${count(totals.cache_hits)} answers reused`)),
    h("div", { class: "charts" },
      lineChart({
        title: "Latency", note: "Time to a complete answer", points, format: duration,
        series: [{ name: "p50", color: "s1", get: (p) => p.p50_ms }, { name: "p95", color: "s2", get: (p) => p.p95_ms }],
      }),
      lineChart({
        title: "Error rate", note: "Requests the platform could not answer", points, format: percent,
        max: Math.max(0.1, ...points.map((p) => p.error_rate ?? 0)) > 0.5 ? 1 : undefined,
        series: [{ name: "Error rate", color: "s1", get: (p) => p.error_rate }],
      }),
      lineChart({
        title: "Requests", note: "Per interval", points, format: count,
        series: [{ name: "Requests", color: "s1", get: (p) => p.requests ?? 0 }],
      }),
      barChart({ title: "Spend by team", note: "Highest first", rows: bars, format: rupees, valueName: "Spend" })),
  ];
}

// Traces

async function traces() {
  const list = await api("/traces", { query: { limit: 100, team_id: state.teamId, session_id: state.sessionId } });
  const detail = h("div", { class: "stack" });
  const show = (trace) => {
    const { attempts, ...fields } = trace;
    detail.replaceChildren(card("Trace", trace.request_id,
      table([
        { name: "Tried", get: (a) => a.provider }, { name: "Model", get: (a) => a.model },
        { name: "Result", get: (a) => a.outcome }, { name: "Time", num: true, get: (a) => duration(a.duration_ms) },
      ], attempts),
      h("h3", {}, "All fields"), h("pre", {}, JSON.stringify(fields, Object.keys(fields).sort(), 2))));
    detail.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };
  const session = h("input", { value: state.sessionId, placeholder: "Session ID" });
  return [
    h("form", { class: "row", onsubmit: (event) => { event.preventDefault(); open({ sessionId: session.value.trim() }); } },
      choose("Team", "teamId", [["", "All teams"], ...teamOptions()]),
      h("label", {}, "Session (one agent or evaluation run)", session), h("button", {}, "Apply")),
    detail,
    card("Latest requests", "Select one to see every provider that was tried", table([
      { name: "Time", get: (t) => new Date(t.created_at).toLocaleString("en-IN") },
      { name: "Team", get: (t) => t.team_name },
      { name: "Status", get: (t) => status(t.status, t.error || t.status) },
      { name: "Model", get: (t) => t.model || "–" },
      { name: "Notes", get: (t) => h("span", {}, traceNotes(t).flatMap((note) => [h("span", { class: "badge" }, note), " "])) },
      { name: "Tokens", num: true, get: (t) => count(t.prompt_tokens + t.completion_tokens) },
      { name: "Cost", num: true, get: (t) => rupees(t.cost_micro_inr / 1e6) },
      { name: "Latency", num: true, get: (t) => duration(t.latency_ms) },
    ], list, show)),
  ];
}

function traceNotes(trace) {
  return [
    trace.cache_hit && "cached", trace.fallback && "fallback", trace.json_repaired && "JSON repaired",
    trace.pii_redacted > 0 && `${trace.pii_redacted} redacted`,
    trace.prompt_name && `${trace.prompt_name}@${trace.prompt_version}`,
  ].filter(Boolean);
}

// Teams

const optionalNumber = (value) => (value === "" ? null : Number(value));
const topicList = (value) => value.split(",").map((topic) => topic.trim()).filter(Boolean);

function showKey(key) {
  const close = () => dialog.remove();
  const dialog = card("New API key", "Copy it now. It cannot be shown again.",
    h("p", {}, h("code", {}, key)),
    h("div", { class: "row" },
      h("button", { class: "primary", onclick: () => navigator.clipboard.writeText(key).then(() => notify("Copied")) }, "Copy"),
      h("button", { onclick: close }, "Done")));
  view.prepend(dialog);
}

async function teamsPage() {
  const field = (label, attributes) => h("label", {}, label, h("input", attributes));
  const create = h("form", { class: "row" },
    field("Name", { name: "name", required: true, maxlength: 100 }),
    field("Requests per minute", { name: "rpm", type: "number", min: 0, placeholder: "No limit" }),
    field("Monthly budget (₹)", { name: "budget", type: "number", min: 0, step: "any", placeholder: "No limit" }),
    field("Blocked topics", { name: "topics", placeholder: "politics, gambling" }),
    h("button", { class: "primary" }, "Create team"));
  create.addEventListener("submit", async (event) => {
    event.preventDefault();
    const { name, rpm, budget, topics } = create.elements;
    try {
      const body = { name: name.value, rpm: optionalNumber(rpm.value), budget_inr: optionalNumber(budget.value), blocked_topics: topicList(topics.value) };
      const team = await api("/teams", { method: "POST", body });
      await render();
      showKey(team.api_key);
    } catch (error) { handle(error); }
  });

  const editor = h("div", { class: "stack" });
  const edit = (team) => {
    const path = `/teams/${team.team_id}`;
    const limits = h("form", { class: "row", onsubmit: action((form) => {
      const { budget, tokens, topics } = form.elements;
      const body = { budget_inr: optionalNumber(budget.value), token_budget: optionalNumber(tokens.value), blocked_topics: topicList(topics.value) };
      return api(path, { method: "PATCH", body });
    }, "Saved. Gateways apply it within 10 seconds.") },
      field("Monthly budget (₹)", { name: "budget", type: "number", min: 0, step: "any", value: team.budget_inr }),
      field("Monthly tokens", { name: "tokens", type: "number", min: 0, value: team.token_budget }),
      field("Blocked topics", { name: "topics", value: team.blocked_topics.join(", ") }),
      h("button", { class: "primary" }, "Save limits"));
    const route = h("form", { class: "row", onsubmit: action((form) =>
      api(`${path}/policy`, { method: "PUT", body: { route: form.elements.route.value, strategy: form.elements.strategy.value } }), "Route saved") },
      field("Route", { name: "route", value: "default", required: true }),
      h("label", {}, "Choose models by", h("select", { name: "strategy" }, STRATEGIES.map((s) => h("option", { value: s }, s.replace("_", " "))))),
      h("button", {}, "Save route"));
    const key = h("form", { class: "row", onsubmit: async (event) => {
      event.preventDefault();
      try {
        const created = await api(`${path}/keys`, { method: "POST", body: { rpm: optionalNumber(event.target.elements.rpm.value) } });
        showKey(created.api_key);
      } catch (error) { handle(error); }
    } }, field("Requests per minute", { name: "rpm", type: "number", min: 0, placeholder: "No limit" }), h("button", {}, "Add API key"));
    editor.replaceChildren(card(team.name, "Limits, routing and keys", h("div", { class: "stack" }, limits, route, key)));
    editor.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };
  return [
    card("New team", "Creates the team with one API key", create),
    editor,
    card("Teams", "Select one to change it", table([
      { name: "Name", get: (t) => t.name },
      { name: "Budget per month", num: true, get: (t) => (t.budget_inr == null ? "No limit" : rupees(t.budget_inr)) },
      { name: "Tokens per month", num: true, get: (t) => (t.token_budget == null ? "No limit" : count(t.token_budget)) },
      { name: "Blocked topics", get: (t) => t.blocked_topics.join(", ") || "None" },
      { name: "Routes", get: (t) => Object.entries(t.routes).map(([name, strategy]) => `${name}: ${strategy.replace("_", " ")}`).join(", ") },
    ], [...teams].reverse(), edit)),
  ];
}

// Prompts

const noTeams = () => [card("No teams yet", "Create one in the Teams tab first.")];

async function prompts() {
  if (!teams.length) return noTeams();
  const path = `/teams/${state.teamId}/prompts`;
  const list = await api(path);
  const form = h("form", { class: "stack", onsubmit: action(() => {
    const { name, system, user } = form.elements;
    const messages = [["system", system.value], ["user", user.value]].filter(([, text]) => text.trim()).map(([role, content]) => ({ role, content }));
    return api(path, { method: "POST", body: { name: name.value, messages } });
  }, "Version saved") },
    h("label", {}, "Name", h("input", { name: "name", required: true, placeholder: "refund-reply" })),
    h("label", {}, "System message", h("textarea", { name: "system", placeholder: "You help {{ customer }} with refunds." })),
    h("label", {}, "User message (optional)", h("textarea", { name: "user" })),
    h("div", {}, h("button", { class: "primary" }, "Save version")));
  const reuse = (prompt, version) => {
    form.elements.name.value = prompt.name;
    for (const role of ["system", "user"]) {
      form.elements[role].value = version.messages.find((message) => message.role === role)?.content ?? "";
    }
    form.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };
  const versions = (prompt) => table([
    { name: "Version", get: (v) => `v${v.version}` },
    { name: "Text", get: (v) => h("pre", {}, v.messages.map((m) => `${m.role}: ${m.content}`).join("\n")) },
    { name: "Variables", get: (v) => v.variables.join(", ") || "None" },
    { name: "", get: (v) => h("div", { class: "row" },
      v.version === prompt.live_version
        ? status("ok", "Live")
        : h("button", { onclick: action(() => api(`${path}/${encodeURIComponent(prompt.name)}/promote`, { method: "POST", body: { version: v.version } }), `v${v.version} is live`) }, "Make live"),
      h("button", { class: "quiet", onclick: () => reuse(prompt, v) }, "Edit as new")) },
  ], [...prompt.versions].reverse());
  return [
    filters(choose("Team", "teamId", teamOptions())),
    ...list.map((prompt) => card(prompt.name, `Live version: v${prompt.live_version}`, versions(prompt))),
    card("New prompt or version", "Using an existing name adds a version. Write variables as {{ name }}.", form),
  ];
}

// Evaluations

const SAMPLE_CASES = JSON.stringify([{ variables: { customer: "Asha" }, input: "Where is my refund?", expected: "refund", check: "contains" }], null, 2);

async function evaluations() {
  if (!teams.length) return noTeams();
  const path = `/teams/${state.teamId}`;
  const [promptList, datasets, runs, stack] = await Promise.all(
    [api(`${path}/prompts`), api(`${path}/datasets`), api(`${path}/evals`), api("/models")]);
  if (runs.some((run) => run.status === "queued" || run.status === "running")) timer = setTimeout(render, 2000);

  const save = h("form", { class: "stack", onsubmit: action((form) =>
    api(`${path}/datasets`, { method: "PUT", body: { name: form.elements.name.value, cases: JSON.parse(form.elements.cases.value) } }), "Dataset saved") },
    h("label", {}, "Name", h("input", { name: "name", required: true })),
    h("label", {}, "Cases (check: contains, exact, json or judge)", h("textarea", { name: "cases", rows: 12 }, SAMPLE_CASES)),
    h("div", {}, h("button", {}, "Save dataset")));

  const pick = (name, options) => h("select", { name }, options.map((option) => h("option", {}, option)));
  const start = h("form", { class: "row", onsubmit: action((form) => {
    const numbers = form.elements.versions.value.split(",").map(Number);
    const models = [...form.elements.models.selectedOptions].map((option) => option.value);
    return api(`${path}/evals`, { method: "POST", body: { prompt: form.elements.prompt.value, dataset: form.elements.dataset.value, versions: numbers, models } });
  }, "Evaluation started") },
    h("label", {}, "Prompt", pick("prompt", promptList.map((p) => p.name))),
    h("label", {}, "Versions", h("input", { name: "versions", value: "1,2", pattern: "\\s*\\d+(\\s*,\\s*\\d+)*\\s*", required: true })),
    h("label", {}, "Dataset", pick("dataset", datasets.map((d) => d.name))),
    h("label", {}, "Models (select several)", h("select", { name: "models", multiple: true, required: true, size: Math.min(4, stack.models.length) },
      stack.models.map((model, i) => h("option", { selected: i < 2 }, model)))),
    h("button", { class: "primary", disabled: !promptList.length || !datasets.length }, "Start"));

  const shown = runs.find((run) => run.run_id === state.evalRun) ?? runs[0];
  return [
    filters(choose("Team", "teamId", teamOptions())),
    card("Compare versions", "Runs through the gateway, so it uses the team's budget", start),
    shown && await runCard(path, shown),
    runs.length > 1 && card("All runs", "Select one to see it", table([
      { name: "Run", get: (r) => `#${r.run_id}` }, { name: "Prompt", get: (r) => r.prompt }, { name: "Dataset", get: (r) => r.dataset },
      { name: "Status", get: (r) => `${r.status} (${r.completed} of ${r.total})` },
    ], runs, (run) => open({ evalRun: run.run_id }))),
    card("Dataset", "Saving an existing name replaces its cases", save),
  ];
}

async function runCard(path, run) {
  const detail = await api(`${path}/evals/${run.run_id}`);
  return card(`Run #${run.run_id}: ${run.prompt} on ${run.dataset}`, `${run.status}, ${run.completed} of ${run.total} answers. ${run.error}`,
    table([
      { name: "Version", get: (r) => `v${r.version}` }, { name: "Model", get: (r) => r.model },
      { name: "Accuracy", num: true, get: (r) => percent(r.accuracy) },
      { name: "Median latency", num: true, get: (r) => duration(r.median_latency_ms) },
      { name: "Cost", num: true, get: (r) => rupees(r.cost_inr) },
      { name: "No answer", num: true, get: (r) => count(r.errors) },
    ], detail.comparison),
    h("details", {}, h("summary", {}, "Every answer"), table([
      { name: "Case", get: (r) => detail.cases[r.case_index].input || JSON.stringify(detail.cases[r.case_index].variables) },
      { name: "Expected", get: (r) => detail.cases[r.case_index].expected },
      { name: "Version", get: (r) => `v${r.version}` }, { name: "Model", get: (r) => r.model },
      { name: "Result", get: (r) => (r.passed ? status("ok", "Pass") : status("error", "Fail")) },
      { name: "Answer", get: (r) => h("pre", {}, r.error || r.output) },
    ], detail.results)));
}

// Refund agent

async function refundAgent() {
  const [orders, refunds] = await Promise.all([api("/agent/orders"), api("/agent/refunds")]);
  const customers = [...new Set(orders.map((order) => order.customer))];
  const paid = (order) => order.items.reduce((sum, item) => sum + item.paid_paise, 0) / 100;
  const startOver = () => { conversation = { id: null, turns: [] }; render(); };

  const customer = h("select", { onchange: (event) => { state.customer = event.target.value; startOver(); } },
    customers.map((name) => h("option", { selected: name === state.customer }, name)));
  const turns = conversation.turns.map((turn) => h("div", { class: "turn" },
    h("strong", {}, turn.from), h("p", {}, turn.text),
    turn.steps?.length ? h("details", {}, h("summary", { class: "muted" }, `${turn.steps.length} tool calls`),
      turn.steps.map((step) => h("pre", {}, `${step.tool}(${step.arguments})\n→ ${JSON.stringify(step.result)}`))) : null));

  const message = h("input", { name: "message", required: true, maxlength: 2000, autocomplete: "off", placeholder: "The naan in my last order was missing" });
  const button = h("button", { class: "primary" }, "Send");
  const form = h("form", { class: "row chat", onsubmit: async (event) => {
    event.preventDefault();
    button.disabled = true;
    const text = message.value;
    try {
      const answer = await api("/agent/chat", { method: "POST", body: { customer: state.customer, message: text, session_id: conversation.id } });
      conversation.id = answer.session_id;
      conversation.turns.push({ from: state.customer, text }, { from: "Agent", text: answer.reply, steps: answer.steps });
      await render();
      document.querySelector(".chat input")?.focus();
    } catch (error) {
      button.disabled = false;
      handle(error);
    }
  } }, h("label", {}, "Message", message), button);

  const decide = (refund, approve) => action(() => api(`/agent/refunds/${refund.id}/decision`, { method: "POST", body: { approve } }));
  return [
    filters(h("label", {}, "Signed-in customer", customer), h("button", { onclick: startOver }, "New conversation"),
      conversation.id && h("button", { onclick: () => open({ tab: "traces", sessionId: conversation.id, teamId: "" }) }, "See its traces"),
      h("button", { class: "quiet", onclick: action(() => { conversation = { id: null, turns: [] }; return api("/agent/reset", { method: "POST" }); }, "Orders restored") }, "Restore demo orders")),
    card("Conversation", "The model chooses the tools. The refund rules are enforced in code.", h("div", { class: "stack" }, turns, form)),
    card("Refunds", "Above ₹500 a person decides", table([
      { name: "Order", get: (r) => r.order_id }, { name: "Items", get: (r) => r.items.join(", ") },
      { name: "Reason", get: (r) => r.reason.replaceAll("_", " ") },
      { name: "Amount", num: true, get: (r) => rupees(r.amount_paise / 100) },
      { name: "Status", get: (r) => (r.status === "waiting_for_approval"
        ? h("div", { class: "row" }, h("button", { onclick: decide(r, true) }, "Approve"), h("button", { onclick: decide(r, false) }, "Reject"))
        : r.status) },
    ], refunds)),
    card("Orders", null, table([
      { name: "Order", get: (o) => o.id }, { name: "Customer", get: (o) => o.customer }, { name: "Restaurant", get: (o) => o.restaurant },
      { name: "Items", get: (o) => o.items.map((item) => `${item.quantity} × ${item.name}`).join(", ") },
      { name: "Status", get: (o) => o.status.replaceAll("_", " ") }, { name: "Paid", num: true, get: (o) => rupees(paid(o)) },
    ], orders)),
  ];
}

// Sign-in

function showLogin(message) {
  clearTimeout(timer);
  renderId++;
  document.getElementById("tabs").replaceChildren();
  document.getElementById("sign-out").hidden = true;
  view.classList.remove("loading");
  const input = h("input", { type: "password", required: true, autocomplete: "off" });
  view.replaceChildren(h("form", { class: "card stack login", onsubmit: (event) => { event.preventDefault(); token.set(input.value.trim()); render(); } },
    h("h2", {}, "Sign in"), h("label", {}, "Admin token", input),
    h("p", { class: "muted" }, message ?? "The value of ADMIN_API_TOKEN. It is kept only in this browser tab."),
    h("button", { class: "primary" }, "Continue")));
  input.focus();
}

document.getElementById("sign-out").addEventListener("click", () => { token.clear(); showLogin(); });
if (token.get()) render(); else showLogin();
