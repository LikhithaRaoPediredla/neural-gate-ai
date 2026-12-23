# M6: Prompt registry and evaluations

> Versioned prompts with variables, eval datasets, and runs comparing prompt v1 versus v2 across 2 models on accuracy, latency and cost. Promote a version without a deploy.

| Asked for | How it is done | Code |
| --- | --- | --- |
| Versioned prompts | A version never changes; saving again adds the next one | `common/db/tables/prompt.py` |
| Variables | `{{ name }}`, filled in for each request | `common/prompt_template.py` |
| Datasets | Lists of cases with expected answers | `common/db/tables/evaluation.py` |
| v1 versus v2 across models | Every case runs for each version and model | `eval_runner/runner.py` |
| Accuracy, latency, cost | One comparison row for each version and model | `control_plane/services/eval_service.py` |
| Promotion without a deploy | One number in the database and a message to all gateways | `control_plane/services/prompt_service.py`, `gateway/prompts.py` |

## Using a prompt

An app names the prompt in its request, and the gateway puts the text in front of the app's own messages:

```json
{"model": "auto", "prompt": {"name": "reply", "variables": {"customer": "Asha"}}, "messages": [...]}
```

Without a `version`, the live one is used. The header `X-Tomato-Prompt: reply@2` and the trace say which version answered. This solves the brief's problem that nobody knows which version is live.

## How promotion works

1. The control plane changes `live_version` in Postgres.
2. It sends a message over Redis, and every gateway process forgets its copy of that prompt.
3. The next request loads the new version.

If the message is lost, gateways notice within 30 seconds, because their copies expire. Going back to an old version works the same way.

Cached answers belong to one prompt version, so a new version never returns answers of the old one.

## How an evaluation works

1. Starting one checks that the prompt, versions, dataset and models exist, and adds a row to `eval_run`.
2. The eval runner, a separate background program, picks it up.
3. It sends every case through the **gateway**, for each version and model, with the cache off.
4. Each answer is marked:

| Check | Passes when |
| --- | --- |
| `contains` | The expected text appears, ignoring capitals and spacing |
| `exact` | The answer is identical |
| `json` | Both are the same JSON value |
| `judge` | A model says both state the same facts |

5. The comparison shows accuracy, median latency, cost and the number of cases without an answer.

## Show it

```sh
ID=$(curl -s -X POST $B/api/teams -H "Authorization: Bearer $T" -H 'Content-Type: application/json' -d "{\"name\":\"demo-$RANDOM$RANDOM\"}" | tee /tmp/demo-team.json | sed 's/.*"team_id":\([0-9]*\).*/\1/')
KEY=$(sed 's/.*"api_key":"\([^"]*\)".*/\1/' /tmp/demo-team.json); rm /tmp/demo-team.json
admin() { curl -s -H "Authorization: Bearer $T" -H 'Content-Type: application/json' "$@"; }
admin $B/api/teams/$ID/prompts -d '{"name":"reply","messages":[{"role":"user","content":"Refund {{ item }}?"}]}'; echo
admin $B/api/teams/$ID/prompts -d '{"name":"reply","messages":[{"role":"user","content":"Kindly refund {{ item }}?"}]}'; echo
```

Version 1 is live. Promote version 2 and ask again; nothing is restarted:

```sh
Q='{"model":"auto","prompt":{"name":"reply","variables":{"item":"naan"}}}'
ask -D - -o /dev/null -d "$Q" | grep -i x-tomato-prompt
admin $B/api/teams/$ID/prompts/reply/promote -d '{"version":2}'
ask -D - -o /dev/null -d "$Q" | grep -i x-tomato-prompt
```

Compare both versions on two models:

```sh
admin -X PUT $B/api/teams/$ID/datasets -d '{"name":"basic","cases":[{"variables":{"item":"naan"},"expected":"kindly"}]}'
RUN=$(admin $B/api/teams/$ID/evals -d '{"prompt":"reply","dataset":"basic","versions":[1,2],"models":["mock-a-small","mock-b-large"]}' | sed 's/.*"run_id":\([0-9]*\).*/\1/')
sleep 5; admin $B/api/teams/$ID/evals/$RUN | python3 -m json.tool
```

The dashboard has the same under **Prompts** and **Evaluations**.

## Questions you may be asked

**Why can a version not be edited?**
If it could, "v2 scored 90%" would stop meaning anything.

**Why send evaluations through the gateway?**
They then measure what teams really get, including guardrails, and the cost is counted like any other.

**What if the tested model is down and a fallback answers?**
That answer is not used. The runner tries again, and finally marks the case as unanswered, which counts as failed.

**Does editing a dataset change old results?**
No. Each run keeps its own copy of the cases.

**What if the eval runner crashes?**
The run is started again once it has shown no progress for 5 minutes.

**Is a judging model reliable?**
Less than fixed rules, so use it only when the wording may vary. Every answer can be read in the dashboard.

**Can a variable inject instructions into the prompt?**
Its value is inserted as plain text and never treated as a template or code. The model still reads it, as with any user input.

## Known limits

- Runs use 2 requests at a time, to respect free-tier limits, so large ones take a while.
- A run counts towards the team's budget.
- Accuracy from a few cases says little; use more cases before deciding.
- Comparing two **real** models needs a second working provider key.

**Tests:** `tests/contract/test_prompts_and_evals.py`, `tests/gateway/test_prompts.py`, `tests/eval_runner/test_eval_runner.py`.
