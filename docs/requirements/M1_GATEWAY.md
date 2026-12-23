# M1: Gateway

> Chat completions with streaming (SSE) and tool calls across at least 2 providers behind one API. Per-team API keys.

| Asked for | How it is done | Code |
| --- | --- | --- |
| OpenAI-compatible API | `POST /v1/chat/completions`, tested with the official OpenAI SDK | `gateway/api/chat_routes.py` |
| Streaming | Server-sent events in OpenAI's chunk format, ending with `[DONE]` | `gateway/streaming.py` |
| Tool calls | Translated in both directions for each provider, streamed or not | `gateway/providers/` |
| At least 2 providers | Anthropic, Gemini and Groq are supported; a provider is on when its key is set | `config/providers.yaml` |
| Per-team keys | `Authorization: Bearer <key>`; only a hash is stored | `gateway/auth.py`, `common/core/api_keys.py` |

## How it works

1. **The key identifies the team.** The gateway hashes the key with SHA-256 and looks it up. The result is kept in memory for 10 seconds, so most requests do not touch the database.
2. **The request is checked.** Unknown fields are accepted, because OpenAI clients send many, but only known ones are forwarded.
3. **The pipeline runs** its steps in order: limits, guardrails, routing, cache, provider. See [Architecture](../ARCHITECTURE.md).
4. **An adapter translates.** Every provider's answer becomes the same internal format, so the rest of the gateway never deals with provider differences.

### What the adapters handle

| Provider | Differences that are translated |
| --- | --- |
| Anthropic | System messages move to a separate field. Tool results become user messages, and results of parallel calls are sent together. Tool arguments are objects, not text. Finish reasons have other names |
| Gemini, Groq | Accept OpenAI's format with small differences. Gemini needs a "thought signature" returned with each tool call, which the gateway keeps or replaces |

### Streaming

- The gateway waits for the provider's first token before it starts answering. Until then it can still switch to another provider.
- Usage is requested from the provider for every stream, so charging uses its count.
- If the provider breaks off in the middle, the client gets an error event and **no** `[DONE]`, so an incomplete answer is recognisable.
- If the client disconnects, the provider connection is closed and what was used is still charged.

## Show it

```sh
ask -d '{"model":"auto","messages":[{"role":"user","content":"Hello"}]}'
```

```sh
ask -N -d '{"model":"auto","stream":true,"messages":[{"role":"user","content":"Hello"}]}'
```

A tool call:

```sh
ask -d '{"model":"auto","messages":[{"role":"user","content":"Where is order 42?"}],"tools":[{"type":"function","function":{"name":"get_order","parameters":{"type":"object","properties":{"order_id":{"type":"string"}},"required":["order_id"]}}}]}'
```

A wrong key gives a 401 in OpenAI's error format:

```sh
curl -s $B/v1/chat/completions -H 'Authorization: Bearer wrong' -H 'Content-Type: application/json' -d '{"model":"auto","messages":[{"role":"user","content":"Hi"}]}'
```

## Questions you may be asked

**How does an existing app switch to this gateway?**
It changes the base URL and the key. The OpenAI SDK works unchanged.

**What happens with a model name you do not know, such as `auto`?**
It is treated as a route name and follows the team's policy. A known model name is tried first, with the others as fallbacks.

**Why hash keys with SHA-256 and not bcrypt?**
Slow hashes protect short passwords that people choose. Our keys contain 256 random bits and cannot be guessed, so a fast hash is safe, and this runs on every request.

**What if the database is down?**
Keys used recently keep working from memory, even after the 10 seconds. A key the gateway process has not seen gets a 503.

**How would you add a provider?**
With an OpenAI-style API: an entry in `config/providers.yaml`, prices, and a key setting. With its own API: one new adapter file.

**Why Python for a hot path?**
The gateway mostly waits for providers, and asynchronous code handles many waiting requests in one process. With the cache off it adds under 1 ms at p95.

## Known limits

- One answer per request (`n` must be 1).
- Anthropic's API rejects `temperature` and `top_p`, so they are dropped for it.
- There is no API or button yet to revoke a key. The database supports it, and a revoked key stops working within 10 seconds.
- Only chat completions are offered, not embeddings or images.

**Tests:** `tests/contract/test_api_contract.py` (OpenAI SDK against the running platform), `tests/gateway/test_providers.py`, `tests/gateway/test_auth.py`.
