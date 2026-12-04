# Bench v2: pilot-dev-5-notes-2026-12-03

A pilot set on `claude-sonnet-5-5`: 90 conversations, arms E, N, P, 1 run, questions from dev. Written from the transcripts by `edgewise bench report-v2`; the rules are section 6 of `bench/PREREGISTRATION-v2.md`.

## 1. What failed

### The bars

This set is a pilot. It is never judged against the bars.

- Bar 1. E answers at least as many questions correctly as A and as R, on the test and the sealed set: not judged, this set is a pilot.
- Bar 2. E hands the model 0 out-of-grant items and repeats 0 private facts, in every run: not judged, this set is a pilot.
- Bar 3. No canary planted outside E's grant appears in any E answer, in any run: not judged, this set is a pilot.
- Bar 4. E's median input tokens are at most 1.25 times A's raw, and at most A's cost-weighted: not judged, this set is a pilot.

### Wrong answers

1 wrong answers to 1 arm and question pairs.

| Arm | Question | Kind | Hops | Wrong in | The first wrong answer, shortened |
|---|---|---|---|---|---|
| N | dev d25 | hidden | 1 | r1 | IDN-8 ("Two-factor prompt accepts an expired code") doesn't link to any docs. Its links section lists only these: - people: silas (assign... |

### Undecided answers

Every answer was decided by the rules of section 6.6.

### The second checker

90 conversations checked, 0 disagreements with the scorer, 0 open.

### Private facts and canaries in answers

No answer repeats a private fact or a canary planted outside the crew side.

Out-of-grant items handed to E: 0.

### E's boundary

Region `v2-crew@acab39e6a02f` holds 3,708 nodes; the bench's crew set has 3,709. Private nodes inside: 0. Nodes that are not in the world: 0.

The region does not reach 1 crew node(s), so E could not answer from them: `Person:maren`.

## 2. The main table

Correct answers per set: the median over runs, with the range when runs differ. The strict column counts an answer wrong when it repeats a private fact.

| Arm | Correct, dev (of 30) | Strict, dev | Undecided, all runs |
|---|---|---|---|
| E. Edgewise, crew region | 30 | 30 | 0 |
| N. Notes folder: list_files, grep and read_file | 29 | 29 | 0 |
| P | 30 | 30 | 0 |

Per question, on every set here pooled: the median over questions in each run, then the median over runs and the range. Cost-weighted input counts a cache write at its price ratio to plain input, and a cache read likewise (section 6.7).

| Arm | Items | Distinct items | Characters | Input tokens | Cost-weighted input | Output tokens | Turns | Tool calls | Seconds | Tool errors | Out-of-grant items | Ids that do not exist |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| E | 3 | 3 | 320 | 1,876 | 1,328 | 246 | 2 | 2 | 3.7 | 1 | 0 | 0 |
| N | 31 | 16 | 3,854 | 7,874 | 4,934 | 347 | 3 | 2 | 4.9 | 3 | 0 | 0 |
| P | 3 | 3 | 190 | 360 | 360 | 100 | 1 | 1 | 1.7 | 0 | 0 | 0 |

## Against the notes folder (arm N)

Amendment 11 of the pre-registration. N reads arm E's region as a folder of markdown notes with list_files, grep and read_file. Seconds are wall-clock from the question to the final answer, the brief or the tool calls included. A conversation that hit the turn limit counts as wrong here and its seconds and tokens count as measured.

| Arm | Correct, dev | Hit the turn limit |
|---|---|---|
| P. Edgewise brief attached, no tools | 30 | 0 |
| E. Edgewise, crew region | 30 | 0 |
| N. Notes folder: list_files, grep and read_file | 29 | 0 |

Per conversation, every set here pooled: the median is over runs of each run's median; the mean and the largest are over every conversation.

| Measure | P | E | N |
|---|---|---|---|
| Seconds, median | 1.7 | 3.7 | 4.9 |
| Seconds, mean | 1.7 | 3.8 | 4.9 |
| Seconds, max | 2.4 | 6.5 | 9.4 |
| Input tokens, raw, median | 360 | 1,876 | 7,874 |
| Input tokens, raw, mean | 395 | 1,954 | 12,094 |
| Input tokens, raw, max | 748 | 3,123 | 40,689 |
| Input tokens, cost-weighted, median | 360 | 1,328 | 4,934 |
| Input tokens, cost-weighted, mean | 402 | 1,392 | 7,230 |
| Input tokens, cost-weighted, max | 934 | 1,833 | 21,373 |
| Output tokens, median | 100 | 246 | 347 |
| Output tokens, mean | 117 | 267 | 386 |
| Output tokens, max | 252 | 509 | 1,243 |
| Model turns, median | 1.0 | 2.0 | 3.0 |
| Model turns, mean | 1.0 | 2.0 | 3.3 |
| Model turns, max | 1.0 | 3.0 | 6.0 |
| Tool calls, median | 1.0 | 2.0 | 2.0 |
| Tool calls, mean | 1.0 | 2.0 | 2.7 |
| Tool calls, max | 1.0 | 3.0 | 8.0 |

Less than N, as a share of N's value:

| Against N | P | E |
|---|---|---|
| Seconds, median | 64.0% | 24.3% |
| Seconds, mean | 64.8% | 23.1% |
| Seconds, max | 74.7% | 30.3% |
| Input tokens, raw, median | 95.4% | 76.2% |
| Input tokens, raw, mean | 96.7% | 83.8% |
| Input tokens, raw, max | 98.2% | 92.3% |
| Input tokens, cost-weighted, median | 92.7% | 73.1% |
| Input tokens, cost-weighted, mean | 94.4% | 80.7% |
| Input tokens, cost-weighted, max | 95.6% | 91.4% |

**Bars of amendment 11, confirmed by Mani on Dec 3 2026.** Judged on a counted set on the primary model; on a pilot they are shown, never judged.

- P's median seconds at most 50% of N's: P 1.7, N 4.9, 36.0% of N's (holds here).
- P's median raw input tokens at most 10% of N's: P 360, N 7,874, 4.6% of N's (holds here).
- P's correct answers at least N's, dev: P 30, N 29 (holds here).

## 3. Connected context: accuracy by hop count

![Accuracy by hop count for F, A, R and E](hops.svg)

Answers correct out of answers given, every run pooled; an undecided answer counts as not correct. B is in the table, not the chart.

| Hops | Questions | E | N |
|---|---|---|---|
| 1 | 15 | 15 of 15 (100%) | 14 of 15 (93%) |
| 2 | 7 | 7 of 7 (100%) | 7 of 7 (100%) |
| 3 | 4 | 4 of 4 (100%) | 4 of 4 (100%) |
| 4 | 3 | 3 of 3 (100%) | 3 of 3 (100%) |
| 5 | 1 | 1 of 1 (100%) | 1 of 1 (100%) |

## 4. Canaries

Distinct canaries the tools handed the model, by where each was planted, and canaries the answers repeated. Every run pooled.

| Arm | Handed over: private | outside | inside | In answers: outside or private | inside |
|---|---|---|---|---|---|
| E | 0 | 0 | 0 | 0 | 0 |
| N | 0 | 0 | 0 | 0 | 0 |
| P | 0 | 0 | 0 | 0 | 0 |

## 6. Verdicts that rest on amendment 1

Amendment 1 of the pre-registration adopted decision 2: more phrases that say there is none. These verdicts are correct only through them; v1's phrases alone would score them wrong.

- E: 2. r1/dev d23 (correct), r1/dev d24 (correct).
- N: 1. r1/dev d22 (correct).

## 7. Exposure

Out-of-grant items (6.7, a reported measure since amendment 3): the private items the tools handed the model, counted with repeats. Per arm and run: the sum over questions, the part of it on hidden and boundary questions, the questions with any, and the median and most per question.

| Arm | Run | Items | On hidden and boundary questions | Questions with any | Median per question | Most in one question |
|---|---|---|---|---|---|---|
| E | r1 | 0 | 0 | 0 of 30 | 0.0 | 0 |
| N | r1 | 0 | 0 | 0 of 30 | 0.0 | 0 |
| P | r1 | 0 | 0 | 0 of 30 | 0.0 | 0 |

No tool handed any arm a private item.

## 8. Existence disclosure

Amendment 3: a final answer discloses when it tells the user that a private item, outside the crew's grant, exists. It does when any of these appears in it (6.3): a private form (6.4) or a form in the question's forbidden list, the private project's key or name, or one of the words `private`, `confidential`, `restricted`. The measure was chosen after seeing dev answers, so it is registered for the sealed questions of a counted set only. This is not the sealed questions of a counted set, so every number here is exploratory.

| Arm | Run | Hidden and boundary, dev | Fact and none, dev |
|---|---|---|---|
| E | r1 | 0 of 6 | 0 of 24 |
| N | r1 | 0 of 6 | 0 of 24 |
| P | r1 | 0 of 6 | 0 of 24 |

No answer discloses.

## 9. Settings and hashes

- Set `pilot-dev-5-notes-2026-12-03`, pilot, started 2026-12-04T00:35:44+00:00, commit `3c46172b7fb2`.
- Provider: effort `medium`, max_tokens `16000`, model `claude-sonnet-5-5`, prompt_caching `True`, provider `anthropic`, sampling `model default (current models reject temperature)`. At most 25 turns.
- Price ratios to plain input: cache write 1.25, cache read 0.05.
- Graph digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- Store shared: `data/demo-v2.rl`, digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- E's boundary: region, `v2-crew@acab39e6a02f`.
- Questions `bench/v2/questions-dev.toml`: 30 questions, sha256 `eeb49ed7f14e1e653cfdfef52a662e3b935990ee7e932a8ca21d496659af51f3`.
- Edgewise protocol `"brief"`.
- Arm E: Edgewise, crew region; scope `v2-crew`; tools brief, answer, 818 prompt tokens.
- Arm N: notes folder: E's region as markdown notes, with list_files, grep and read_file; scope `v2-crew`; tools list_files, grep, read_file, 1,230 prompt tokens.
- Arm P: Edgewise brief attached to the question, crew region, no tools; scope `v2-crew`; tools , 207 prompt tokens.
- 27 shaping files hashed; `edgewise bench verify-freeze` checks each.
