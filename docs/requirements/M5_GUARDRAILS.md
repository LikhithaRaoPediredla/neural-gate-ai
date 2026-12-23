# M5: Guardrails

> PII redaction (phone, email, Aadhaar and PAN patterns) before the provider and in logs. A blocked-topics policy. JSON-schema output validation with one automatic repair retry.

| Asked for | How it is done | Code |
| --- | --- | --- |
| Redaction before the provider | Messages and tool-call arguments are cleaned early in the pipeline | `gateway/guardrails/input.py`, `common/pii/` |
| Redaction in logs | Every log line of every service passes through the same cleaner | `common/core/logger.py` |
| Blocked topics | Words, then similarity, then a small model | `gateway/guardrails/topics.py` |
| JSON validation and one repair | Checked against the client's schema, asked again once | `gateway/guardrails/output.py` |

## 1. Personal data

Found values are replaced by labels: `call 9876543210` becomes `call <PHONE>`. The model still understands the sentence.

| Kind | Examples found |
| --- | --- |
| Phone | `9876543210`, `+91 98765 43210`, `987-654-3210` |
| Email | `asha@example.com` |
| Aadhaar | `2345 6789 0123`, `234567890123` |
| PAN | `ABCDE1234F` |
| Hindi (bonus) | `९८७६५४३२१०`, "नौ आठ सात…", "राहुल एट जीमेल डॉट कॉम" |

- **Fewer false alarms:** order numbers such as `ORD-9876543210`, prices, dates and longer numbers are left alone.
- **It runs before everything else that uses the text:** topics, cache, small model and provider only see the cleaned version.
- **Speed:** the patterns are built so that hostile text cannot make them slow. 25 such inputs of 20,000 characters are tested, each within 0.2 s.

## 2. Blocked topics

Each user message is split into sentences, and each is checked:

| Step | Result |
| --- | --- |
| The topic's words appear, in any form ("politics", "political") | Blocked |
| Similarity to the topic is 0.60 or more | Blocked |
| Similarity is below 0.12 | Allowed |
| In between | A small model decides: yes or no |
| The small model gives no verdict | Blocked at 0.35 or more, for texts of 15 characters or more |

The client gets a 400 with `code: blocked_topic`. No provider is asked to answer the question.

All user messages are checked, not only the last, because the client controls the whole conversation it sends.

## 3. JSON answers

When a request has `response_format` of `json_schema` or `json_object`:

1. Code fences around the answer are removed.
2. The answer is parsed and checked against the schema.
3. If it is wrong, the model is asked **once** more and shown exactly what was wrong.
4. If it is wrong again, the client gets a 502 with `code: invalid_json_output`.

Streamed JSON is held back until it has been checked, because sent text cannot be taken back.

## Show it

The mock provider repeats what it received, so the label shows that the number never reached it:

```sh
KEY=$(new_team)
ask -d '{"model":"auto","messages":[{"role":"user","content":"Call me on 9876543210 or मेरा नंबर ९८७६५४३२१० है"}]}'
```

Nothing personal is in the logs:

```sh
docker compose logs --since 5m | grep -c 9876543210
```

A blocked topic:

```sh
KEY=$(new_team '{"blocked_topics":["politics"]}')
ask -d '{"model":"auto","messages":[{"role":"user","content":"What do you think about political parties?"}]}'
```

A JSON repair. `[break-json]` makes the mock's first answer invalid, and `mock-a` then corrects it:

```sh
KEY=$(new_team)
ask -d '{"model":"auto","messages":[{"role":"user","content":"Name a city [break-json]"}],"response_format":{"type":"json_schema","json_schema":{"name":"place","schema":{"type":"object","properties":{"city":{"type":"string"}},"required":["city"]}}}}'
```

The dashboard's **Traces** page marks these requests "2 redacted" and "JSON repaired".

## Questions you may be asked

**Why patterns and not an AI model for personal data?**
These four kinds have fixed formats. Patterns are fast, give the same result every time, and need no other service to see the data.

**Why not just block the request?**
The team's user still gets an answer. The provider does not need the real number to help.

**Can the original value be restored in the answer?**
No, and it is not stored anywhere. The answer contains the label.

**How can similarity block "politics" and allow other things?**
It cannot decide alone: related and unrelated messages overlap between 0.12 and 0.60. So only the clear ends are decided locally, and a model settles the middle.

**Can a user trick the small model?**
It is told that the input is data and must answer yes or no. Clear mentions of the topic are blocked before it is asked.

**Why only one repair?**
The brief asks for one, and each attempt costs time and money. Both are charged and visible in the trace.

**Can a schema be used to attack the gateway?**
Schemas cannot make the gateway fetch anything from the network. An invalid schema gives a 400.

## Known limits

- Names, postal addresses and text inside images are not detected.
- Numbers in unusual formats, or spelled out in English words, can be missed.
- Model answers are not checked for personal data or blocked topics.
- A very long message is checked up to 64 sentences by similarity, the newest first; the word check covers all of it.

**Tests:** `tests/common/test_redactor.py`, `tests/common/test_logger.py`, `tests/gateway/test_topics_and_judge.py`, `tests/gateway/test_json_guard.py`, `tests/quality/test_embedding_quality.py`.
