# M4: Semantic cache

> Embedding-based, configurable similarity threshold and TTL, isolated per team, with a hit-rate metric.

The full explanation, with the query and measured scores, is in [How the semantic cache works](../SEMANTIC_CACHE.md). This page is the summary for questions.

| Asked for | How it is done | Code |
| --- | --- | --- |
| Embedding-based | A multilingual model on our own server; vectors in Postgres with pgvector | `gateway/embedder.py` |
| Configurable threshold | `CACHE_MIN_SIMILARITY`, 0.85 by default | `common/core/config.py` |
| Configurable TTL | `CACHE_TTL_SECONDS`, one hour by default | `common/core/config.py` |
| Isolated per team | Every query filters by team | `common/db/repositories/cache_repository.py` |
| Hit-rate metric | On the dashboard and in `GET /api/stats` | `control_plane/api/stats_routes.py` |
| No wrong answers (checklist) | Similarity proposes; wording and a small model decide | `gateway/cache/wording.py`, `gateway/judge.py` |

## In five steps

1. Skip questions that need a fresh answer: tools, images, "today", "latest".
2. Look for exactly the same question in the same context.
3. Otherwise find up to 3 questions with at least 0.85 similarity.
4. Compare the wording: same is a hit; different numbers, identifiers or negations are not.
5. If unsure, ask a small model. Only a clear "yes" is a hit.

## Show it

A question and its paraphrase. The first is a miss, the second a hit with 0 tokens:

```sh
KEY=$(new_team)
ask -D - -d '{"model":"auto","messages":[{"role":"user","content":"What is your refund policy?"}]}' | grep -iE 'x-tomato-cache|usage'; sleep 1
ask -D - -d '{"model":"auto","messages":[{"role":"user","content":"Tell me about your refund policy"}]}' | grep -iE 'x-tomato-cache|usage'
```

A different amount is not a hit, although it is very similar:

```sh
ask -o /dev/null -d '{"model":"auto","messages":[{"role":"user","content":"Is delivery free above 500 rupees?"}]}'; sleep 1
ask -D - -o /dev/null -d '{"model":"auto","messages":[{"role":"user","content":"Is delivery free above 200 rupees?"}]}' | grep -i x-tomato-cache
```

Another team does not get this team's answers:

```sh
KEY=$(new_team)
ask -D - -o /dev/null -d '{"model":"auto","messages":[{"role":"user","content":"What is your refund policy?"}]}' | grep -i x-tomato-cache
```

## Questions you may be asked

**Is 85% enough to say two questions are the same?**
No. "Convert USD to INR" and "Convert INR to USD" score 0.99. That is why the threshold only selects candidates.

**Why not raise the threshold to 0.99?**
That pair would still pass, and good paraphrases, at about 0.95, would be lost.

**Is pgvector a second database?**
No, it is an extension of the same Postgres.

**Why no vector index?**
The team and context filters leave few rows, so comparing all of them is fast and never misses a match.

**Why run the embedding model yourselves?**
No cost per call, no extra provider that can fail, and the text stays on our server. It costs about 15 ms of CPU per new text.

**Can the same question under another system prompt give a wrong hit?**
No. The system prompt, earlier messages, options and prompt version must be identical.

**What if a cached answer is outdated?**
It lasts one hour at most. `X-Tomato-Cache: off` skips the cache.

**What does it do under heavy load?**
Each process runs 2 lookups at a time. Others wait 10 ms and then skip the cache.

## Known limits

- It prefers a miss to a wrong answer, so the hit rate is lower than it could be.
- A Hindi question rarely matches the same question in English.
- The dashboard's hit rate so far comes from tests, not real use.
- With mock providers the small model gives no usable verdict, so unsure pairs are always a miss locally.

**Tests:** `tests/contract/test_cache_and_topics.py`, `tests/gateway/test_semantic_cache.py`, `tests/gateway/test_wording.py`, `tests/quality/test_embedding_quality.py` (the real embedding model).
