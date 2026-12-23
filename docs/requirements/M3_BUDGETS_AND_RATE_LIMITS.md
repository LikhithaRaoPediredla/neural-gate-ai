# M3: Budgets and rate limits

> Per-team token and ₹ budgets, per-key requests per minute, clear 429s. Usage accounting matches provider token counts.

| Asked for | How it is done | Code |
| --- | --- | --- |
| Token and ₹ budgets per team | Monthly totals in Redis, checked before each call | `gateway/limits/budget.py` |
| Requests per minute per key | An exact 60-second sliding window | `gateway/limits/rate_limit.py` |
| Clear 429s | A code, a readable message and `Retry-After` | both files |
| Usage matches the provider | The provider's own token counts are charged | `gateway/pipeline.py`, `common/pricing.py` |

## Rate limit

Redis stores the time of each accepted request of a key. For a new request, one script removes entries older than 60 seconds, counts the rest, and either adds this request or refuses it.

- **Exact:** a counter that resets every minute would allow a double burst around the reset. A sliding window does not.
- **Safe with parallel requests:** the script runs as one step. In a test, 20 simultaneous requests with a limit of 5 gave exactly 5 successes.
- Refused requests are not counted, so a client that keeps retrying is not locked out forever.

## Budget

```mermaid
sequenceDiagram
  participant G as Gateway
  participant R as Redis
  participant P as Provider
  G->>R: Reserve an estimate
  R-->>G: OK, or budget used up (429)
  G->>P: Request
  P-->>G: Answer and token counts
  G->>R: Release the reservation, add the real cost
```

- **Why reserve:** without it, 50 parallel requests could all see the same last rupee and spend it.
- **The estimate:** characters divided by 4 for the input, plus up to 512 output tokens.
- **The rule:** a request is admitted while anything is left, counting running requests. The last one can therefore overshoot a little, but a small budget is never refused before it has been used.
- **A crashed process** cannot hold budget: a reservation expires after 180 seconds.
- **Month:** the calendar month in India.

## Cost

`cost = (input tokens × input price + output tokens × output price) × ₹92.8 per USD`

Prices are in `config/prices.yaml`. Amounts are whole **micro-rupees** (millionths), calculated with exact decimals and rounded up, so adding many small amounts does not drift.

**Example:** 1,000 input and 200 output tokens on Gemini 3.5 Flash-Lite ($0.30 and $2.50 per million) cost $0.0008, which is ₹0.07424.

### Matching the provider's counts

- Usage is taken from the provider's response. For streams, the gateway asks for it explicitly.
- Reasoning tokens that a provider reports only in its total are counted as output, because they are billed.
- A repaired JSON answer took two calls, and both are charged.
- Only when a stream ends before the provider reported usage is it estimated. The trace then says `usage_estimated: true`.

## The two 429s

| | Rate limit | Budget |
| --- | --- | --- |
| `error.code` | `rate_limit_exceeded` | `budget_exceeded` |
| `Retry-After` | Seconds until a request fits again | Seconds until next month |
| OpenAI SDK retries? | Yes | No: `x-should-retry: false` tells it not to |

Successful responses of a limited key carry `X-RateLimit-Limit-Requests` and `X-RateLimit-Remaining-Requests`.

## Show it

Two requests are allowed, the third is refused:

```sh
KEY=$(new_team '{"rpm":2}')
for i in 1 2 3; do ask -d '{"model":"auto","messages":[{"role":"user","content":"Hi"}]}' -w '\n%{http_code}\n'; done
```

A tiny budget allows the first request and refuses the next:

```sh
KEY=$(new_team '{"budget_inr":0.000001}')
for i in 1 2; do ask -d '{"model":"auto","messages":[{"role":"user","content":"Hi"}]}' -w '\n%{http_code}\n'; done
```

What a team has used:

```sh
curl -s $B/v1/usage -H "Authorization: Bearer $KEY"
```

## Questions you may be asked

**What if Redis is down?**
Both limits let requests through. We chose this because blocking 40 teams is worse than a short time without limits. Traces still record all spending.

**Which comes first?**
The rate limit is the first step. The budget is checked just before the cache and the provider.

**Do cached answers cost anything?**
No tokens and no money. They count towards the rate limit.

**Why is the budget checked before the cache?**
So a team over its budget always gets the same clear refusal, not an answer now and then.

**Who pays when a request falls back?**
The team pays for the model that answered. Failed attempts are not charged.

**You use free tiers. Why charge at all?**
List prices are used, so budgets and comparisons mean something.

**Why a fixed exchange rate?**
The same usage then always costs the same. It is one line in the configuration.

## Known limits

- The last requests of a budget can overshoot slightly.
- The token budget is set in the dashboard or admin API. The graders' hook accepts only `rpm` and `budget_inr`, as the brief defines it.
- The rate limit of an existing key cannot be changed; create a new key with the wanted limit.
- If Redis lost its data, this month's totals would restart from zero. It writes to disk to prevent that.

**Tests:** `tests/contract/test_limits.py`, `tests/gateway/test_limits_and_tracing.py`, the limit tests in `tests/contract/test_api_contract.py`, and `test_traces_match_what_clients_were_told` in `tests/contract/test_admin_api.py`.
