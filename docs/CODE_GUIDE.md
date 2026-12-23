# Code guide: what each folder in `src/neural_gate` does

There are seven folders: one shared library (`common`) and six programs. All six programs run from the same Docker image, each with its own start command.

| Folder | In one sentence | Runs as | Reached at |
| --- | --- | --- | --- |
| [`common`](#common) | Code that several programs need | Not a program | |
| [`gateway`](#gateway) | Answers every LLM request from the teams | Web service | `/v1/*`, `/health/*` |
| [`control_plane`](#control_plane) | Manages teams, keys, limits and prompts; serves the dashboard | Web service | `/api/*`, `/admin` |
| [`trace_worker`](#trace_worker) | Saves the record of each request to the database | Background worker | |
| [`eval_runner`](#eval_runner) | Tests prompt versions on several models | Background worker | |
| [`refund_agent`](#refund_agent) | Example AI agent that uses the gateway | Web service | `/agent/*` |
| [`mcp_server`](#mcp_server) | Lets AI tools such as Claude Code use the platform | Web service | `/mcp` |

**How they connect:** programs import from `common`, never from each other. They work together through HTTP, Redis (fast shared state) and Postgres (permanent storage).

**An example.** A team sends a chat request:

1. The `gateway` checks the key, limits and content, calls a provider and returns the answer.
2. It puts a record of the request, called a trace, into a Redis queue.
3. The `trace_worker` moves that trace to Postgres.
4. The `control_plane` reads it from there and shows it on the dashboard.

---

## `common`

The shared library. A rule or format that two programs must agree on lives here once.

| Folder or file | What it does |
| --- | --- |
| `core/config.py` | Reads all settings from environment variables. Refuses to start with mock providers in production |
| `core/logger.py` | Writes logs as JSON and removes personal data from every line |
| `core/provider_config.py` | Loads the models and prices from `config/`. A provider without an API key is left out |
| `core/api_keys.py` | Creates API keys and hashes them. Only the hash is stored |
| `core/admin_auth.py` | Checks the admin token. If none is configured, every admin request is refused |
| `core/health.py` | `/health/live` (the program runs) and `/health/ready` (Postgres and Redis answer) |
| `db/session.py` | The pool of database connections, one per process |
| `db/tables/` | The database tables as Python classes |
| `db/repositories/` | The database queries, grouped by subject |
| `db/errors.py` | Errors such as "team not found" |
| `schemas/openai.py` | The chat request format, and the common result format every provider is translated to |
| `schemas/policy.py` | Routing strategies, and what the gateway knows about a team |
| `schemas/trace.py` | The fields recorded for each request |
| `pii/patterns.py` | Patterns for phone numbers, emails, Aadhaar and PAN, in English and Hindi |
| `pii/redactor.py` | Replaces what those patterns find with labels such as `<PHONE>` |
| `pricing.py` | Turns tokens into rupees, in whole millionths to avoid rounding errors |
| `periods.py` | "Today", "yesterday" and "this month" in Indian time |
| `prompt_template.py` | Fills `{{ name }}` variables. It only substitutes text, so a prompt cannot run code |
| `redis_client.py` | The shared Redis connection pool |

### Tables

| File | Holds |
| --- | --- |
| `team.py`, `api_key.py`, `routing_policy.py` | Teams with their budgets and blocked topics, their key hashes, and how each route picks a model |
| `trace.py` | One row per request: model, tokens, cost, timings and every provider tried. No prompt or answer text |
| `cache_entry.py` | Questions and answers the cache can reuse, with the embedding used for similarity search |
| `prompt.py` | Prompts, their versions, and which version is live |
| `evaluation.py` | Datasets, evaluation runs and the result of each case |
| `refund.py` | The refund agent's example orders and refunds |

---

## `gateway`

The most important program: every LLM call passes through it, so it must be fast and keep working when something else fails. This is the "hot path".

| File | What it does |
| --- | --- |
| `main.py` | Starts the service: connections, providers, embedding model, and the pipeline |
| `api/chat_routes.py` | `POST /v1/chat/completions`. Reads the `X-Tomato-*` headers and calls the pipeline |
| `api/model_routes.py` | `GET /v1/models` and `GET /v1/usage` |
| **`pipeline.py`** | **Runs the steps of one request in order. Read this file first** |
| `auth.py` | Finds the team for an API key. Remembers it for 10 seconds, so most requests skip the database |
| `prompts.py` | Inserts a registered prompt. Learns about a newly promoted version through Redis |
| `embedder.py` | Turns text into numbers that express its meaning, with a small model on our own CPU. Used by the cache and the topic check |
| `judge.py` | Asks a small LLM a yes/no question when local rules are not sure |
| `streaming.py` | Formats streamed answers the way OpenAI clients expect |
| `errors.py` | Formats errors the way OpenAI clients expect |
| `tracing.py` | Queues traces in memory and sends them to Redis, so a request never waits for them |

### `gateway/limits`

| File | What it does |
| --- | --- |
| `rate_limit.py` | Requests per minute for each key, counted over an exact 60-second window |
| `budget.py` | Monthly rupee and token budgets per team. Reserves an estimate before the call, then charges the real usage |

Both answer with a 429 when a limit is reached. If Redis is down, both let requests through.

### `gateway/guardrails`

| File | What it does |
| --- | --- |
| `input.py` | Removes personal data from messages and tool calls before a provider or the cache sees them |
| `topics.py` | Refuses blocked topics: first by words, then by similarity, then by asking the judge |
| `output.py` | Checks JSON answers against the schema the client asked for, and writes the one repair request |

### `gateway/cache`

| File | What it does |
| --- | --- |
| `key.py` | Decides whether a request may be cached, and what must match: team, earlier messages, options, routing strategy, prompt version |
| `semantic_cache.py` | Finds similar earlier questions and saves new answers. Any failure counts as "not found" |
| `wording.py` | Compares two questions word by word, because "USD to INR" and "INR to USD" look nearly the same to an embedding |

### `gateway/routing`

| File | What it does |
| --- | --- |
| `policy.py` | Orders the models by cheapest, fastest or best quality. Tracks how fast each model has been |
| `executor.py` | Tries the models in that order until one answers, with time limits |
| `resilience.py` | The retry and the circuit breaker, which skips a provider that keeps failing |
| `chaos.py` | The `X-Tomato-Chaos` header: pretends a provider is down for one request |

### `gateway/providers`

Everything specific to one provider stays here. The rest of the gateway sees one common format.

| File | What it does |
| --- | --- |
| `base.py` | What every provider adapter must offer, and which errors are the provider's fault |
| `anthropic.py` | Translates to and from Anthropic's API |
| `openai_compatible.py` | Used for Gemini and Groq, which accept OpenAI's format with small differences |
| `mock.py` | A fake provider for tests and load tests. Needs no network |
| `registry.py` | Creates the adapters for the enabled providers |
| `http_pool.py` | Reuses connections to providers, which saves time on every call |

---

## `control_plane`

Where people manage the platform. It is separate from the gateway so that a slow report or an error here cannot affect live LLM traffic.

| Folder or file | What it does |
| --- | --- |
| `main.py` | Starts the service and serves the dashboard with strict browser security rules |
| `schemas.py` | The shape of each request and response |
| `api/team_routes.py` | Create and change teams, keys, limits and routing |
| `api/prompt_routes.py` | Prompt versions, promotion, datasets and evaluations |
| `api/stats_routes.py` | The dashboard's figures and the list of traces |
| `api/eval_hook_routes.py` | The graders' `/api/eval/*` test hooks. They exist only when `EVAL_HOOKS_ENABLED=true` |
| `api/dependencies.py` | Shared setup for the routes, including the admin check |
| `services/` | The rules behind the routes: `team_service.py`, `prompt_service.py`, `eval_service.py` |
| `static/` | The dashboard in plain HTML, CSS and JavaScript, with no build step |

Inside `static/`, `app.js` has the pages, `charts.js` the charts, `api.js` the calls to the server, and `dom.js` small helpers that always insert data as plain text, never as HTML.

**Promoting a prompt** changes which version is live and tells the gateways through Redis, so no deployment is needed.

---

## `trace_worker`

Moves traces from the Redis queue to Postgres in batches of up to 500.

| File | What it does |
| --- | --- |
| `main.py` | Starts the worker and stops it cleanly |
| `consumer.py` | Reads, stores and then confirms each batch |

- **Nothing is lost in a crash:** a trace leaves the queue only after it is stored. Another worker takes over traces that were left unfinished for 30 seconds.
- **No duplicates:** storing the same trace twice has no effect.
- **One bad trace cannot block the rest:** the batch is split until the bad one is found and dropped.

If this worker stops, requests still succeed and the dashboard falls behind until it is back.

---

## `eval_runner`

Answers the question "is prompt v2 better than v1, and on which model?"

| File | What it does |
| --- | --- |
| `main.py` | Starts the worker, which looks for waiting evaluations |
| `runner.py` | Sends every test case through the gateway for each prompt version and model, and records the answer, time and cost |
| `grading.py` | Marks answers: `contains`, `exact` and `json` by rule; `judge` by asking a model |

- It uses the gateway like any other client, so the results show what teams would really get, and the cost counts towards the team's budget.
- The cache is off during evaluations, so every answer is new.
- If a fallback model answered, that answer is not counted for the model being tested.
- Each run gets its own temporary API key, which is revoked at the end.

The control plane starts evaluations and shows the comparison; this worker does the work in between.

---

## `refund_agent`

An example of an application built on the platform: a support assistant that handles refunds for five example orders.

| File | What it does |
| --- | --- |
| `main.py` | The web routes: chat, orders, refunds, and approval by a person |
| `agent.py` | The loop: ask the model, run the tool it chose, give it the result, repeat. Stops after 8 model calls |
| `tools.py` | The three tools: `list_orders`, `check_refund`, `issue_refund` |
| `policy.py` | The refund rules: within 48 hours, once per order, and a person approves above ₹500 |
| `setup.py` | Creates the agent's team, key, prompt and example orders at start-up |

**The model chooses what to do; code decides what is allowed.** The tools only see the signed-in customer's orders, and the model cannot choose the customer or the amount. Persuading the model therefore does not get around the rules.

---

## `mcp_server`

MCP is a standard way for AI tools to use other systems. This one file, `main.py`, offers the platform as six tools:

| Key used | Tools |
| --- | --- |
| Team API key | `ask_model`, `use_prompt`, `list_models`, `team_usage` |
| Admin token | `compare_teams` ("which team spent the most yesterday?"), `recent_requests` |

It has no access of its own. It passes the caller's key on to the gateway or the control plane, so the usual limits and permissions apply.

---

## Where to make a change

| To do this | Go to |
| --- | --- |
| Add a model or change a price | `config/providers.yaml`, `config/prices.yaml` |
| Add a provider with an OpenAI-style API | The same files, plus a key in `common/core/config.py` |
| Add a provider with its own API | A new file in `gateway/providers`, and `registry.py` |
| Add a check to every request | `gateway/guardrails`, called from `gateway/pipeline.py` |
| Detect another kind of personal data | `common/pii/patterns.py` |
| Record something new about requests | `common/schemas/trace.py`, `common/db/tables/trace.py`, and a new migration |
| Add a dashboard page | `control_plane/static/app.js`, and a route in `control_plane/api` |
| Give the refund agent a tool | `refund_agent/tools.py` |

See also [Architecture](ARCHITECTURE.md) for the order of the steps and what happens in an outage, and [Walkthrough](WALKTHROUGH.md) for the main design questions.
