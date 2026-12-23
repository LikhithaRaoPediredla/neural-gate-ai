# NeuralGate AI

An OpenAI-compatible LLM gateway for Tomato's product teams: one API in front of several providers,
with routing, automatic fallback and a shared circuit breaker.

[How each requirement is met](docs/requirements/README.md) · [Architecture](docs/ARCHITECTURE.md) · [Walkthrough](docs/WALKTHROUGH.md) · [Code guide](docs/CODE_GUIDE.md) · [Semantic cache](docs/SEMANTIC_CACHE.md) · [Database](docs/DATABASE.md) · [Project structure](docs/PROJECT_STRUCTURE.md)

## Run it

Only Docker is needed. Without API keys, two mock providers answer.

```sh
cp .env.example .env
make up
```

Create a team and send a request:

```sh
KEY=$(curl -s -X POST localhost:8080/api/eval/team | sed 's/.*"api_key":"\([^"]*\)".*/\1/')
curl localhost:8080/v1/chat/completions -H "Authorization: Bearer $KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model": "auto", "messages": [{"role": "user", "content": "Hello"}]}'
```

To use real providers, add their keys to `.env`, set `ENABLE_MOCK_PROVIDERS=false` and run `make up` again.

## API

| Endpoint | Purpose |
| --- | --- |
| `POST /v1/chat/completions` | OpenAI-compatible chat, with streaming and tool calls |
| `GET /v1/models`, `GET /v1/usage` | Available models; the team's spend this month |
| `POST /api/teams` | Create a team (admin token) |
| `PUT /api/teams/{id}/policy` | Set a route to `cheapest`, `fastest` or `best_quality` (admin token) |
| `/admin` | Dashboard and admin pages (admin token) |
| `/mcp` | MCP server (team key or admin token) |
| `POST /agent/chat` | Refund agent (admin token) |
| `POST /api/eval/team`, `GET /api/eval/providers` | Test hooks, on when `EVAL_HOOKS_ENABLED=true` |

A model name the gateway knows is tried first. Any other name, such as `auto`, is treated as a route
and follows the team's policy. The header `X-Tomato-Chaos: fail-provider=<name>` makes a provider fail
for that request.

## Tests

```sh
make lint
make test         # unit tests
make test-stack   # contract tests against the running stack, using the OpenAI SDK
```

## Limits, budgets and traces

- **Rate limit:** an exact 60-second sliding window per API key. A refusal is a 429 with `code: rate_limit_exceeded` and `Retry-After`.
- **Budget:** monthly rupee and token limits per team, following the calendar month in India. A request reserves an estimate, then is charged what the provider reported. A refusal is a 429 with `code: budget_exceeded`. New requests are admitted while any budget is left, so the last ones can overshoot slightly.
- **If Redis is down,** both limits allow requests rather than block every team.
- **Personal data:** phone numbers, emails, Aadhaar and PAN in message text, English or Hindi, and tool-call arguments are replaced before a provider sees them. In Hindi this includes Devanagari digits, numbers read out as words ("नौ आठ सात…") and spoken addresses ("एट जीमेल डॉट कॉम"). Names, postal addresses and images are not detected.
- **Traces:** one per request, buffered in memory, queued in Redis Streams and stored in Postgres by `trace-worker`. Requests never wait for them; if the buffer fills, traces are dropped and the number is logged.
- **Reading them:** `GET /api/stats?hours=24` and `GET /api/traces?team_id=&session_id=`, with `Authorization: Bearer $ADMIN_API_TOKEN`. Send `X-Tomato-Session` to group the requests of one agent run.

## Semantic cache

The cache reuses an answer when the same team asks the same question in the same context: same system prompt, earlier messages, model and options.

- **Avoiding wrong answers:** similarity only finds candidates, because "Convert USD to INR" and "Convert INR to USD" score 0.99. An answer is reused when the wording is equivalent. If numbers, identifiers or negations differ, it never is. Other close matches are put to a small model, and anything but a clear "yes" is a miss.
- **Never cached:** requests with tools or images, chaos requests, questions about "today" or "latest", and cut-off answers.
- **Lifetime:** one hour (`CACHE_TTL_SECONDS`). Send `X-Tomato-Cache: off` for a fresh answer.
- **Cost:** a hit reports zero tokens and costs nothing, but counts towards the rate limit. A team over its budget is refused even if the answer is cached.
- **Hit rate:** `cache_hit_rate` in `GET /api/stats`; each response carries `X-Tomato-Cache: hit` or `miss`.
- **Under heavy load,** requests skip the cache rather than queue for it.

## Blocked topics

A request about a blocked topic gets a 400 with `code: blocked_topic`. All user messages are checked, in any language the embedding model supports, including Hindi. Naming the topic or a very high similarity blocks at once, a very low similarity passes, and a small model decides the rest. If that model is unavailable, a similarity threshold decides, which is less accurate. System prompts, tool results and model answers are not checked.

The small-model checks are logged and not charged to the team.

## JSON answers

With `response_format` set to `json_object` or `json_schema`, the gateway checks the answer. An invalid one gets a single repair attempt, and both attempts are charged. If the repair also fails, the request ends with a 502 and `code: invalid_json_output`, so clients never receive invalid JSON. Streamed JSON is sent once it has been checked.

## Prompts and evaluations

All of these need the admin token.

- **Versions:** `POST /api/teams/{id}/prompts` stores a prompt with `{{ variables }}`. Posting the same name again adds a version; versions never change.
- **Using one:** send `"prompt": {"name": "reply", "variables": {...}}` to `/v1/chat/completions`. Add `"version": 2` to pin a version. The response carries `X-Tomato-Prompt: reply@2`.
- **Promoting:** `POST /api/teams/{id}/prompts/{name}/promote` makes a version live in every gateway worker at once, without a deploy. Promoting an older version rolls back.
- **Datasets:** `PUT /api/teams/{id}/datasets`. Each case has variables, an optional input, the expected answer and a check: `contains`, `exact`, `json` or `judge` (a model compares the meaning).
- **Evaluations:** `POST /api/teams/{id}/evals` with versions and models. `GET /api/teams/{id}/evals/{run_id}` compares accuracy, median latency and cost for each version and model. Runs go through the gateway, so they use the team's budget and appear in its traces. An answer from a fallback model is not counted for the model being compared.

## Dashboard

Open `/admin` and sign in with `ADMIN_API_TOKEN`. It shows latency (p50 and p95), error rate, traffic, spend by team and cache hit rate; lists traces with every provider that was tried; and manages teams, limits, keys, routes, prompts and evaluations.

## Refund agent

The **Refund agent** tab in `/admin` (API: `POST /agent/chat`) is a support assistant for five demonstration orders. The model chooses among three tools; code enforces the rules:

- Tools see only the signed-in customer's orders. The model can choose neither the customer nor the amount.
- Refunds are possible for 48 hours after delivery, once per order (a database constraint). Above ₹500 a person approves.
- Every model call goes through the gateway with the agent's own team key, budget and registered prompt. **See its traces** shows one conversation.

## MCP server

Any MCP client can use the platform at `/mcp` (streamable HTTP):

```
claude mcp add --transport http tomato <URL>/mcp --header "Authorization: Bearer <team key or admin token>"
```

- **With a team key:** `ask_model`, `use_prompt`, `list_models`, `team_usage`, under that team's limits, budget and guardrails.
- **With the admin token:** `compare_teams` ("which team spent the most yesterday?") and `recent_requests`.

The server has no credentials of its own; it forwards the caller's. `GET /v1/usage` returns a team's usage over plain HTTP.

## Load test

50 concurrent streams, gateway limited to 2 CPUs (2 workers), mock provider at the pace of a real model (first token after 400 ms). Overhead is the gateway's own time before the first token, without waiting for a model.

| Scenario | Overhead p50 | p95 | p99 | Failed |
|---|---|---|---|---|
| Cache off | 0.2 ms | 0.6 ms | 0.9 ms | 0 |
| Cache on | 17.2 ms | 23.0 ms | 63.1 ms | 0 |
| **Cache and blocked topics on** | 17.9 ms | **25.9 ms** | 34.8 ms | 0 |
| Cache on, all 50 requests in the same instant | 11.2 ms | 58.0 ms | 78.5 ms | 0 |
| Cache and blocked topics on, all 50 in the same instant | 170.7 ms | 326.3 ms | 346.6 ms | 0 |

Steady traffic meets the 50 ms target. A burst of 50 simultaneous requests does not: each new text needs about 15 ms of CPU for its embedding. The cache is skipped when it would have to queue, but the topic check never is, so a team with blocked topics waits. More CPUs or gateway replicas shorten this.

About 2% of these questions needed a small model to decide whether they touch a blocked topic. That wait is reported separately, in `X-Tomato-Judge-Ms`.

Measured on a laptop with Docker, with the database and Redis outside the 2-CPU limit. `scripts/load_test.py` says how to repeat it.
