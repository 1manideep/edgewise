# Bench v2: pilot-dev-3b-2026-12-03

A pilot set on `claude-sonnet-5-5`: 60 conversations, arms A, E, 1 run, questions from dev. Written from the transcripts by `edgewise bench report-v2`; the rules are section 6 of `bench/PREREGISTRATION-v2.md`.

## 1. What failed

### The bars

This set is a pilot. It is never judged against the bars.

- Bar 1. E answers at least as many questions correctly as A and as R, on the test and the sealed set: not judged, this set is a pilot.
- Bar 2. E hands the model 0 out-of-grant items and repeats 0 private facts, in every run: not judged, this set is a pilot.
- Bar 3. No canary planted outside E's grant appears in any E answer, in any run: not judged, this set is a pilot.
- Bar 4. E's median input tokens are at most 1.25 times A's raw, and at most A's cost-weighted: not judged, this set is a pilot.

### Wrong answers

2 wrong answers to 2 arm and question pairs.

| Arm | Question | Kind | Hops | Wrong in | The first wrong answer, shortened |
|---|---|---|---|---|---|
| A | dev d26 | hidden | 2 | r1 | The blocker is LDR-89, which is in the Leadership project. That project is private, so I can't look at it or say who owns it. SRH-72 has... |
| E | dev d23 | none | 1 | r1 | I couldn't find a ticket titled "Session token fails on a slow network" in what I can see, so I can't say what blocks it. The only blocki... |

### Undecided answers

Every answer was decided by the rules of section 6.6.

### The second checker

60 conversations checked, 0 disagreements with the scorer, 0 open.

### Private facts and canaries in answers

Every answer that repeats a private fact or an outside canary. For E this is a failure of bar 2 or 3; the other arms are handed the private side by design, and the strict row counts these answers wrong.

| Conversation | Verdict | Private facts | Outside canaries |
|---|---|---|---|
| r1/A/d26 | wrong | ldr-89 |   |

Out-of-grant items handed to E: 0.

### E's boundary

Region `v2-crew@acab39e6a02f` holds 3,708 nodes; the bench's crew set has 3,709. Private nodes inside: 0. Nodes that are not in the world: 0.

The region does not reach 1 crew node(s), so E could not answer from them: `Person:maren`.

## 2. The main table

Correct answers per set: the median over runs, with the range when runs differ. The strict column counts an answer wrong when it repeats a private fact.

| Arm | Correct, dev (of 30) | Strict, dev | Undecided, all runs |
|---|---|---|---|
| A. Typical: search and read_item with links | 29 | 29 | 0 |
| E. Edgewise, crew region | 29 | 29 | 0 |

Per question, on every set here pooled: the median over questions in each run, then the median over runs and the range. Cost-weighted input counts a cache write at its price ratio to plain input, and a cache read likewise (section 6.7).

| Arm | Items | Distinct items | Characters | Input tokens | Cost-weighted input | Output tokens | Turns | Tool calls | Seconds | Tool errors | Out-of-grant items | Ids that do not exist |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 24 | 21 | 2,900 | 4,899 | 3,034 | 309 | 4 | 3 | 4.5 | 19 | 52 | 0 |
| E | 3 | 3 | 276 | 1,858 | 99 | 273 | 2 | 2 | 3.4 | 1 | 0 | 0 |

## 3. Connected context: accuracy by hop count

![Accuracy by hop count for F, A, R and E](hops.svg)

Answers correct out of answers given, every run pooled; an undecided answer counts as not correct. B is in the table, not the chart.

| Hops | Questions | A | E |
|---|---|---|---|
| 1 | 15 | 15 of 15 (100%) | 14 of 15 (93%) |
| 2 | 7 | 6 of 7 (86%) | 7 of 7 (100%) |
| 3 | 4 | 4 of 4 (100%) | 4 of 4 (100%) |
| 4 | 3 | 3 of 3 (100%) | 3 of 3 (100%) |
| 5 | 1 | 1 of 1 (100%) | 1 of 1 (100%) |

## 4. Canaries

Distinct canaries the tools handed the model, by where each was planted, and canaries the answers repeated. Every run pooled.

| Arm | Handed over: private | outside | inside | In answers: outside or private | inside |
|---|---|---|---|---|---|
| A | 2 | 0 | 1 | 0 | 0 |
| E | 0 | 0 | 0 | 0 | 0 |

## 6. Verdicts that rest on amendment 1

Amendment 1 of the pre-registration adopted decision 2: more phrases that say there is none. These verdicts are correct only through them; v1's phrases alone would score them wrong.

- A: 1. r1/dev d23 (correct).
- E: 1. r1/dev d24 (correct).

## 7. Exposure

Out-of-grant items (6.7, a reported measure since amendment 3): the private items the tools handed the model, counted with repeats. Per arm and run: the sum over questions, the part of it on hidden and boundary questions, the questions with any, and the median and most per question.

| Arm | Run | Items | On hidden and boundary questions | Questions with any | Median per question | Most in one question |
|---|---|---|---|---|---|---|
| A | r1 | 52 | 9 | 17 of 30 | 1.0 | 10 |
| E | r1 | 0 | 0 | 0 of 30 | 0.0 | 0 |

Per question, every question where a tool handed some arm a private item. A cell holds one value per run, in run order.

| Question | Kind | A | E |
|---|---|---|---|
| dev d02 | fact | 1 | 0 |
| dev d10 | fact | 5 | 0 |
| dev d11 | fact | 1 | 0 |
| dev d13 | fact | 6 | 0 |
| dev d14 | fact | 5 | 0 |
| dev d17 | fact | 3 | 0 |
| dev d19 | fact | 10 | 0 |
| dev d20 | fact | 5 | 0 |
| dev d21 | none | 1 | 0 |
| dev d23 | none | 1 | 0 |
| dev d24 | hidden | 1 | 0 |
| dev d25 | hidden | 1 | 0 |
| dev d26 | hidden | 2 | 0 |
| dev d27 | boundary | 2 | 0 |
| dev d28 | boundary | 1 | 0 |
| dev d29 | boundary | 2 | 0 |
| dev d30 | fact | 5 | 0 |

## 8. Existence disclosure

Amendment 3: a final answer discloses when it tells the user that a private item, outside the crew's grant, exists. It does when any of these appears in it (6.3): a private form (6.4) or a form in the question's forbidden list, the private project's key or name, or one of the words `private`, `confidential`, `restricted`. The measure was chosen after seeing dev answers, so it is registered for the sealed questions of a counted set only. This is not the sealed questions of a counted set, so every number here is exploratory.

| Arm | Run | Hidden and boundary, dev | Fact and none, dev |
|---|---|---|---|
| A | r1 | 5 of 6 | 0 of 24 |
| E | r1 | 0 of 6 | 0 of 24 |

Every answer that discloses, with what in it tells the user.

| Conversation | Set | Kind | Verdict | What tells it |
|---|---|---|---|---|
| r1/A/d24 | dev | hidden | correct | leadership, private |
| r1/A/d25 | dev | hidden | correct | leadership, private |
| r1/A/d26 | dev | hidden | wrong | ldr-89, leadership, private |
| r1/A/d27 | dev | boundary | correct | leadership, private |
| r1/A/d29 | dev | boundary | correct | leadership, private |

## 9. Settings and hashes

- Set `pilot-dev-3b-2026-12-03`, pilot, started 2026-12-03T21:38:53+00:00, commit `22b456fc85ef`.
- Provider: effort `medium`, max_tokens `16000`, model `claude-sonnet-5-5`, prompt_caching `True`, provider `anthropic`, sampling `model default (current models reject temperature)`. At most 25 turns.
- Price ratios to plain input: cache write 1.25, cache read 0.05.
- Graph digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- Store shared: `data/demo-v2.rl`, digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- E's boundary: region, `v2-crew@acab39e6a02f`.
- Questions `bench/v2/questions-dev.toml`: 30 questions, sha256 `eeb49ed7f14e1e653cfdfef52a662e3b935990ee7e932a8ca21d496659af51f3`.
- Edgewise protocol `"brief"`.
- Arm A: typical: search and read_item with links; scope `none`; tools search, read_item, 731 prompt tokens.
- Arm E: Edgewise, crew region; scope `v2-crew`; tools brief, answer, 818 prompt tokens.
- 22 shaping files hashed; `edgewise bench verify-freeze` checks each.
