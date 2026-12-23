# NeuralGate AI

An OpenAI-compatible LLM gateway for Tomato's product teams: one API in front of several providers,
with routing, automatic fallback and a shared circuit breaker.

The planned structure and scope are in [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md).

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
| `GET /v1/models` | Available models |
| `POST /api/teams` | Create a team (admin token) |
| `PUT /api/teams/{id}/policy` | Set a route to `cheapest`, `fastest` or `best_quality` (admin token) |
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
