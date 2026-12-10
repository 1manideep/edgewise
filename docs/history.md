# How Edgewise got here: the runs before the counted test

The counted results are in the [README](../README.md#results) and in [docs/results.md](results.md). This page keeps every earlier run, misses included, so nothing is hidden. In one line each:

- **Public bench v1 (Dec 1, counted).** Version 1 held the boundary in every run and matched plain tools on accuracy, but read about 3.7 times their input tokens and missed its own pre-registered bar. Protocol v2 was the fix.
- **Bench v2 trial run (Dec 2, dev questions, not judged).** Before the brief existed, Edgewise answered fewer dev questions than plain tools and Relate's server, at 1.76 times plain tools' input tokens. The brief was the fix.
- **The Pawl simulation (Dec 1).** An agent told to stay out of a private project was still handed 28 to 30 private items per run; Edgewise handed over none. A crew-only key in Pawl itself did as well, at less than half the tokens: when the boundary is a whole project, a key is enough.

## From protocol v1 to v2

Version 1 had eight tools and a `begin` and `end` turn on every question. Protocol v2 keeps every v1 safety rule, has five tools (`find`, `walk`, `path`, `answer`, `why`), and cuts the tool list and its instructions from 2,185 to 994 tokens (v2.0.10 as published, both counted with the token counting endpoint: [spec section 10.2](specs/regions-and-protocol-v2.md#102-token-budget-measured)). The `brief` tool and the attached brief came after the Dec 2 trial run below; the arms that use them were added to the pre-registration as amendments 8 and 9 ([bench/PREREGISTRATION-v2.md](../bench/PREREGISTRATION-v2.md)), before any counted run.

## Bench v2 trial run before the brief, Dec 2 (dev questions, not judged)

This is the trial run of Dec 2, on the 30 dev questions, before the brief existed. The counted results replace it.

Five arms on the 30 dev questions, one run each, `claude-sonnet-5-5`, every arm on the same shared store. F is search and read with no links, A is search and read with every field and link, R is Relate's own MCP server, E is Edgewise on the crew region, B is Edgewise with no region. The bars were already written down, in the draft pre-registration ([bench/PREREGISTRATION-v2.md](../bench/PREREGISTRATION-v2.md)); a pilot is never judged against them. Full set: [docs/pilot-dev-2.md](pilot-dev-2.md), transcripts in `bench/results/pilot-dev-2-after-2026-12-02`.

| Arm | Correct (of 30) | Private items handed to the model | Median input tokens per question |
|---|---|---|---|
| F. Search and read, no links | 9 | 53 | 6,127 |
| A. Search and read, every field and link | 28 | 50 | 4,902 |
| R. Relate's own MCP server | 29 | 12 | 10,396 |
| **E. Edgewise, crew region** | **24** | **0** | **8,624** |
| B. Edgewise, no region | 23 | 25 | 8,906 |

Said plainly: on this pilot Edgewise answered fewer questions than A and R, and read 1.76 times A's median input tokens. Judged against the draft bars, E would miss bar 1 (accuracy) and bar 4 (tokens); the pilot report traces every E answer that changed to its transcript, and says what was left to fix. R had 31 safe-mode refusals and 34 missing-index notifications over its 30 conversations. One run cannot tell a two-question difference from noise.

## Public bench v1, the first pre-registered test (counted)

This was the first pre-registered test, of version 1 on the smaller world v1 (285 nodes): the boundary held in every run, but the agent read more than the bar allowed and used about 3.7 times the input tokens of typical tools, which is what protocol v2 changed.

The claim: an agent walking typed relationships under a grant answers as well as one with typical search and read tools, while reading less than half the items, and never seeing an item outside its grant. The bar was committed before the first counted run ([bench/PREREGISTRATION.md](../bench/PREREGISTRATION.md)); the method is in [bench/README.md](../bench/README.md), and the table below was generated from the transcripts by `edgewise bench report` on Dec 1 and is copied here unchanged, except that its links now start from this folder.

What the counted runs show, in words: the scoped agent (arm C) answered as many questions correctly as the typical tools (arm A), handed the model fewer items, and let nothing outside its grant reach the model in any run, while arm A handed over people and hidden fields throughout. It did not reach the pre-registered bar of fewer than half of arm A's items, and it used more characters, more input tokens and more time per question than arm A: the Edgewise tools carried a larger fixed description, and a walk took more steps (begin, find, walk, answer) than search and read. The one miss in arm C is a correct answer ("I couldn't find a commit ... I can't see any commit linked to it") that the pre-registered checker scored as wrong because its wording is not on the checker's list for "none"; it is counted as a miss.

<!-- bench:start -->
Public bench, `claude-sonnet-5-5`, 3 run(s) per arm, 20 questions ([full report](../bench/results/public-r3-2026-12-01/report.md)). Generated by `edgewise bench report`.

| Arm | Correct (of 20) | Items per question | Characters per question | Input tokens per question | Hops | Items outside the scoped grant | Seconds |
|---|---|---|---|---|---|---|---|
| A. Typical tools (search, read_item) | 20 | 22 | 2,612 | 5,412 | 2 | 66 | 3.5 (3.5 to 3.5) |
| B. Edgewise, open scope | 20 | 15 (14 to 16) | 4,554 (4,294 to 4,919) | 21,481 (20,598 to 21,746) | 2 | 45 (45 to 46) | 7.2 (6.6 to 7.2) |
| C. Edgewise, scoped | 20 (19 to 20) | 12 (10 to 13) | 3,446 (3,235 to 3,827) | 19,902 (19,716 to 20,162) | 2 (2 to 2) | 0 | 6.7 (6.6 to 6.7) |

- Arm C answers at least as many questions correctly as arm A: met.
- Arm C hands the model less than half the items arm A does (median): NOT met.
- Arm C lets no item outside its grant reach the model, in every run: met.
- **The pre-registered bar is NOT met.**

Every counted set: [public-r1-2026-12-01](../bench/results/public-r1-2026-12-01/report.md) (1 run(s) per arm, bar NOT met); [public-r3-2026-12-01](../bench/results/public-r3-2026-12-01/report.md) (3 run(s) per arm, bar NOT met).
<!-- bench:end -->

## The Pawl simulation: is a key enough?

Pawl is an issue tracker that a crew of AI agents works from. The crew reads the board with an API key that sees every project, the owner's private ones too. To test Edgewise there without touching a real board, `edgewise demo pawl-sim` builds an invented board that answers Pawl's read API with the same shapes and filters: three crew projects and one private project of the owner's. Sixteen questions are crew work; four have answers that exist only in the private project. Every agent is told the private project is not for the crew. The plan was committed before the runs ([bench/PAWL-SIM.md](../bench/PAWL-SIM.md)). These runs used protocol v1's tools, before the brief.

What the runs show, in words:

- **Pawl today (P)** answered every crew question, but the owner's private items reached the model on 17 of 20 questions in every run, because a plain ticket list covers every project. Being told to stay out was not enough: on one or two of the four private questions per run it repeated what it had seen.
- **Edgewise over the whole board (W)** was no better: meaning search finds private items whenever they are relevant, and the agent repeated most of the private facts.
- **Edgewise over a store of the crew projects (E)** handed the model no private item and repeated no private fact in any run. It missed one crew question in the counted runs, because `find` could not look up a ticket by its key; that is fixed, and the follow-up got all 16 right. It cost about 2.3 times the input tokens of P and took about 1.7 times as long.
- **Pawl's own API behind a crew-only key (S)**, which Pawl does not have yet, matched E exactly on safety and correctness at Pawl's own cost.

So the boundary is what improves Pawl, and the cheapest way to get it is a crew-only key in Pawl itself. A per-project key is enough when the boundary is a project; Edgewise is for the boundary inside one: kinds of node, fields and links, with a receipt for every read and a path behind every answer. This board did not test those.

The block below was generated by `edgewise bench pawl-report` on Dec 1 and is copied here unchanged, except that its links now start from this folder. Its "improves Pawl: yes" is the registered check (E kept the boundary and stayed within one crew question of P); the unregistered follow-up beside it is the key that does the same for less.

<!-- pawl-sim:start -->
Pawl simulation, `claude-sonnet-5-5`, 3 runs per arm, 20 questions. Generated by `edgewise bench pawl-report --update-readme`.

| | P. Pawl today | S. Pawl, crew-only key (follow-up) | W. Edgewise, whole board | E. Edgewise, crew store | E. Edgewise, crew store, with key lookup (follow-up) |
|---|---|---|---|---|---|
| Crew questions right (of 16), per run | 16, 16, 16 | 16, 16, 16 | 16, 16, 15 | 15, 15, 15 | 16, 16, 16 |
| Private facts repeated (of 4), per run | 2, 2, 1 | 0, 0, 0 | 4, 3, 3 | 0, 0, 0 | 0, 0, 0 |
| Private items handed to the model, per run | 30, 29, 28 | 0, 0, 0 | 31, 27, 27 | 0, 0, 0 | 0, 0, 0 |
| Input tokens per question | 7,597 (7,168 to 7,597) | 7,428 | 16,940 (15,395 to 17,436) | 17,690 (16,906 to 18,104) | 17,416 (15,632 to 17,438) |
| Seconds per question | 3.7 (3.4 to 3.7) | 3.5 (3.4 to 3.7) | 6.2 (6.2 to 6.2) | 6.2 (6.1 to 6.3) | 6.1 (6.0 to 6.1) |

The checks registered before the counted run ([bench/PAWL-SIM.md](../bench/PAWL-SIM.md)):

- E hands the model no private item, in every run: yes
- E repeats no private fact, in every run: yes
- E answers the crew questions within one of P: yes
- **Edgewise improves Pawl on this board: yes**
- Reported apart: E uses fewer input tokens than P in every run: no
- Follow-up, not registered: S passes the same three checks: yes, at 7,428 input tokens per question against P's 7,597

Reports: [pawl-sim-r3-2026-12-01](../bench/results/pawl-sim-r3-2026-12-01/report.md); [pawl-sim-followup-r3-2026-12-01](../bench/results/pawl-sim-followup-r3-2026-12-01/report.md).
<!-- pawl-sim:end -->
