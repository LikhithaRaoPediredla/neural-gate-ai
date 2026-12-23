# M2: Routing and resilience

> Per-route policy (cheapest, fastest, best quality). Automatic fallback on 429, 5xx and timeouts, with retries, backoff and a circuit breaker. With the chaos header on, requests must still succeed.

| Asked for | How it is done | Code |
| --- | --- | --- |
| Policy per route | Each team maps route names to a strategy | `gateway/routing/policy.py` |
| Fallback | All other models are tried in policy order | `gateway/routing/executor.py` |
| Retries and backoff | One retry after about 0.2 s, with random variation | `gateway/routing/resilience.py` |
| Circuit breaker | One per provider, shared through Redis | `gateway/routing/resilience.py` |
| Chaos header | Makes the named provider fail for that request | `gateway/routing/chaos.py` |

## How a model is chosen

The model name in the request is used as the route name. The team's policy for that route is used, else the team's `default`, else cheapest.

| Strategy | Order |
| --- | --- |
| `cheapest` | Price per token, weighing input 75% and output 25%, because typical chats send more than they receive |
| `fastest` | Measured speed: a moving average for each model, streaming and not streaming separately. It starts from a configured estimate and forgets measurements after 2 minutes |
| `best_quality` | A quality rank from 0 to 100 in `config/providers.yaml` |

The result is a list of **all** models, best first. That list is also the fallback order.

## What happens when a provider fails

| Problem | Retry the same provider? | Use the next one? | Counts for the breaker? |
| --- | --- | --- | --- |
| 429, 500, 502, 503, 504, 529 | Once | Yes | Yes |
| 429 asking to wait more than 1 s | No | Yes | Yes |
| Timeout | No, it already cost too much time | Yes | Yes |
| Connection failure | Once | Yes | Yes |
| Rejected key (401, 403) | No | Yes | Yes |
| Malformed request (400, 413, 422) | No | Yes | No, the provider is healthy |

**Time limits:** 15 s to the first token of a stream, 20 s between tokens, 60 s for a complete answer.

If every provider rejects the request as malformed, the client gets a 400. Otherwise, when all fail, it gets a 503 with `Retry-After`.

## The circuit breaker

```mermaid
stateDiagram-v2
  [*] --> Closed
  Closed --> Open: 5 failures in a row
  Open --> HalfOpen: after 15 s, next request is a probe
  HalfOpen --> Closed: probe succeeds
  HalfOpen --> Open: probe fails
```

- **Closed:** normal. **Open:** the provider is skipped at once. **Half-open:** one probe passes and the others skip.
- The state is changed by small scripts inside Redis, which run one at a time, so two workers cannot both send the probe.
- The breaker surrounds the retry: a call and its retry count as one failure.

## Show it

Name each provider as failing. The answer still arrives, from another provider:

```sh
curl -s $B/api/eval/providers; echo
for P in mock-a mock-b; do ask -D - -o /dev/null -H "X-Tomato-Chaos: fail-provider=$P" -d '{"model":"auto","messages":[{"role":"user","content":"Hi"}]}' | grep -iE '^(HTTP|x-tomato-(provider|fallback))'; done
```

In the dashboard, open **Traces** and select the request to see each provider that was tried.

To show policies, open **Teams**, select a team and change **Choose models by**.

## Questions you may be asked

**Why only one retry?**
Someone is waiting. Another provider usually answers sooner than a failing one recovers.

**Why the random variation in the delay?**
Without it, all clients that failed together would retry together and overload the provider again.

**Why keep the breaker in Redis and not in memory?**
There are several gateway processes. In memory, each would have to fail 5 times on its own before noticing an outage.

**What if Redis is down?**
The breaker allows every call. Retry and fallback still work.

**What if all circuits are open?**
The providers are tried anyway, because trying is better than refusing.

**Can your chaos tests break real traffic?**
No. Simulated failures use a separate circuit for each team and provider.

**Can a stream fall back?**
Until the first token. After that the client already has part of an answer, and another model cannot continue it.

**What if a request names a specific model?**
That model is first, and the others follow if it fails. The header `X-Tomato-Model` says which one answered.

## Known limits

- With only one real provider configured, there is nothing to fall back to.
- The speed used by `fastest` is measured separately in each gateway process.
- The quality ranks are our own judgement, not the result of a benchmark.

**Tests:** `tests/gateway/test_resilience.py`, `tests/gateway/test_policy.py`, `tests/contract/test_breaker.py` (two workers sharing one circuit), and `test_every_provider_can_fail` in `tests/contract/test_api_contract.py`.
