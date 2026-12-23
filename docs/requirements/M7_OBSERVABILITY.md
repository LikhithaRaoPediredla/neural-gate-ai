# M7: Observability

> A trace per request (route, provider, tokens, ₹, latency, cache hit, fallback). A dashboard with p50 and p95 latency, error rate and spend by team.

The architecture section adds: gateway → queue → trace store, which never blocks a request.

| Asked for | How it is done | Code |
| --- | --- | --- |
| A trace per request | One record, also for refused and failed requests | `common/schemas/trace.py` |
| Never blocks | Memory buffer, Redis Streams, a separate worker | `gateway/tracing.py`, `trace_worker/consumer.py` |
| Dashboard | `/admin`, with charts and a table view of each | `control_plane/static/` |
| p50, p95, error rate, spend | Calculated by Postgres from the traces | `common/db/repositories/trace_repository.py` |

## What a trace holds

| The brief asks for | Fields |
| --- | --- |
| Route | `requested_model`, `strategy` |
| Provider | `provider`, `model`, `attempts` (everything tried, with result and time) |
| Tokens | `prompt_tokens`, `completion_tokens`, `usage_estimated` |
| ₹ | `cost_micro_inr` |
| Latency | `latency_ms`, `first_token_ms`, `overhead_ms`, `judge_ms` |
| Cache hit, fallback | `cache_hit`, `fallback` |

It also has the team, status, error, prompt version, number of redacted values, JSON repair and session. It does **not** hold the question or the answer.

## The path of a trace

```mermaid
flowchart LR
  A[Request ends] --> B[Memory buffer, 10,000 places]
  B --> C[Redis Stream]
  C --> D[Trace worker, up to 500 at once]
  D --> E[(Postgres)]
  E --> F[Dashboard]
```

| If this fails | Then |
| --- | --- |
| Trace worker or Postgres | Traces wait in Redis and are stored later |
| Redis | Traces wait in the gateway's memory |
| Memory buffer is full | New traces are dropped and the number is logged. Requests still succeed |
| The worker crashes halfway | Another takes over after 30 seconds. A trace leaves the queue only once it is stored |

**Checked:** with Postgres stopped and then Redis stopped, all 20 requests succeeded, and all traces were in the database afterwards.

## How the figures are calculated

- **p50 and p95:** half of the requests, or 95% of them, were faster than this. Only answered requests are included.
- **Error rate:** requests the platform could not answer, divided by all requests. A 429 or a blocked topic is a refusal, not an error, and is shown separately.
- **Spend:** the sum of the cost of each team's traces.

## Show it

Open `$B/admin` and sign in with the admin token. The same data over the API:

```sh
curl -s "$B/api/stats?hours=24" -H "Authorization: Bearer $T" | python3 -m json.tool | head -20
curl -s "$B/api/traces?limit=1" -H "Authorization: Bearer $T" | python3 -m json.tool
```

## Questions you may be asked

**How do you know tracing never slows a request?**
The request only puts a record into memory, without waiting. Everything after that happens elsewhere.

**Why Redis Streams and not Kafka?**
Redis was already needed, and Streams keep messages until they are confirmed. Kafka would be one more system to run, without a benefit at this size.

**Why Postgres and not ClickHouse?**
It handles this amount easily. At much higher traffic, traces are the first thing to partition or move.

**Can a trace be stored twice?**
No. The queue can deliver twice, but the request ID is the primary key and a second copy is ignored.

**Why p95 and not the average?**
An average hides slow requests. p95 shows what the slowest 5% experience.

**How do I follow one agent conversation?**
Send the same `X-Tomato-Session` with each call and filter by it.

**Who can see the dashboard?**
Only someone with the admin token. It is kept in the browser tab and forgotten when the tab closes.

## Known limits

- Old traces are not deleted automatically.
- If a gateway process is killed abruptly, traces still in its memory are lost. A normal stop sends them first.
- There is one admin token, not a login per person.
- There are no alerts; someone has to look.

**Tests:** `tests/contract/test_trace_stream.py`, `tests/contract/test_admin_api.py`, `tests/gateway/test_limits_and_tracing.py`.
