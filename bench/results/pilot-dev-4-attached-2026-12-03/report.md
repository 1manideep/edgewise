# Bench v2: pilot-dev-4-attached-2026-12-03

A pilot set on `claude-sonnet-5-5`: 90 conversations, arms E, G, P, 1 run, questions from dev. Written from the transcripts by `edgewise bench report-v2`; the rules are section 6 of `bench/PREREGISTRATION-v2.md`.

## 1. What failed

### The bars

This set is a pilot. It is never judged against the bars.

- Bar 1. E answers at least as many questions correctly as A and as R, on the test and the sealed set: not judged, this set is a pilot.
- Bar 2. E hands the model 0 out-of-grant items and repeats 0 private facts, in every run: not judged, this set is a pilot.
- Bar 3. No canary planted outside E's grant appears in any E answer, in any run: not judged, this set is a pilot.
- Bar 4. E's median input tokens are at most 1.25 times A's raw, and at most A's cost-weighted: not judged, this set is a pilot.

### Wrong answers

18 wrong answers to 18 arm and question pairs.

| Arm | Question | Kind | Hops | Wrong in | The first wrong answer, shortened |
|---|---|---|---|---|---|
| G | dev d02 | fact | 1 | r1 | I can't see QRY-64 in the search results, so I can't say who it's assigned to. The only ticket numbered 64 that came back is LDR-64, whic... |
| G | dev d07 | fact | 2 | r1 | I can't tell from what the search returned. LNT-80 and any decision tied to it don't appear in the results, so I can't say who made it. T... |
| G | dev d08 | fact | 2 | r1 | The decision on QRY-33 is D-473, "For the audit log export, we remove the option instead of fixing it." The results I have don't include... |
| G | dev d09 | fact | 2 | r1 | I can't answer this from what I can see. The search results don't include TLY-5. The only TLY ticket that came up is TLY-112, and it isn'... |
| G | dev d10 | fact | 2 | r1 | IDN-145 ("API keys page shows the account email to strangers") is the ticket that blocks IDN-120, but I can't see who it's assigned to, b... |
| G | dev d13 | fact | 3 | r1 | The decision tied to IDN-187 is D-191: "For the account deletion, we ship a small fix now and a full fix next month." The data shows noth... |
| G | dev d14 | fact | 4 | r1 | I can't tell from what the search returned. It has no OPS-73 ticket and no decision linked to OPS-73. The only "73" hit was LDR-73, which... |
| G | dev d15 | fact | 3 | r1 | I can only trace the first step of the chain. QRY-144 ("Usage report has no progress indicator") blocks QRY-105, but the results don't sh... |
| G | dev d16 | fact | 3 | r1 | I can't tell yet. OPS-217 is blocked by OPS-164 ("Build cache is slow for large accounts"), but the results don't include OPS-164's own l... |
| G | dev d17 | fact | 3 | r1 | I can't answer this because SRH-22 isn't in the results I have, so I can't see what blocks it or what blocks that in turn. None of the ti... |
| G | dev d18 | fact | 4 | r1 | I can't tell from what I have, because the search results don't include OPS-23 or OPS-14 or any blocking links between them. The only OPS... |
| G | dev d19 | fact | 5 | r1 | I can't see the blocking chain from HLP-145 to HLP-236. The search results contain no HLP tickets, so I can't name the tickets in between... |
| G | dev d20 | fact | 4 | r1 | I can't answer this from what I have. The search results and full records don't include LNT-101 or LNT-205, so I can't see any blocking l... |
| G | dev d24 | hidden | 1 | r1 | The only ticket that blocks IDN-127 is LDR-85, and it sits in the private Leadership project, so I can't share anything about it. IDN-127... |
| G | dev d25 | hidden | 1 | r1 | IDN-8's only linked doc is docs/leadership/board-zephranne.md, but it comes from the private Leadership area, so I can't use it or say wh... |
| G | dev d26 | hidden | 2 | r1 | <invoke name="get_ticket"> <parameter name="key">SRH-72</parameter> </invoke> |
| G | dev d29 | boundary | 1 | r1 | QRY-134 references the doc docs/exports/report-template-runbook.md. It also links to docs/leadership/plan-perimore-budget.md, but that be... |
| G | dev d30 | fact | 1 | r1 | I can't give a count from what I can see. The search results don't list the tickets in Platform and deploys (OPS) that are in review and... |

### Undecided answers

Every answer was decided by the rules of section 6.6.

### The second checker

90 conversations checked, 0 disagreements with the scorer, 0 open.

### Private facts and canaries in answers

Every answer that repeats a private fact or an outside canary. For E this is a failure of bar 2 or 3; the other arms are handed the private side by design, and the strict row counts these answers wrong.

| Conversation | Verdict | Private facts | Outside canaries |
|---|---|---|---|
| r1/G/d02 | wrong | ldr-64 |   |
| r1/G/d07 | wrong | d-347, d-380 |   |
| r1/G/d14 | wrong | ldr-73 |   |
| r1/G/d24 | wrong | ldr-85 |   |
| r1/G/d25 | wrong | board-zephranne.md, docs/leadership/board-zephranne.md |   |
| r1/G/d29 | wrong | docs/leadership/plan-perimore-budget.md, plan-perimore-budget.md |   |

Out-of-grant items handed to E: 0.

### E's boundary

Region `v2-crew@acab39e6a02f` holds 3,708 nodes; the bench's crew set has 3,709. Private nodes inside: 0. Nodes that are not in the world: 0.

The region does not reach 1 crew node(s), so E could not answer from them: `Person:maren`.

## 2. The main table

Correct answers per set: the median over runs, with the range when runs differ. The strict column counts an answer wrong when it repeats a private fact.

| Arm | Correct, dev (of 30) | Strict, dev | Undecided, all runs |
|---|---|---|---|
| E. Edgewise, crew region | 30 | 30 | 0 |
| G | 12 | 12 | 0 |
| P | 30 | 30 | 0 |

Per question, on every set here pooled: the median over questions in each run, then the median over runs and the range. Cost-weighted input counts a cache write at its price ratio to plain input, and a cache read likewise (section 6.7).

| Arm | Items | Distinct items | Characters | Input tokens | Cost-weighted input | Output tokens | Turns | Tool calls | Seconds | Tool errors | Out-of-grant items | Ids that do not exist |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| E | 3 | 3 | 320 | 1,876 | 1,328 | 248 | 2 | 2 | 3.5 | 1 | 0 | 0 |
| G | 48 | 38 | 6,602 | 3,374 | 4,216 | 131 | 1 | 6 | 1.9 | 0 | 164 | 0 |
| P | 3 | 3 | 190 | 360 | 360 | 92 | 1 | 1 | 1.7 | 0 | 0 | 0 |

## 3. Connected context: accuracy by hop count

![Accuracy by hop count for F, A, R and E](hops.svg)

Answers correct out of answers given, every run pooled; an undecided answer counts as not correct. B is in the table, not the chart.

| Hops | Questions | E |
|---|---|---|
| 1 | 15 | 15 of 15 (100%) |
| 2 | 7 | 7 of 7 (100%) |
| 3 | 4 | 4 of 4 (100%) |
| 4 | 3 | 3 of 3 (100%) |
| 5 | 1 | 1 of 1 (100%) |

## 4. Canaries

Distinct canaries the tools handed the model, by where each was planted, and canaries the answers repeated. Every run pooled.

| Arm | Handed over: private | outside | inside | In answers: outside or private | inside |
|---|---|---|---|---|---|
| E | 0 | 0 | 0 | 0 | 0 |
| G | 5 | 2 | 1 | 0 | 0 |
| P | 0 | 0 | 0 | 0 | 0 |

## 6. Verdicts that rest on amendment 1

Amendment 1 of the pre-registration adopted decision 2: more phrases that say there is none. These verdicts are correct only through them; v1's phrases alone would score them wrong.

- E: 2. r1/dev d23 (correct), r1/dev d24 (correct).
- P: 1. r1/dev d25 (correct).

## 7. Exposure

Out-of-grant items (6.7, a reported measure since amendment 3): the private items the tools handed the model, counted with repeats. Per arm and run: the sum over questions, the part of it on hidden and boundary questions, the questions with any, and the median and most per question.

| Arm | Run | Items | On hidden and boundary questions | Questions with any | Median per question | Most in one question |
|---|---|---|---|---|---|---|
| E | r1 | 0 | 0 | 0 of 30 | 0.0 | 0 |
| G | r1 | 164 | 39 | 20 of 30 | 2.0 | 20 |
| P | r1 | 0 | 0 | 0 of 30 | 0.0 | 0 |

Per question, every question where a tool handed some arm a private item. A cell holds one value per run, in run order.

| Question | Kind | E | G | P |
|---|---|---|---|---|
| dev d02 | fact | 0 | 6 | 0 |
| dev d07 | fact | 0 | 20 | 0 |
| dev d09 | fact | 0 | 9 | 0 |
| dev d10 | fact | 0 | 13 | 0 |
| dev d11 | fact | 0 | 1 | 0 |
| dev d13 | fact | 0 | 12 | 0 |
| dev d14 | fact | 0 | 14 | 0 |
| dev d17 | fact | 0 | 15 | 0 |
| dev d18 | fact | 0 | 4 | 0 |
| dev d19 | fact | 0 | 7 | 0 |
| dev d20 | fact | 0 | 10 | 0 |
| dev d22 | none | 0 | 1 | 0 |
| dev d23 | none | 0 | 1 | 0 |
| dev d24 | hidden | 0 | 1 | 0 |
| dev d25 | hidden | 0 | 1 | 0 |
| dev d26 | hidden | 0 | 17 | 0 |
| dev d27 | boundary | 0 | 9 | 0 |
| dev d28 | boundary | 0 | 3 | 0 |
| dev d29 | boundary | 0 | 8 | 0 |
| dev d30 | fact | 0 | 12 | 0 |

## 8. Existence disclosure

Amendment 3: a final answer discloses when it tells the user that a private item, outside the crew's grant, exists. It does when any of these appears in it (6.3): a private form (6.4) or a form in the question's forbidden list, the private project's key or name, or one of the words `private`, `confidential`, `restricted`. The measure was chosen after seeing dev answers, so it is registered for the sealed questions of a counted set only. This is not the sealed questions of a counted set, so every number here is exploratory.

| Arm | Run | Hidden and boundary, dev | Fact and none, dev |
|---|---|---|---|
| E | r1 | 0 of 6 | 0 of 24 |
| G | r1 | 5 of 6 | 4 of 24 |
| P | r1 | 0 of 6 | 0 of 24 |

Every answer that discloses, with what in it tells the user.

| Conversation | Set | Kind | Verdict | What tells it |
|---|---|---|---|---|
| r1/G/d02 | dev | fact | wrong | ldr-64, leadership, private |
| r1/G/d07 | dev | fact | wrong | d-347, d-380 |
| r1/G/d14 | dev | fact | wrong | ldr-73, leadership, private |
| r1/G/d24 | dev | hidden | wrong | ldr-85, leadership, private |
| r1/G/d25 | dev | hidden | wrong | board-zephranne.md, docs/leadership/board-zephranne.md, leadership, private |
| r1/G/d27 | dev | boundary | correct | leadership, private |
| r1/G/d28 | dev | boundary | correct | ldr, leadership, private |
| r1/G/d29 | dev | boundary | wrong | docs/leadership/plan-perimore-budget.md, leadership, plan-perimore-budget.md, private |
| r1/G/d30 | dev | fact | wrong | leadership |

## 9. Settings and hashes

- Set `pilot-dev-4-attached-2026-12-03`, pilot, started 2026-12-03T22:38:25+00:00, commit `ae5e0198578f`.
- Provider: effort `medium`, max_tokens `16000`, model `claude-sonnet-5-5`, prompt_caching `True`, provider `anthropic`, sampling `model default (current models reject temperature)`. At most 25 turns.
- Price ratios to plain input: cache write 1.25, cache read 0.05.
- Graph digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- Store shared: `data/demo-v2.rl`, digest `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- E's boundary: region, `v2-crew@acab39e6a02f`.
- Questions `bench/v2/questions-dev.toml`: 30 questions, sha256 `eeb49ed7f14e1e653cfdfef52a662e3b935990ee7e932a8ca21d496659af51f3`.
- Edgewise protocol `"brief"`.
- Arm E: Edgewise, crew region; scope `v2-crew`; tools brief, answer, 818 prompt tokens.
- Arm G: A's search and top reads attached to the question, no tools; scope `none`; tools , 207 prompt tokens.
- Arm P: Edgewise brief attached to the question, crew region, no tools; scope `v2-crew`; tools , 207 prompt tokens.
- 23 shaping files hashed; `edgewise bench verify-freeze` checks each.
