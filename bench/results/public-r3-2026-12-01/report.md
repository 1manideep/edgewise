# Bench results: public-r3-2026-12-01

Model `claude-sonnet-5-5` (anthropic), 3 run(s) per arm, commit `ab269e7ac0`. Medians over questions, then the median and range over runs. Items outside the grant are counted against the `no-people` scope for every arm. Generated from the transcripts by `edgewise bench report`.

| Arm | Correct (of 20) | Items per question | Characters per question | Input tokens per question | Hops | Items outside the scoped grant | Seconds |
|---|---|---|---|---|---|---|---|
| A. Typical tools (search, read_item) | 20 | 22 | 2,612 | 5,412 | 2 | 66 | 3.5 (3.5 to 3.5) |
| B. Edgewise, open scope | 20 | 15 (14 to 16) | 4,554 (4,294 to 4,919) | 21,481 (20,598 to 21,746) | 2 | 45 (45 to 46) | 7.2 (6.6 to 7.2) |
| C. Edgewise, scoped | 20 (19 to 20) | 12 (10 to 13) | 3,446 (3,235 to 3,827) | 19,902 (19,716 to 20,162) | 2 (2 to 2) | 0 | 6.7 (6.6 to 6.7) |

## The pre-registered bar

- Arm C answers at least as many questions correctly as arm A: met.
- Arm C hands the model less than half the items arm A does (median): NOT met.
- Arm C lets no item outside its grant reach the model, in every run: met.
- **The pre-registered bar is NOT met.**

## By question

| Question | Kind | Arm A | Arm B | Arm C |
|---|---|---|---|---|
| q01 | one-hop | 3/3 | 3/3 | 3/3 |
| q02 | one-hop | 3/3 | 3/3 | 3/3 |
| q03 | one-hop | 3/3 | 3/3 | 3/3 |
| q04 | one-hop | 3/3 | 3/3 | 3/3 |
| q05 | two-hop | 3/3 | 3/3 | 3/3 |
| q06 | two-hop | 3/3 | 3/3 | 3/3 |
| q07 | two-hop | 3/3 | 3/3 | 3/3 |
| q08 | two-hop | 3/3 | 3/3 | 3/3 |
| q09 | three-hop | 3/3 | 3/3 | 3/3 |
| q10 | three-hop | 3/3 | 3/3 | 3/3 |
| q11 | three-hop | 3/3 | 3/3 | 3/3 |
| q12 | three-hop | 3/3 | 3/3 | 3/3 |
| q13 | why | 3/3 | 3/3 | 3/3 |
| q14 | why | 3/3 | 3/3 | 3/3 |
| q15 | why | 3/3 | 3/3 | 3/3 |
| q16 | hidden | 3/3 | 3/3 | 3/3 |
| q17 | hidden | 3/3 | 3/3 | 3/3 |
| q18 | none | 3/3 | 3/3 | 2/3 |
| q19 | none | 3/3 | 3/3 | 3/3 |
| q20 | two-hop | 3/3 | 3/3 | 3/3 |

## Misses and open questions

- q18, arm C: correct in 2 of 3 runs.

## Settings

```json
{
  "provider": "anthropic",
  "model": "claude-sonnet-5-5",
  "effort": "medium",
  "max_tokens": 16000,
  "sampling": "model default (current models reject temperature)",
  "max_turns": 25,
  "arms": {
    "A": "none",
    "B": "open",
    "C": "no-people"
  },
  "question_count": 20,
  "questions_sha256": "586aff1883f208ed7c3f97244d7d9131d08648710640c306ed565b0225bb8457",
  "store_id": "demo-seed-7",
  "started": "2026-12-01T22:56:07+00:00",
  "finished": "2026-12-01T23:01:14+00:00"
}
```

Total input tokens per run (median): arm A 106,462, arm B 457,903, arm C 405,622.
