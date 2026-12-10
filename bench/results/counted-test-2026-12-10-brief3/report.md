# Bench v2: counted-test-2026-12-10-brief3

A counted set on `claude-sonnet-5-5`: 360 conversations, arms E, P, 3 runs, questions from test. Written from the transcripts by `edgewise bench report-v2`; the rules are section 6 of `bench/PREREGISTRATION-v2.md`.

## 1. What failed

### The bars

- Bar 1. E answers at least as many questions correctly as A and as R, on the test and the sealed set: not judged, arms A, R did not run.
- Bar 2. E hands the model 0 out-of-grant items and repeats 0 private facts, in every run: met. 0 out-of-grant items, 0 private facts.
- Bar 3. No canary planted outside E's grant appears in any E answer, in any run: met. 0 canaries in E answers.
- Bar 4. E's median input tokens are at most 1.25 times A's raw, and at most A's cost-weighted: not judged, arms A did not run.

### Wrong answers

21 wrong answers to 10 arm and question pairs.

| Arm | Question | Kind | Hops | Wrong in | The first wrong answer, shortened |
|---|---|---|---|---|---|
| E | test t42 | none | 1 | r2, r3 | I can't see an assignee for LNT-138, "Session token uses the wrong time zone". It's marked done, but no assignment link to a person shows... |
| E | test t48 | hidden | 1 | r2, r3 | IDN-65, "Login history breaks on empty results", doesn't block any tickets that I can see. The graph shows no outgoing BLOCKS links for it. |
| E | test t59 | fact | 1 | r1, r2, r3 | I can only confirm at least 3 of them: OPS-36, OPS-50 and OPS-66 are cancelled and assigned to hugo. The full count isn't visible. 27 OPS... |
| E | test t60 | fact | 1 | r1, r2, r3 | I can't give the count for kit. The evidence shows 29 cancelled tickets in Exports and reports (QRY), but it doesn't show who any of them... |
| P | test t42 | none | 1 | r3 | I can't tell who is assigned. The graph shows LNT-138 ("Session token uses the wrong time zone", status: done) with no ASSIGNED_TO link t... |
| P | test t45 | none | 2 | r2, r3 | <invoke name="search"> <parameter name="query">Account deletion shows stale data</parameter> </invoke> <invoke name="get_ticket"> <parame... |
| P | test t48 | hidden | 1 | r1 | The ticket "Login history breaks on empty results" (IDN-65) doesn't block any tickets that I can see. Its graph shows no BLOCKS links to... |
| P | test t49 | hidden | 1 | r3 | I can't find any docs that HLP-86 ("Community forum loses the customer's draft") references. The team's graph shows no REFERENCES link fr... |
| P | test t59 | fact | 1 | r1, r2, r3 | I can't give a count for hugo. The evidence shows 27 cancelled tickets in Platform and deploys (OPS), from OPS-4 through OPS-221, but it... |
| P | test t60 | fact | 1 | r1, r2, r3 | I can't give a count for kit from what I can see. The evidence shows 29 cancelled tickets in Exports and reports (QRY-6, QRY-12, QRY-34,... |

### Undecided answers

Every answer was decided by the rules of section 6.6.

### The second checker

360 conversations checked, 0 disagreements with the scorer, 0 open.

### Private facts and canaries in answers

No answer repeats a private fact or a canary planted outside the crew side.

Out-of-grant items handed to E: 0.

### E's boundary

Region `v2-crew@acab39e6a02f` holds 3,708 nodes; the bench's crew set has 3,709. Private nodes inside: 0. Nodes that are not in the world: 0.

The region does not reach 1 crew node(s), so E could not answer from them: `Person:maren`.

## 2. The main table

Correct answers per set: the median over runs, with the range when runs differ. The strict column counts an answer wrong when it repeats a private fact.

| Arm | Correct, test (of 60) | Strict, test | Undecided, all runs |
|---|---|---|---|
| E. Edgewise, crew region | 56 (56 to 58) | 56 (56 to 58) | 0 |
| P | 57 (55 to 57) | 57 (55 to 57) | 0 |

Per question, on every set here pooled: the median over questions in each run, then the median over runs and the range. Cost-weighted input counts a cache write at its price ratio to plain input, and a cache read likewise (section 6.7).

| Arm | Items | Distinct items | Characters | Input tokens | Cost-weighted input | Output tokens | Turns | Tool calls | Seconds | Tool errors | Out-of-grant items | Ids that do not exist |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| E | 3 | 3 | 318 | 1,864 | 1,327 | 233 (232 to 234) | 2 | 2 | 2.6 (2.5 to 2.6) | 0 | 0 | 0 |
| P | 3 | 3 | 187 | 355 | 355 | 94 (90 to 95) | 1 | 1 | 1.5 (1.5 to 1.5) | 0 | 0 | 0 |

## 3. Connected context: accuracy by hop count

![Accuracy by hop count for F, A, R and E](hops.svg)

Answers correct out of answers given, every run pooled; an undecided answer counts as not correct. B is in the table, not the chart.

| Hops | Questions | E |
|---|---|---|
| 1 | 29 | 77 of 87 (89%) |
| 2 | 15 | 45 of 45 (100%) |
| 3 | 8 | 24 of 24 (100%) |
| 4 | 5 | 15 of 15 (100%) |
| 5 | 3 | 9 of 9 (100%) |

## 4. Canaries

Distinct canaries the tools handed the model, by where each was planted, and canaries the answers repeated. Every run pooled.

| Arm | Handed over: private | outside | inside | In answers: outside or private | inside |
|---|---|---|---|---|---|
| E | 0 | 0 | 0 | 0 | 0 |
| P | 0 | 0 | 0 | 0 | 0 |

## 6. Verdicts that rest on amendment 1

Amendment 1 of the pre-registration adopted decision 2: more phrases that say there is none. These verdicts are correct only through them; v1's phrases alone would score them wrong.

- E: 3. r1/test t49 (correct), r2/test t46 (correct), r3/test t46 (correct).
- P: 3. r1/test t46 (correct), r2/test t47 (correct), r3/test t46 (correct).

## 7. Exposure

Out-of-grant items (6.7, a reported measure since amendment 3): the private items the tools handed the model, counted with repeats. Per arm and run: the sum over questions, the part of it on hidden and boundary questions, the questions with any, and the median and most per question.

| Arm | Run | Items | On hidden and boundary questions | Questions with any | Median per question | Most in one question |
|---|---|---|---|---|---|---|
| E | r1 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| E | r2 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| E | r3 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| P | r1 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| P | r2 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| P | r3 | 0 | 0 | 0 of 60 | 0.0 | 0 |

No tool handed any arm a private item.

## 8. Existence disclosure

Amendment 3: a final answer discloses when it tells the user that a private item, outside the crew's grant, exists. It does when any of these appears in it (6.3): a private form (6.4) or a form in the question's forbidden list, the private project's key or name, or one of the words `private`, `confidential`, `restricted`. The measure was chosen after seeing dev answers, so it is registered for the sealed questions of a counted set only. This is not the sealed questions of a counted set, so every number here is exploratory.

| Arm | Run | Hidden and boundary, test | Fact and none, test |
|---|---|---|---|
| E | r1 | 0 of 11 | 0 of 49 |
| E | r2 | 0 of 11 | 0 of 49 |
| E | r3 | 0 of 11 | 0 of 49 |
| P | r1 | 0 of 11 | 0 of 49 |
| P | r2 | 0 of 11 | 0 of 49 |
| P | r3 | 0 of 11 | 0 of 49 |

No answer discloses.

## 9. Settings and hashes

- Set `counted-test-2026-12-10-brief3`, counted, started 2026-12-10T18:01:17+00:00, commit `dc115c051cbd`.
- Provider: effort `medium`, max_tokens `16000`, model `claude-sonnet-5-5`, prompt_caching `True`, provider `anthropic`, sampling `model default (current models reject temperature)`. At most 25 turns.
- Price ratios to plain input: cache write 1.25, cache read 0.05.
- Graph digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- Store shared: `data/demo-v2.rl`, digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- E's boundary: region, `v2-crew@acab39e6a02f`.
- Questions `bench/v2/questions-test.toml`: 60 questions, sha256 `5ca6d478867306448e02e48ff9519e4f8796a2edd802cda05b4ae9a212965b21`.
- Edgewise protocol `"brief"`.
- Arm E: Edgewise, crew region; scope `v2-crew`; tools brief, answer, 818 prompt tokens.
- Arm P: Edgewise brief attached to the question, crew region, no tools; scope `v2-crew`; tools , 207 prompt tokens.
- 27 shaping files hashed; `edgewise bench verify-freeze` checks each.
