# How each mandatory requirement is met

One document per requirement. Each has: what the brief asks and where it is in the code, how it works, how to show it, questions you may be asked, and known limits.

| | Requirement | In one sentence |
| --- | --- | --- |
| M1 | [Gateway](M1_GATEWAY.md) | One OpenAI-style API in front of several providers |
| M2 | [Routing and resilience](M2_ROUTING_AND_RESILIENCE.md) | Picks a model by policy, and uses another one when it fails |
| M3 | [Budgets and rate limits](M3_BUDGETS_AND_RATE_LIMITS.md) | Stops a team at its limit and charges real usage |
| M4 | [Semantic cache](M4_SEMANTIC_CACHE.md) | Reuses answers to questions that mean the same |
| M5 | [Guardrails](M5_GUARDRAILS.md) | Removes personal data, blocks topics, checks JSON |
| M6 | [Prompts and evaluations](M6_PROMPTS_AND_EVALS.md) | Versions prompts, compares them, switches without a deploy |
| M7 | [Observability](M7_OBSERVABILITY.md) | Records every request and shows it on a dashboard |
| M8 | [Refund agent](M8_REFUND_AGENT.md) | A real agent that works through the gateway |

## Before running the examples

Start the platform with `make up`, then run this in the project folder. Every example uses these names. They expect the mock providers, which is the local default.

```sh
B=http://localhost:8080
T=$(grep '^ADMIN_API_TOKEN=' .env | cut -d= -f2)
new_team() { curl -s -X POST $B/api/eval/team -H 'Content-Type: application/json' -d "${1:-{\}}" | sed 's/.*"api_key":"\([^"]*\)".*/\1/'; }
ask() { curl -s $B/v1/chat/completions -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' "$@"; }
KEY=$(new_team)
```

## State of real providers

- **Gemini:** tested with real calls, including the refund agent running through the whole platform.
- **Groq and Anthropic:** the code is written and tested against simulated responses. No real call has succeeded yet, because a working key is missing.

The brief asks for at least two real providers, so one more working key is needed before submitting.
