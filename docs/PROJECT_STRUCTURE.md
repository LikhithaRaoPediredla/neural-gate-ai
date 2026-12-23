# Project structure

Status: **confirmed 23 December 2026; built milestone by milestone, so some folders do not exist yet**
Deadline: 26 December 2026, 11:59 pm IST

NeuralGate AI is Tomato's internal LLM platform. It is one Python package containing several
services. Every service runs from the same Docker image with a different start command.

## File tree

```text
neural-gate-ai/
├── README.md                     setup, live URL, load-test numbers
├── Makefile                      make up, test, lint, seed, load
├── pyproject.toml, poetry.lock   one dependency set
├── Dockerfile                    multi-stage build, non-root user
├── docker-compose.yml            local stack
├── docker-compose.prod.yml       deployment overrides
├── alembic.ini
├── .env.example                  every setting, no secrets
├── .github/workflows/ci.yml      lint, tests, image build
│
├── config/
│   ├── providers.yaml            providers, models, quality ranks
│   └── prices.yaml               USD per token, fixed USD to INR rate
│
├── src/neural_gate/
│   ├── common/                   shared by every service
│   │   ├── core/                 config.py, logger.py, provider_config.py, api_keys.py, health.py
│   │   ├── db/
│   │   │   ├── session.py
│   │   │   ├── errors.py
│   │   │   ├── tables/           one file per table
│   │   │   └── repositories/     one file per table; the only place with SQL
│   │   ├── redis_client.py
│   │   ├── schemas/              openai.py, trace.py, policy.py
│   │   ├── pii/                  patterns.py, hindi.py, redactor.py
│   │   └── pricing.py            tokens to rupees
│   │
│   ├── gateway/                  HOT PATH
│   │   ├── main.py               app factory and lifespan
│   │   ├── api/                  chat_routes.py, model_routes.py, health_routes.py
│   │   ├── pipeline.py           the ordered steps of one request
│   │   ├── auth.py               API key to team, cached in memory
│   │   ├── errors.py             OpenAI-format error responses
│   │   ├── embedder.py           Local text embeddings, shared by cache and topics
│   │   ├── judge.py              Small-model yes/no checks for unclear cases
│   │   ├── prompts.py            finds the live prompt version
│   │   ├── limits/               rate_limit.py, budget.py
│   │   ├── guardrails/           input.py, topics.py, output.py, json_schema.py
│   │   ├── cache/                key.py, wording.py, semantic_cache.py
│   │   ├── routing/              policy.py, executor.py, resilience.py, chaos.py
│   │   ├── providers/            base.py, http_pool.py, anthropic.py, openai_compatible.py, mock.py, registry.py
│   │   ├── streaming.py          SSE output
│   │   └── tracing.py            in-memory buffer to Redis Streams
│   │
│   ├── control_plane/
│   │   ├── main.py
│   │   ├── api/                  team, policy, prompt, eval, dashboard and eval-hook routes
│   │   ├── services/             business rules between routes and repositories
│   │   ├── templates/            admin pages and dashboard
│   │   └── static/
│   │
│   ├── trace_worker/             main.py, consumer.py
│   ├── eval_runner/              main.py, runner.py, scorers.py, compare.py
│   ├── refund_agent/             main.py, agent.py, tools.py, orders_db.py
│   └── mcp_server/               main.py, tools.py
│
├── migrations/                   Alembic
├── seeds/                        demo teams, orders, prompts, eval datasets
├── infra/                        Caddyfile, deploy script
├── perf/                         load test, SLO check, results summary
├── tests/                        mirrors src/neural_gate, plus:
│   ├── conftest.py
│   ├── integration/              real Postgres and Redis, mock provider
│   └── contract/                 the brief's API, chaos header and test hooks
└── docs/
    ├── PROJECT_STRUCTURE.md      this file
    ├── ARCHITECTURE.md
    └── WALKTHROUGH.md            answers to the four walkthrough questions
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
| `mcp_server` | Bonus: answers questions about spend and usage | Only the bonus is affected |

Caddy sits in front and gives the graders one HTTPS address: `/v1` goes to the gateway, and `/api`
and `/admin` go to the control plane.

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
| Mock upstream, SLO check and saved results in `perf/` | Load test for the 50 ms target |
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

New libraries: `redis`, `pgvector`, `alembic`, `fastembed` (local embeddings), `jsonschema`, `jinja2`,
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
