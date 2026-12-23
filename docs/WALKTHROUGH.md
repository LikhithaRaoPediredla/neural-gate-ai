# Walkthrough

## Where does the hot path end?

When the last token is sent and the usage is charged. In code, that is `_finish` in `gateway/pipeline.py`.

- **Before that point:** key lookup, limits, prompt, redaction, topics, cache, and the provider call.
- **After it:** the trace goes into a memory buffer (`TraceExporter.submit`, which never waits), then Redis Streams, then the trace worker writes it to Postgres. Saving an answer to the cache also happens in the background.
- **Charging is on the hot path on purpose.** The final event is sent after it, so the client's next request sees the new total.
- **If the client disconnects,** a separate task still charges and records what was used.

Check it: stop Postgres and keep sending requests with a key used in the last few seconds. They succeed, and their traces appear once Postgres is back.

## How does the circuit breaker open and close?

One circuit per provider, in Redis, so every worker sees the same state (`gateway/routing/resilience.py`).

| State | Behaviour | Leaves it when |
| --- | --- | --- |
| Closed | Calls pass. Each failure adds one; any success resets the count | 5 failures in a row: opens |
| Open | Calls skip this provider at once and use the next | After 15 s, the next request becomes a probe |
| Half-open | One probe passes, all others skip | Probe succeeds: closes. Probe fails: opens again |

- **What counts:** server errors, 429s, timeouts and network errors. A malformed request does not, because the provider is healthy.
- **Order:** the breaker surrounds the retry, so one call with its retry counts as one failure.
- **A crashed prober** cannot block recovery: its slot expires after 60 s.
- **If every circuit is open,** the providers are tried anyway, because trying is better than refusing.
- **Chaos requests use their own circuit,** so testing one provider's failure never affects real traffic.
- **Streams** can fall back until the first token. After that the client gets an error event and no `[DONE]`.

## How do you stop the cache from serving a wrong answer?

Similarity only suggests candidates. "Convert USD to INR" and "Convert INR to USD" score 0.99 and need different answers.

1. **Same context only.** The key covers the team, system prompt, earlier messages, options, routing strategy and prompt version.
2. **Some questions are never cached:** with tools or images, or about "today", "latest" or "now".
3. **The wording is compared** (`cache/wording.py`). Different numbers, identifiers or negations mean a miss. Equivalent wording is a hit.
4. **Anything unclear goes to a small model.** Only a clear "yes" is a hit. No answer in 2 s is a miss.
5. **Answers expire after an hour,** and `X-Tomato-Cache: off` skips the cache.

The result is a lower hit rate, chosen because a wrong answer costs more than a second call.

## What breaks first at 10x traffic?

| Order | What | Why | What to do |
| --- | --- | --- | --- |
| 1 | Provider quotas | Free tiers allow only a few requests a minute | Paid tiers, more keys and providers. Fallback hides short peaks only |
| 2 | Gateway CPU | Each new text needs about 15 ms for its embedding, so 2 CPUs manage roughly 130 a second. The cache is skipped under load; the topic check is not | More gateway replicas: they hold no state. Then a separate embedding service |
| 3 | Postgres | It serves the cache, the traces and the dashboard's percentiles | Partition traces by day, precompute hourly figures, move the cache to its own database |
| 4 | Redis | Several short calls per request, one instance | A replica for failover, then a cluster; keys are already per team, API key or provider |

A single server is also a single point of failure at any traffic level.

The measurements behind this are in the README's load test. With the cache off, the gateway itself adds under 1 ms at p95.
