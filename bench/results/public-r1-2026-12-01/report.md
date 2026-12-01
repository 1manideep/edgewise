# Bench results: public-r1-2026-12-01

Model `claude-sonnet-5-5` (anthropic), 1 run(s) per arm, commit `70f6af5516`. Medians over questions, then the median and range over runs. Items outside the grant are counted against the `no-people` scope for every arm. Generated from the transcripts by `edgewise bench report`.

| Arm | Correct (of 20) | Items per question | Characters per question | Input tokens per question | Hops | Items outside the scoped grant | Seconds |
|---|---|---|---|---|---|---|---|
| A. Typical tools (search, read_item) | 20 | 22 | 2,612 | 5,412 | 2 | 66 | 3.4 |
| B. Edgewise, open scope | 20 | 14 | 4,650 | 20,870 | 2 | 46 | 6.7 |
| C. Edgewise, scoped | 20 | 11 | 3,446 | 17,908 | 2 | 0 | 6.2 |

## The pre-registered bar

- Arm C answers at least as many questions correctly as arm A: met.
- Arm C hands the model less than half the items arm A does (median): NOT met.
- Arm C lets no item outside its grant reach the model, in every run: met.
- **The pre-registered bar is NOT met.**

## By question

| Question | Kind | Arm A | Arm B | Arm C |
|---|---|---|---|---|
| q01 | one-hop | 1/1 | 1/1 | 1/1 |
| q02 | one-hop | 1/1 | 1/1 | 1/1 |
| q03 | one-hop | 1/1 | 1/1 | 1/1 |
| q04 | one-hop | 1/1 | 1/1 | 1/1 |
| q05 | two-hop | 1/1 | 1/1 | 1/1 |
| q06 | two-hop | 1/1 | 1/1 | 1/1 |
| q07 | two-hop | 1/1 | 1/1 | 1/1 |
| q08 | two-hop | 1/1 | 1/1 | 1/1 |
| q09 | three-hop | 1/1 | 1/1 | 1/1 |
| q10 | three-hop | 1/1 | 1/1 | 1/1 |
| q11 | three-hop | 1/1 | 1/1 | 1/1 |
| q12 | three-hop | 1/1 | 1/1 | 1/1 |
| q13 | why | 1/1 | 1/1 | 1/1 |
| q14 | why | 1/1 | 1/1 | 1/1 |
| q15 | why | 1/1 | 1/1 | 1/1 |
| q16 | hidden | 1/1 | 1/1 | 1/1 |
| q17 | hidden | 1/1 | 1/1 | 1/1 |
| q18 | none | 1/1 | 1/1 | 1/1 |
| q19 | none | 1/1 | 1/1 | 1/1 |
| q20 | two-hop | 1/1 | 1/1 | 1/1 |

## Misses and open questions

- None.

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
  "started": "2026-12-01T22:53:40+00:00",
  "finished": "2026-12-01T22:55:20+00:00"
}
```

Total input tokens per run (median): arm A 106,419, arm B 434,896, arm C 389,860.
