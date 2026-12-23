# Architecture

```mermaid
flowchart LR
  client[Team app] --> caddy[Caddy]
  agent[Refund agent] --> gateway
  mcp[MCP server] --> gateway
  caddy --> gateway[Gateway]
  caddy --> control[Control plane and dashboard]
  caddy --> agent
  caddy --> mcp
  mcp --> control
  gateway --> providers[LLM providers]
  gateway <--> redis[(Redis)]
  gateway --> pg[(Postgres, pgvector)]
  redis --> worker[Trace worker] --> pg
  control --> pg
  evals[Eval runner] --> gateway
  evals --> pg
```

Every service is the same Docker image with a different start command. They share only `common/` and talk over HTTP, Redis or Postgres.

## One request

`gateway/pipeline.py` runs these steps in order:

| Step | Where the state is | If that is down |
| --- | --- | --- |
| 1. Find the team by API key | Memory for 10 s, then Postgres | Known keys keep working |
| 2. Rate limit | Redis, one atomic script | Requests are allowed |
| 3. Fill in the registered prompt | Memory; changes arrive over Redis | A version already loaded keeps working |
| 4. Redact personal data | None | |
| 5. Check blocked topics | Local embedding model; a small LLM for unclear cases | Similarity alone decides |
| 6. Order the models by the team's policy | Memory | |
| 7. Reserve budget | Redis, one atomic script | Requests are allowed |
| 8. Look in the cache | Postgres, at most 150 ms for the search | Treated as a miss |
| 9. Call providers: breaker, retry, fallback | Breaker state in Redis | Calls are allowed |
| 10. Check JSON answers, with one repair | None | |
| 11. Charge the actual usage; hand over the trace | Redis; memory buffer | The request still succeeds |

The rule behind the last column: a failure of the platform's own storage must not stop 40 teams. Limits therefore fail open, and only an unknown key is refused when Postgres is down.

## Decisions

| Decision | Reason | What it costs |
| --- | --- | --- |
| Budgets reserve an estimate, then settle | Parallel requests cannot all spend the same last rupee | The last requests can overshoot slightly |
| Money as whole micro-rupees | No rounding drift | Conversion at the edges |
| Breaker state shared in Redis | All workers agree a provider is down | One or two short Redis calls per provider call |
| Similarity never decides a cache hit | "USD to INR" and "INR to USD" score 0.99 | Fewer hits |
| Embeddings on our own CPU | No extra provider, no cost per call, text stays here | About 15 ms of CPU per new text |
| Traces through Redis Streams | Requests never wait for Postgres | The dashboard is about a second behind |
| Evals call the public gateway | They measure what teams get | They use the team's budget |
| One server with Compose | Simple to run and explain | A server failure stops everything |

## Data

- **Postgres:** teams, key hashes, policies, prompts, evaluations, traces, cached answers, demonstration orders. Keys themselves are never stored.
- **Redis:** rate windows, monthly usage, breaker state, the trace stream, prompt-change messages, agent conversations for one hour.
- **Prompts and answers:** traces hold neither. The cache holds redacted questions and their answers for one hour.
