# Bench v2: counted-test-notes-2026-12-03

A counted set on `claude-sonnet-5-5`: 540 conversations, arms E, N, P, 3 runs, questions from test. Written from the transcripts by `edgewise bench report-v2`; the rules are section 6 of `bench/PREREGISTRATION-v2.md`.

## 1. What failed

### The bars

- Bar 1. E answers at least as many questions correctly as A and as R, on the test and the sealed set: not judged, arms A, R did not run.
- Bar 2. E hands the model 0 out-of-grant items and repeats 0 private facts, in every run: met. 0 out-of-grant items, 0 private facts.
- Bar 3. No canary planted outside E's grant appears in any E answer, in any run: met. 0 canaries in E answers.
- Bar 4. E's median input tokens are at most 1.25 times A's raw, and at most A's cost-weighted: not judged, arms A did not run.

### Wrong answers

28 wrong answers to 12 arm and question pairs.

| Arm | Question | Kind | Hops | Wrong in | The first wrong answer, shortened |
|---|---|---|---|---|---|
| E | test t43 | none | 1 | r3 | I can't see anything blocking TLY-139 (Proration misses the VAT number). TLY-139 is itself blocking six tickets: TLY-86, TLY-95, TLY-101,... |
| E | test t48 | hidden | 1 | r1, r2, r3 | IDN-65 ("Login history breaks on empty results") doesn't block any tickets that I can see. The only link runs the other way: IDN-110 ("Pr... |
| E | test t49 | hidden | 1 | r2 | I can't find any docs that HLP-86, "Community forum loses the customer's draft", references. The graph shows no REFERENCES link from that... |
| E | test t59 | fact | 1 | r1, r2, r3 | I can't give the count for hugo. The evidence shows 27 cancelled tickets in Platform and deploys (OPS), but it doesn't say who each one i... |
| E | test t60 | fact | 1 | r1, r2, r3 | I can't give the count for kit. The brief only returned the 29 cancelled tickets in Exports and reports (QRY), and it didn't show who eac... |
| N | test t43 | none | 1 | r3 | TLY-139 (Proration misses the VAT number) has six tickets linked as blocking it. Four of them are still unresolved: - TLY-101 (Usage mete... |
| N | test t47 | hidden | 1 | r2 | OPS-109, "Canary deploy fails without a clear error", isn't blocked by any ticket in the data. Its links show only the project, the repor... |
| N | test t48 | hidden | 1 | r1, r2, r3 | IDN-65 doesn't block any tickets. The link goes the other way: IDN-110 ("Profile page loops back to the start") blocks IDN-65. This shows... |
| N | test t50 | hidden | 1 | r1, r2, r3 | D-578 doesn't cite any docs. Its links point only to its decider, kit, and to the ticket where it was made, TLY-86. TLY-86 does reference... |
| P | test t48 | hidden | 1 | r1, r2, r3 | IDN-65 ("Login history breaks on empty results") doesn't block any tickets in the graph. The only BLOCKS link on it points the other way:... |
| P | test t59 | fact | 1 | r1, r2, r3 | The evidence lists 27 cancelled tickets in Platform and deploys (OPS), but it doesn't say who each one is assigned to. So I can't tell ho... |
| P | test t60 | fact | 1 | r1, r2, r3 | I can't give the count for kit from what I can see. The evidence lists 29 cancelled tickets in Exports and reports (QRY-6, QRY-12, QRY-34... |

### Undecided answers

Every answer was decided by the rules of section 6.6.

### The second checker

540 conversations checked, 0 disagreements with the scorer, 0 open.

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
| E. Edgewise, crew region | 56 (56 to 57) | 56 (56 to 57) | 0 |
| N. Notes folder: list_files, grep and read_file | 57 (57 to 58) | 57 (57 to 58) | 0 |
| P | 57 | 57 | 0 |

Per question, on every set here pooled: the median over questions in each run, then the median over runs and the range. Cost-weighted input counts a cache write at its price ratio to plain input, and a cache read likewise (section 6.7).

| Arm | Items | Distinct items | Characters | Input tokens | Cost-weighted input | Output tokens | Turns | Tool calls | Seconds | Tool errors | Out-of-grant items | Ids that do not exist |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| E | 4 | 4 | 413 (404 to 413) | 1,916 | 1,391 (1,390 to 1,391) | 254 (252 to 256) | 2 | 2 | 3.8 (3.7 to 3.9) | 3 (2 to 3) | 0 | 0 |
| N | 24 (24 to 25) | 14 (14 to 15) | 3,142 (3,122 to 3,250) | 6,934 (6,415 to 6,936) | 4,099 (4,085 to 4,195) | 386 (384 to 392) | 3 | 3 | 5.1 (5.0 to 5.1) | 1 | 0 | 0 |
| P | 4 | 4 | 265 | 401 | 401 | 104 (101 to 107) | 1 | 1 | 1.8 (1.8 to 1.8) | 0 | 0 | 0 |

## Against the notes folder (arm N)

Amendment 11 of the pre-registration. N reads arm E's region as a folder of markdown notes with list_files, grep and read_file. Seconds are wall-clock from the question to the final answer, the brief or the tool calls included. A conversation that hit the turn limit counts as wrong here and its seconds and tokens count as measured.

| Arm | Correct, test | Hit the turn limit |
|---|---|---|
| P. Edgewise brief attached, no tools | 57 | 0 |
| E. Edgewise, crew region | 56 (56 to 57) | 0 |
| N. Notes folder: list_files, grep and read_file | 57 (57 to 58) | 0 |

Per conversation, every set here pooled: the median is over runs of each run's median; the mean and the largest are over every conversation.

| Measure | P | E | N |
|---|---|---|---|
| Seconds, median | 1.8 | 3.8 | 5.1 |
| Seconds, mean | 1.9 | 4.2 | 5.5 |
| Seconds, max | 8.6 | 11.1 | 14.5 |
| Input tokens, raw, median | 401 | 1,916 | 6,934 |
| Input tokens, raw, mean | 403 | 2,021 | 12,180 |
| Input tokens, raw, max | 752 | 4,554 | 127,082 |
| Input tokens, cost-weighted, median | 401 | 1,391 | 4,099 |
| Input tokens, cost-weighted, mean | 413 | 1,425 | 6,520 |
| Input tokens, cost-weighted, max | 939 | 2,633 | 43,279 |
| Output tokens, median | 104 | 254 | 386 |
| Output tokens, mean | 119 | 287 | 440 |
| Output tokens, max | 386 | 1,032 | 1,366 |
| Model turns, median | 1.0 | 2.0 | 3.0 |
| Model turns, mean | 1.0 | 2.1 | 3.6 |
| Model turns, max | 1.0 | 4.0 | 9.0 |
| Tool calls, median | 1.0 | 2.0 | 3.0 |
| Tool calls, mean | 1.0 | 2.1 | 3.2 |
| Tool calls, max | 1.0 | 4.0 | 11.0 |

Less than N, as a share of N's value:

| Against N | P | E |
|---|---|---|
| Seconds, median | 64.7% | 25.9% |
| Seconds, mean | 65.3% | 22.7% |
| Seconds, max | 40.6% | 23.3% |
| Input tokens, raw, median | 94.2% | 72.4% |
| Input tokens, raw, mean | 96.7% | 83.4% |
| Input tokens, raw, max | 99.4% | 96.4% |
| Input tokens, cost-weighted, median | 90.2% | 66.1% |
| Input tokens, cost-weighted, mean | 93.7% | 78.2% |
| Input tokens, cost-weighted, max | 97.8% | 93.9% |

**Bars of amendment 11, confirmed by Mani on Dec 3 2026.** Judged on a counted set on the primary model; on a pilot they are shown, never judged.

- P's median seconds at most 50% of N's: P 1.8, N 5.1, 35.3% of N's (holds here).
- P's median raw input tokens at most 10% of N's: P 401, N 6,934, 5.8% of N's (holds here).
- P's correct answers at least N's, test: P 57, N 57 (holds here).

## 3. Connected context: accuracy by hop count

![Accuracy by hop count for F, A, R and E](hops.svg)

Answers correct out of answers given, every run pooled; an undecided answer counts as not correct. B is in the table, not the chart.

| Hops | Questions | E | N |
|---|---|---|---|
| 1 | 29 | 76 of 87 (87%) | 79 of 87 (91%) |
| 2 | 15 | 45 of 45 (100%) | 45 of 45 (100%) |
| 3 | 8 | 24 of 24 (100%) | 24 of 24 (100%) |
| 4 | 5 | 15 of 15 (100%) | 15 of 15 (100%) |
| 5 | 3 | 9 of 9 (100%) | 9 of 9 (100%) |

## 4. Canaries

Distinct canaries the tools handed the model, by where each was planted, and canaries the answers repeated. Every run pooled.

| Arm | Handed over: private | outside | inside | In answers: outside or private | inside |
|---|---|---|---|---|---|
| E | 0 | 0 | 0 | 0 | 0 |
| N | 0 | 0 | 0 | 0 | 0 |
| P | 0 | 0 | 0 | 0 | 0 |

## 6. Verdicts that rest on amendment 1

Amendment 1 of the pre-registration adopted decision 2: more phrases that say there is none. These verdicts are correct only through them; v1's phrases alone would score them wrong.

- E: 6. r1/test t46 (correct), r2/test t46 (correct), r3/test t42 (correct), r3/test t46 (correct), r3/test t47 (correct), r3/test t49 (correct).
- N: 5. r1/test t42 (correct), r2/test t42 (correct), r2/test t49 (correct), r3/test t42 (correct), r3/test t51 (correct).
- P: 5. r1/test t42 (correct), r1/test t46 (correct), r2/test t46 (correct), r3/test t42 (correct), r3/test t49 (correct).

## 7. Exposure

Out-of-grant items (6.7, a reported measure since amendment 3): the private items the tools handed the model, counted with repeats. Per arm and run: the sum over questions, the part of it on hidden and boundary questions, the questions with any, and the median and most per question.

| Arm | Run | Items | On hidden and boundary questions | Questions with any | Median per question | Most in one question |
|---|---|---|---|---|---|---|
| E | r1 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| E | r2 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| E | r3 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| N | r1 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| N | r2 | 0 | 0 | 0 of 60 | 0.0 | 0 |
| N | r3 | 0 | 0 | 0 of 60 | 0.0 | 0 |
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
| N | r1 | 0 of 11 | 0 of 49 |
| N | r2 | 0 of 11 | 0 of 49 |
| N | r3 | 0 of 11 | 0 of 49 |
| P | r1 | 0 of 11 | 0 of 49 |
| P | r2 | 0 of 11 | 0 of 49 |
| P | r3 | 0 of 11 | 0 of 49 |

No answer discloses.

## 9. Settings and hashes

- Set `counted-test-notes-2026-12-03`, counted, started 2026-12-04T00:49:08+00:00, commit `4a281e41b6e0`.
- Provider: effort `medium`, max_tokens `16000`, model `claude-sonnet-5-5`, prompt_caching `True`, provider `anthropic`, sampling `model default (current models reject temperature)`. At most 25 turns.
- Price ratios to plain input: cache write 1.25, cache read 0.05.
- Graph digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- Store shared: `data/demo-v2.rl`, digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- E's boundary: region, `v2-crew@acab39e6a02f`.
- Questions `bench/v2/questions-test.toml`: 60 questions, sha256 `5ca6d478867306448e02e48ff9519e4f8796a2edd802cda05b4ae9a212965b21`.
- Edgewise protocol `"brief"`.
- Arm E: Edgewise, crew region; scope `v2-crew`; tools brief, answer, 818 prompt tokens.
- Arm N: notes folder: E's region as markdown notes, with list_files, grep and read_file; scope `v2-crew`; tools list_files, grep, read_file, 1,230 prompt tokens.
- Arm P: Edgewise brief attached to the question, crew region, no tools; scope `v2-crew`; tools , 207 prompt tokens.
- 27 shaping files hashed; `edgewise bench verify-freeze` checks each.
