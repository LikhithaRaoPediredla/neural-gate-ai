# Database tables and why they exist

The platform has **one Postgres database** with 12 tables of its own. The vector search for the cache is in the same database, through the pgvector extension. **Redis** holds short-lived state that must be very fast; it is described at the end.

```mermaid
erDiagram
  team ||--o{ api_key : has
  team ||--o{ routing_policy : has
  team ||--o{ cache_entry : has
  team ||--o{ prompt : has
  team ||--o{ dataset : has
  team ||--o{ eval_run : has
  prompt ||--|{ prompt_version : has
  eval_run ||--o{ eval_result : has
  agent_order ||--o| agent_refund : has
  team ||..o{ trace : "id only, no link"
```

| Table | One row is | Needed for |
| --- | --- | --- |
| [`team`](#team) | A product team | Budgets, guardrails |
| [`api_key`](#api_key) | A key of a team | Sign-in, rate limits |
| [`routing_policy`](#routing_policy) | How one route picks a model | Routing |
| [`trace`](#trace) | One request | Dashboard, spend by team |
| [`cache_entry`](#cache_entry) | A question and its answer | Semantic cache |
| [`prompt`](#prompt-and-prompt_version) | A named prompt | Prompt registry |
| [`prompt_version`](#prompt-and-prompt_version) | One version of it | Prompt registry |
| [`dataset`](#dataset) | A set of test cases | Evaluations |
| [`eval_run`](#eval_run-and-eval_result) | One evaluation | Evaluations |
| [`eval_result`](#eval_run-and-eval_result) | One answer in it | Evaluations |
| [`agent_order`](#agent_order-and-agent_refund) | An example order | Refund agent |
| [`agent_refund`](#agent_order-and-agent_refund) | A refund of an order | Refund agent |

There is also `alembic_version`, which Alembic uses to remember which migrations have run.

## Choices used throughout

- **Money is stored as whole numbers:** millionths of a rupee for LLM costs, paise for refunds. Decimals in floating point drift when added up many times.
- **Deleting a team deletes what belongs to it,** except its traces.
- **JSON columns** hold lists that are always read and written together, such as the messages of a prompt.
- **Rules are in the database too.** Unique constraints hold even when two requests arrive at the same moment.

---

## Teams and access

### `team`

| Column | Meaning |
| --- | --- |
| `id`, `name` | The name is unique |
| `budget_micro_inr` | Monthly budget. Empty means no limit |
| `token_budget` | Monthly tokens. Empty means no limit |
| `blocked_topics` | List of topics to refuse |
| `created_at` | |

**Why:** the team is the unit that has budgets, rules and spend. Almost everything else points to it.

### `api_key`

| Column | Meaning |
| --- | --- |
| `team_id` | The owner |
| `key_hash` | SHA-256 of the key, unique |
| `key_prefix` | The first characters, to recognise a key |
| `rpm_limit` | Requests per minute. Empty means no limit |
| `revoked_at` | When it was switched off |
| `created_at` | |

**Why a separate table:** a team can have several keys, each with its own rate limit, and replace one without stopping the others.

**Why only a hash:** someone who reads the database cannot use the keys. It is also why a key is shown only once.

### `routing_policy`

| Column | Meaning |
| --- | --- |
| `team_id`, `route` | Unique together |
| `strategy` | `cheapest`, `fastest` or `best_quality` |

**Why:** a team can use the cheapest model for one purpose and the best for another. The route named `default` applies when no other matches.

---

## Requests

### `trace`

| Columns | Meaning |
| --- | --- |
| `request_id` | Primary key |
| `created_at`, `team_id`, `team_name`, `session_id` | When, who, and which conversation or evaluation |
| `requested_model`, `strategy`, `provider`, `model` | What was asked for and what answered |
| `prompt_name`, `prompt_version` | The registered prompt used, if any |
| `status`, `status_code`, `error` | `ok`, `error` (our fault) or `rejected` (a limit or bad request) |
| `prompt_tokens`, `completion_tokens`, `usage_estimated`, `cost_micro_inr` | Usage and cost |
| `latency_ms`, `first_token_ms`, `overhead_ms`, `judge_ms` | Total time, time to the first token, our own time, and waiting for the small model |
| `stream`, `cache_hit`, `fallback`, `json_repaired`, `pii_redacted` | What happened on the way |
| `attempts` | JSON list of every provider tried, with result and time |

**Why:** the dashboard's latency, error and spend figures are calculated from this table.

**Why no link to `team`:** a trace must be stored even if its team has been deleted, so spending history is never lost. That is also why the team name is copied.

**Why `request_id` is the key:** the queue can deliver a trace twice. The second copy is ignored.

**Why no question or answer text:** traces are kept, and users' messages should not be.

Indexes on the time, on team and time, and on the session keep the dashboard's queries fast.

### `cache_entry`

| Column | Meaning |
| --- | --- |
| `team_id`, `scope_hash`, `prompt_hash` | Team, context and question. Unique together |
| `prompt`, `answer` | The text, with personal data already replaced |
| `embedding` | `vector(384)`, used for the similarity search. Empty for long questions, which are only matched exactly |
| `provider`, `model` | What wrote the answer |
| `expires_at` | One hour after saving |

**Why:** to reuse answers. **Why Postgres and not Redis:** the search must filter by team and context and compare vectors in one query. See [How the semantic cache works](SEMANTIC_CACHE.md).

---

## Prompts and evaluations

### `prompt` and `prompt_version`

| Table | Columns |
| --- | --- |
| `prompt` | `team_id` and `name` (unique together), `live_version` |
| `prompt_version` | `prompt_id` and `version` (unique together), `messages` as JSON, `created_at` |

**Why two tables:** the text of a version never changes, while which version is live does. Promoting a prompt changes one number, needs no deployment, and can be undone the same way.

### `dataset`

| Column | Meaning |
| --- | --- |
| `team_id`, `name` | Unique together |
| `cases` | JSON list: variables, input, expected answer, and how to check it |

**Why:** to test every prompt version with the same questions.

### `eval_run` and `eval_result`

| Table | Columns |
| --- | --- |
| `eval_run` | `team_id`, `prompt_name`, `dataset_name`, `versions`, `models`, `cases`, `status`, `error`, `created_at`, `heartbeat_at`, `finished_at` |
| `eval_result` | `run_id`, `version`, `model` and `case_index` (unique together), `passed`, `output`, `error`, `latency_ms`, `cost_micro_inr` |

**Why `eval_run` copies the cases:** editing a dataset later must not change what an old result means.

**Why there is a heartbeat:** the table is also the to-do list of the evaluation worker. A run whose heartbeat stops belongs to a worker that died.

**Why one row per answer:** accuracy, time and cost can be compared for each version and model, and every single answer can be inspected.

---

## Refund agent

### `agent_order` and `agent_refund`

| Table | Columns |
| --- | --- |
| `agent_order` | `id` (such as `ORD-1001`), `customer`, `restaurant`, `items` with the price paid, `status`, `closed_at` |
| `agent_refund` | `order_id` (**unique**), `items`, `amount_paise`, `reason`, `status`, `session_id`, `created_at` |

**Why:** the brief asks for an agent working on a mock orders database. These are invented orders, restored when they are a day old.

**Why `order_id` is unique:** the database itself makes a second refund impossible, whatever the model does. `session_id` links a refund to the conversation's traces.

---

## What is in Redis instead

| Key | Holds | Why not Postgres |
| --- | --- | --- |
| `rpm:<key id>` | Recent requests of a key | Checked on every request |
| `budget:<team>:<month>` | Spend and tokens this month, and running reservations | Must be checked and changed in one step on every request |
| `breaker:<provider>` | Whether a provider is being skipped | All gateway processes must see it at once |
| `traces` (a stream) | Traces waiting to be stored | Requests must not wait for Postgres |
| `prompt-changes` (messages) | "This prompt has a new live version" | A message, not data |
| `agent:<customer>:<session>` | A refund conversation, for one hour | Temporary |

The permanent record of spending is `trace`. The Redis totals exist to enforce budgets quickly, and Redis writes them to disk so they survive a restart.

## Changing a table

1. Edit the class in `src/neural_gate/common/db/tables/`.
2. Add a numbered file in `migrations/versions/`.
3. Run `docker compose run --rm migrate alembic check`, which reports any difference between the two.

Migrations run automatically before the services start.
