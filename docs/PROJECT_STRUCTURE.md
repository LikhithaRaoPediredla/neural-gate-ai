# Project structure

Status: **confirmed 23 December 2026; the tree shows what is built**
Deadline: 26 December 2026, 11:59 pm IST

NeuralGate AI is Tomato's internal LLM platform. It is one Python package containing several
services. Every service runs from the same Docker image with a different start command.

## File tree

```text
neural-gate-ai/
├── README.md                     setup, features, load-test numbers
├── Makefile                      make up, lint, test, test-stack
├── pyproject.toml, poetry.lock   one dependency set
├── Dockerfile                    multi-stage build, non-root user, embedding model included
├── docker-compose.yml            the whole stack
├── .env.example                  settings, no secrets
├── .github/workflows/ci.yml      lint, unit tests, contract tests
├── config/                       providers.yaml (models, quality), prices.yaml (USD, INR rate)
│
├── src/neural_gate/
│   ├── common/                   shared by every service
│   │   ├── core/                 config, logger, provider_config, api_keys, admin_auth, health
│   │   ├── db/                   session.py, errors.py
│   │   │   ├── tables/           one file per subject
│   │   │   └── repositories/     the only place with SQL
│   │   ├── schemas/              openai.py, policy.py, trace.py
│   │   ├── pii/                  patterns.py (English and Hindi), redactor.py
│   │   └── periods.py, pricing.py, prompt_template.py, redis_client.py
│   │
│   ├── gateway/                  HOT PATH
│   │   ├── main.py               app factory and lifespan
│   │   ├── api/                  chat_routes.py, model_routes.py
│   │   ├── pipeline.py           the ordered steps of one request
│   │   ├── auth.py               API key to team, cached in memory
│   │   ├── embedder.py           local embeddings, shared by cache and topics
│   │   ├── judge.py              small-model yes/no checks for unclear cases
│   │   ├── prompts.py            finds the live prompt version
│   │   ├── limits/               rate_limit.py, budget.py
│   │   ├── guardrails/           input.py, topics.py, output.py
│   │   ├── cache/                key.py, wording.py, semantic_cache.py
│   │   ├── routing/              policy.py, executor.py, resilience.py, chaos.py
│   │   ├── providers/            anthropic.py, openai_compatible.py, mock.py, and their base
│   │   └── errors.py, streaming.py, tracing.py
│   │
│   ├── control_plane/            api/, services/, static/ (dashboard)
│   ├── trace_worker/             main.py, consumer.py
│   ├── eval_runner/              main.py, runner.py, grading.py
│   ├── refund_agent/             main.py, agent.py, tools.py, policy.py, setup.py
│   └── mcp_server/               main.py
│
├── migrations/                   Alembic
├── infra/                        Caddyfile, caddy.Dockerfile
├── scripts/                      load_test.py
├── tests/                        mirrors src/neural_gate, plus:
│   ├── contract/                 the running stack, through its public address
│   └── quality/                  the real embedding model on hard cases
└── docs/                         this file, ARCHITECTURE.md, WALKTHROUGH.md
```

## Rules that keep it tidy

1. Services import from `common`, never from each other. They communicate over HTTP, Redis or Postgres.
2. Calls go one way: routes, then services, then repositories. The gateway uses `pipeline.py` as its service layer.
3. All SQL lives in `common/db/repositories`.
4. Provider-specific code stays in `gateway/providers`. The rest of the gateway sees one common format.
5. The gateway never waits for a trace to be written.
6. Every log line passes through the redactor.

## Services

| Service | Job | If it stops |
| --- | --- | --- |
| `gateway` | Serves `/v1/chat/completions` | LLM calls fail |
| `control_plane` | Teams, keys, budgets, policies, prompts, dashboard, `/api/eval/*` | Live traffic continues; settings cannot change |
| `trace_worker` | Moves traces from Redis to Postgres | Live traffic continues; the dashboard falls behind |
| `eval_runner` | Compares prompt versions and models | Live traffic continues; evals wait |
| `refund_agent` | Reference app that calls LLMs only through the gateway | Only the demo is affected |
| `mcp_server` | Bonus: models, prompts and spend reports as MCP tools | Only the bonus is affected |

Caddy sits in front and gives the graders one HTTPS address: `/v1` goes to the gateway, and `/api`
and `/admin` go to the control plane, `/agent` to the refund agent and `/mcp` to the MCP server.

## Carried over from the reference projects

| Kept | How it is used here |
| --- | --- |
| Python 3.12, Poetry, `src/` layout | Same |
| FastAPI, Uvicorn, httpx, pydantic-settings | Same |
| SQLModel, SQLAlchemy, asyncpg | Same, async only |
| Loguru with structured JSON logs | Same, with redaction added |
| `tables/` and `repositories/` split, typed database errors | Moved to `common/db` |
| Circuit breaker with three states, one probe and an injectable clock | State moves to Redis so all gateway workers agree |
| Backoff with jitter; retry only 429, 5xx and network errors | Same, with much shorter delays |
| One pooled HTTP client per process | One per provider |
| App factory, lifespan, separate `/health/live` and `/health/ready` | Every HTTP service |
| Admin token that fails closed | Control plane |
| Multi-stage Dockerfile, non-root user, health check | One image for all services |
| Mock upstream for load tests | `scripts/load_test.py`, for the 50 ms target |
| Tests that mirror the source folders | Same |

| Changed or left out | Reason |
| --- | --- |
| GZip middleware | It can hold back streamed tokens |
| Logging every SQL query | Too much work and noise on the hot path |
| Creating tables at startup | Alembic migrations are safer with several services |
| In-process LRU cache for answers | Workers would not share it, and it cannot match by meaning |
| Kubernetes, Flux and Grafana | Too much setup for this deadline; one server with Compose is enough |
| Jenkins and SonarQube | GitHub Actions needs no server |
| pandas and plotly | SQL computes the percentiles |

New libraries: `redis`, `pgvector`, `alembic`, `fastembed` (local embeddings), `jsonschema`,
`anthropic` and `mcp`. The `openai` SDK is used only in tests, to prove compatibility.

## LLM providers

The brief requires at least two real providers. A Claude Pro subscription does not include API credits,
so it cannot be used as one.

| Order | Provider | Access | Limits to plan for |
| --- | --- | --- | --- |
| 1 | Anthropic, Claude Haiku 5.5 | Prepaid API credit | $0.10 per million input tokens, $0.50 per million output tokens |
| 2 | Google Gemini | Free tier | Set per project; shown in Google AI Studio |
| 3 | Groq | Free tier | Listed as 10 requests a minute and 100 a day per model, shared by the whole account |

Gemini and Groq both offer OpenAI-compatible endpoints, so they share one adapter. Development and CI
use two mock providers to save quota. They replace the real providers when `ENABLE_MOCK_PROVIDERS=true`,
and the services refuse to start with that setting in production.

## Scope for the deadline

| Priority | Included |
| --- | --- |
| Must ship | M1 to M8, live deployment, tests, README |
| Should ship | G1 admin UI, G2 load test, MCP server, Hindi PII detection |
| Only if time remains | G3 shadow traffic, A/B routing |
| Not planned | Kubernetes, ClickHouse, Kafka, a separate frontend app |

| Finish by (IST) | Result |
| --- | --- |
| 23 Dec, night | Skeleton, database, mock provider, CI; gateway with streaming, tool calls and API keys |
| 24 Dec, afternoon | First public deployment with test hooks; real providers connected |
| 24 Dec, night | Routing, fallback, breaker, budgets, rate limits, traces |
| 25 Dec, afternoon | Guardrails, semantic cache, dashboard |
| 25 Dec, night | Prompt registry, evals, refund agent |
| 26 Dec, afternoon | Admin UI, load test, MCP, Hindi PII |
| 26 Dec, 6 pm | Feature freeze; then only fixes, README and final checks on the live URL |

If a checkpoint slips, "should ship" items are dropped first. The freeze does not move.
