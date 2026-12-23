# How the semantic cache works

The cache reuses an earlier answer when a team asks the same question again, even in different words. That saves money and time: a hit makes no call for a new answer and uses 0 tokens.

The code is in `src/neural_gate/gateway/cache/`.

## One database or two?

**One.** pgvector is an extension of Postgres, not a separate database. It adds a `vector` column type and the maths to compare vectors. Cached answers are ordinary rows in the table `cache_entry`, in the same Postgres that holds teams and traces.

Keeping them together means one thing to run and back up, and one query can filter by team, context and expiry while comparing vectors.

Redis is not used for cached answers. It holds limits, breaker state and queues.

## The steps

```mermaid
flowchart TD
  A[Question] --> B{May it be cached?}
  B -- no --> P[Ask a provider]
  B -- yes --> C{Exact same question stored?}
  C -- yes --> H[Return the stored answer]
  C -- no --> D[Turn it into a vector]
  D --> E{Any stored question at least 85% similar?}
  E -- no --> P
  E -- yes, up to 3 --> F{Compare the wording}
  F -- same --> H
  F -- different --> P
  F -- unsure --> G{Small model: same answer?}
  G -- clear yes --> H
  G -- anything else --> P
  P --> S[Save the answer in the background]
```

### 1. May it be cached?

These always go to a provider:

- requests with tools, images or tool calls
- questions containing words such as "today", "now", "latest", "आज" or "kal"
- chaos tests, and requests with `X-Tomato-Cache: off`

Personal data has already been replaced by labels such as `<PHONE>`, so the cache never stores what the redactor found.

### 2. What must match exactly?

Two fingerprints (SHA-256 hashes) are made:

| Column | Made from |
| --- | --- |
| `scope_hash` | Everything except the last question: requested model, options such as temperature, system prompt, earlier messages, routing strategy, registered prompt and version |
| `prompt_hash` | The last question |

A stored answer is considered only if the **team** and the **`scope_hash`** are identical. The same question under a different system prompt is therefore a different entry, and one team can never receive another team's answer.

If `prompt_hash` matches too, it is an exact repeat and the answer is returned at once.

### 3. How is the 85% match calculated?

**Text becomes a vector.** A small model on our own server (`paraphrase-multilingual-MiniLM-L12-v2`) turns the question into 384 numbers. Questions with similar meanings get vectors that point in similar directions.

**Postgres compares directions.** The measure is cosine similarity: 1 means the same direction, about 0 means unrelated. pgvector's `<=>` operator returns the distance, which is `1 - similarity`. So "at least 85% similar" is "distance of at most 0.15". In simplified form:

```sql
SELECT *, embedding <=> :question AS distance
FROM cache_entry
WHERE team_id = :team
  AND scope_hash = :scope
  AND expires_at > now()
  AND embedding <=> :question <= 0.15   -- 1 - 0.85
ORDER BY distance
LIMIT 3;
```

The score is a measure of closeness, not a probability of being right.

**There is no special vector index.** The team and context filters leave few rows, so Postgres compares all of them. That is fast at this size and never misses a match, which an approximate index can.

### 4. Why 85% is not enough

These scores were measured with our model:

| Question 1 | Question 2 | Similarity | Wording check |
| --- | --- | --- | --- |
| What is your refund policy? | Tell me about your refund policy | 0.952 | Same: hit |
| How do I cancel my order? | How can I cancel an order? | 0.970 | Unsure: ask the small model |
| **Convert USD to INR** | **Convert INR to USD** | **0.990** | Unsure: ask the small model |
| Is delivery free above 500 rupees? | Is delivery free above 200 rupees? | 0.938 | Different: miss |
| Can I cancel my order? | Can I not cancel my order? | 0.962 | Different: miss |
| How do I reset my password? | I forgot my password, how can I change it? | 0.859 | Unsure: ask the small model |
| How do I reset my password? | What are your opening hours? | 0.077 | Not reached, below 0.85 |
| How do I get a refund? | रिफंड कैसे मिलेगा? | 0.675 | Not reached, below 0.85 |

The highest score belongs to two questions with opposite answers. No threshold can fix that, so 85% only selects **candidates**.

### 5. The wording check

`wording.py` first removes what does not change a question: capitals, punctuation, polite openings such as "please tell me", small words such as "the", and simple plurals. Then:

| Result | When | What happens |
| --- | --- | --- |
| Same | The remaining words are identical, in the same order | Hit |
| Different | Numbers, identifiers or words like "not" and "नहीं" differ | Not used |
| Unsure | Anything else | One question to the small model |

Questions over 500 characters or with several lines, such as code, are only matched exactly.

### 6. The small model

It receives both questions and is asked whether one correct answer would fully serve both. Only a clear "yes" is a hit. "No", an unclear reply, an error or no reply within 2 seconds is a miss.

Only the closest unsure candidate is checked, so there is at most one such call per request. Verdicts are remembered in memory. The platform pays for this call, not the team.

### 7. Saving

After a miss, the new answer is saved in the background, so the user does not wait. Answers that were cut off are not saved. Asking the same question again refreshes its row. Each save also deletes that team's expired rows.

## Example

1. A team asks **"What is your refund policy?"** Nothing is stored, so a provider answers and the answer is saved.
2. The same team asks **"Tell me about your refund policy"**. The fingerprint differs, but the similarity is 0.952.
3. Both questions reduce to the same words, "refund policy". Hit: no provider is called.
4. Another team asks the same thing. It has no stored answer, so it is a miss.

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| `CACHE_ENABLED` | `true` | Turns the cache on or off |
| `CACHE_MIN_SIMILARITY` | `0.85` | Similarity needed to become a candidate |
| `CACHE_TTL_SECONDS` | `3600` | How long an answer is kept |
| `CACHE_LOOKUP_TIMEOUT_SECONDS` | `0.15` | Longest search before it counts as a miss |
| `JUDGE_TIMEOUT_SECONDS` | `2` | Longest wait for the small model |

A lower similarity setting gives more candidates and more small-model calls. A higher one gives fewer hits.

## When something goes wrong

- **Postgres or the embedding model fails:** it counts as a miss and a provider answers. The cache can never make a request fail.
- **Many requests at once:** each gateway process runs 2 lookups at a time. Others wait 10 ms, then skip the cache.

## Checking it

- Each response has `X-Tomato-Cache: hit` or `miss`.
- The hit rate is on the dashboard, and is `cache_hit_rate` in `GET /api/stats`.
- A hit still counts towards the rate limit, and a team over its budget is refused even if the answer is stored.

## Known limits

- It prefers a miss to a wrong answer, so some repeated questions are paid for twice.
- A Hindi question rarely matches the same question in English: the example above scores 0.675.
- An answer can be up to an hour old. After changing facts that answers depend on, wait an hour or send `X-Tomato-Cache: off`.
- The small model can be wrong. It was right on all 7 hard cases tried with Gemini, which is a small test.
