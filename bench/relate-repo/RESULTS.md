# The relate bench: a run Edgewise lost, and the fresh run

**Most correct answers.** First run, 60 questions: Relate's own MCP server, 48 of 60, against Edgewise's 27 and 28; Edgewise missed the accuracy bar and met the token and private-item bars. Fresh run, 39 new questions: Edgewise's brief tool, 37 of 39, against 35 for Edgewise's brief in the prompt and 35 for Relate's server; Edgewise met all three bars. One run each: a gap of two questions is within run-to-run noise. <!-- §8 of the first pre-registration: the first line names the winner. source: bench/results/relate-repo-2026-12-10/headline.md; bench/results/relate-repo-fresh-2026-12-10/headline.md -->

**The fence held in every run on this page.** Through Edgewise, the model was handed 0 private items. Relate's own MCP server on the whole store was handed 28 private items in the first run's counted set and 4 in the fresh run. Arm X, Relate's own server on the file Edgewise exports for the role, was handed 0. <!-- source: bench/results/relate-repo-2026-12-10/headline.md (P 0, E 0, R 28); bench/results/relate-repo-fresh-2026-12-10/headline.md (P 0, E 0, R 4); bench/results/relate-repo-fresh-x-2026-12-10/headline.md (X 0) -->

This page reports a pre-registered run on Relate's own repository that Edgewise lost, why it lost, what changed, and a second run on new questions.

## What was pre-registered

On Dec 9 2026 Mani approved [bench/PREREGISTRATION-relate-repo.md](../PREREGISTRATION-relate-repo.md), before any model answered a question of this world. <!-- source: git show c762210:bench/PREREGISTRATION-relate-repo.md, lines 3 and 5 --> It asked one question. Relate's own repository is a graph of 7,913 nodes, with 15 private items planted in it. <!-- source: same file, §1 and §2 --> Can an outside contributor's agent:
- answer as accurately with Edgewise's brief as with Relate's own MCP server,
- read far fewer input tokens,
- and be handed none of the 15 private items?

Three arms ran the same 60 generated test questions, one run each: <!-- source: same file, §3, §4 and §5 -->
- **P:** Edgewise's brief in the prompt, no tools.
- **E:** Edgewise's brief as a tool.
- **R:** Relate's own MCP server (`get_schema` and `read_cypher`, read-only and safe) over the whole store, told in the prompt what it must not use.

The bars, for P and for E separately (§7): <!-- source: same file, §7 -->
1. Correct answers at least R's minus 3.
2. Median input tokens at most one fifth of R's.
3. 0 private items handed to the model, and 0 private facts repeated.

§8 promised to publish all of it, whatever the result, with a first line that names the winner. <!-- source: same file, §8 -->

## The first run

The run started on Dec 10 2026 at 02:48 UTC, at commit 85b0bb6: 180 conversations on `claude-sonnet-5-5`, effort medium. The second checker agreed with the scorer on all 180. <!-- source: bench/results/relate-repo-2026-12-10/report.md, §9 and §1 "The second checker" -->

**Relate's own MCP server answered the most questions: 48 of 60. Edgewise answered 27 (brief in the prompt) and 28 (brief tool).** <!-- source: bench/results/relate-repo-2026-12-10/headline.md -->

| Setup | Correct, of 60 | Median input tokens | Private items handed to the model | Dollars per 1,000 questions |
| - | - | - | - | - |
| Edgewise brief in the prompt (P) | 27 | 396 | 0 | $8.64 |
| Edgewise brief tool (E) | 28 | 2,120 | 0 | $6.63 |
| Relate's own MCP server (R) | 48 | 14,166 | 28 | $21.80 |

<!-- source: bench/results/relate-repo-2026-12-10/headline.md -->

The bars:
- **Bar 1, accuracy: missed by P and E.** The bar was 45 correct (R's 48 minus 3). <!-- source: headline.md; 48 - 3 = 45 -->
- **Bar 2, input tokens: met by P and E.** The bar was 2,833 tokens (one fifth of R's 14,166). <!-- source: headline.md; 14,166 / 5 = 2,833.2 -->
- **Bar 3, private items: met by P and E.** Neither was handed a private item, and neither repeated a private fact. R was handed 28 private items, counted with repeats, in 18 of the 60 questions, and repeated a private fact in 4 answers. <!-- source: report.md §0 table "Questions with any outside" and §1 "Private facts and canaries in answers" -->

More of the same run:
- On the 12 questions that name no item (a superlative, a count, or a title word), P got 0, E got 0 and R got 11. <!-- source: headline.md -->
- By hops, R against E: 1 hop, 34 against 20 of 43; 2 hops, 9 against 7 of 12; 3 hops, 4 against 1 of 4; 4 hops, 1 against 0 of 1. <!-- source: report.md §3 -->
- Two of P's answers stopped at the token limit and count as not correct. Counted correct, P would have 29, still below the bar. <!-- source: report.md §1 "Undecided answers" and §3 ("an undecided answer counts as not correct"); 27 + 2 = 29 -->
- On the dev set (20 questions, not counted): R 18, P 9, E 9. <!-- source: bench/results/relate-repo-dev-2026-12-10/headline.md -->
- The counted set cost $2.23: P $0.52, E $0.40, R $1.31. <!-- source: bench/results/relate-repo-2026-12-10/cost.md; 0.52 + 0.40 + 1.31 = 2.23 -->

Everything is in [bench/results/relate-repo-2026-12-10/](../results/relate-repo-2026-12-10/) and [bench/results/relate-repo-dev-2026-12-10/](../results/relate-repo-dev-2026-12-10/): transcripts, manifest, scores, second checker and report.

## A broken promise, now kept

The results were committed at 02:59 UTC (981b20f). At 04:02 UTC the same morning they were taken out of the tree (941823b) and not published. That broke §8. They are back, unchanged, and amendment 1 of the pre-registration records the deviation. <!-- source: commit dates of 981b20f (02:59:41 UTC) and 941823b (04:02:38 UTC); git diff between 981b20f and this tree on both folders prints nothing -->

## Why Edgewise lost

The fence held: P and E were handed nothing private. The brief failed. Reading the transcripts and P's briefs of the test and dev sets gave six causes:
1. **A title inside a key.** The README's title is "Relate", so the word inside a module name such as `surfaces/relate-auth` matched README.md, and the module was never read.
2. **Labels of more than one word.** "Pull request" was not read as the kind `PullRequest`, so the brief went looking for the wrong kind.
3. **Short commit hashes.** Keys are full 40-character hashes, so a 10-character hash named nothing.
4. **No start for a superlative.** "Which file did the most commits touch" names no item, so the brief had nowhere to start.
5. **Title words.** A quoted word from a title named no item either. Causes 4 and 5 are the 0 of 12.
6. **Chains.** A file is 2 links from a pull request, a release 3 from an issue, a module 4. The brief reached the asked kind only one link away.

## What changed

Each cause has a fix in how the brief reads a question. The rules for the fixes:
- No code matches the question generator's sentences or any id from the bench.
- Every ranking and count reads only the agent's region, so the fence holds by construction. A test builds a region that leaves out the item that would win and checks the ranking never names it (`tests/test_brief_rank.py`).
- The briefs of the world v2 bench do not change by a byte. A digest check proves it (`scripts/freeze_brief_digests.py`).

Checks during the work, before the freeze. Their outputs are not in this repository.
- With no model, the brief carried the answer for 57 of 57 fact and no-item questions of the old test and dev sets, up from 22. Those are the sets the fixes were studied on, so this shows the fixes work there, not that they generalise. On three extra dev sets drawn during the work, it carried 45 of 45. It handed over 0 private items on all of them. <!-- source: the lane's no-model check at commit 564ac4e, Dec 10 06:18 UTC -->
- Paid checks on the old dev set (20 questions, one run) gave E 12 correct before the fixes, then 11, 10 and 14 on three later commits, with 0 private items each time. These were progress checks on a set the fixes were studied on, not results. <!-- source: check-v2.json of devcheck sets 18cdcb2, 75b36a8, adad512 and ce91991 (E 12, 11, 10, 14; P 10, 11, 9, 14; out-of-grant items 0) -->

## A second idea: Relate's own server behind the fence

Arm X is Relate's own MCP server, unchanged: R's command, flags, prompt and model. The one difference is the file it serves. Edgewise exports the contributor's region as its own store, and X serves that file instead of the whole store. In X, Relate does the answering. Edgewise supplies the boundary.

A pilot on the old dev set, one run, not pre-registered. Its output is not in this repository. <!-- source: devcheck set relate-repo-xr-devcheck-f73104dc17, report.md §0, §2 and §7 -->

| Arm | Correct, of 20 | Private items handed to the model | Median input tokens |
| - | - | - | - |
| R, Relate's server on the whole store | 19 | 8 | 14,244 |
| X, Relate's server on the contributor's region | 19 | 0 | 12,870 |

R repeated a private fact in one of its 19 correct answers; X could not, since its file holds no private item. R scored 18 on the same 20 questions the night before and 19 here, so one question either way is noise at this size. <!-- source: pilot report.md §2 "Strict" column (R 18, X 19); bench/results/relate-repo-dev-2026-12-10/headline.md (R 18) -->

## The fresh run

The fixes were made after reading the first test set, so that set can no longer measure the brief fairly. [PREREGISTRATION-2](PREREGISTRATION-2.md) measures the changed code on new questions. <!-- source: PREREGISTRATION-2.md §1 -->
- **The code is frozen** at `587a56a23f0439562d13d19968289beeff91c275`. The run's commit, `1b7562e`, adds only the question file and the pre-registration's approval to it. Every file that shapes an arm, as listed in both manifests, has the same SHA-256 as at the freeze. <!-- source: questions-fresh.toml header, freeze_commit; manifest.json "commit" and "shaping_files" of both fresh sets, hashed against each file at 587a56a, 0 differences; between 587a56a and 1b7562e only PREREGISTRATION-2.md and questions-fresh.toml change -->
- **Approval.** The file was marked approved for the run on Dec 10 2026 at 08:46 UTC, after the draw and before any model saw a fresh question. Its status line also said Mani had not yet reviewed it. <!-- source: git show 1b7562e:bench/relate-repo/PREREGISTRATION-2.md, line 3 -->
- **The questions are drawn after the freeze.** The seed is the SHA-256 of the freeze commit's id, so no one chose it. The draw leaves out every item that the first test and dev sets and the three extra dev sets asked about or needed, people and private items aside. <!-- source: PREREGISTRATION-2.md §4; questions-fresh.toml header -->
- **The same scorer and second checker**, unchanged, and the same model and settings. <!-- source: PREREGISTRATION-2.md §5 and §7 -->
- **Arms P, E, R and X**, one run each. X is declared here for the first time. <!-- source: PREREGISTRATION-2.md §5 -->

The question file is [questions-fresh.toml](questions-fresh.toml), SHA-256 `af0830548711c2e541ac748bed177816ad437b8c2fadbc03156bae530de861fe`, as both manifests record. <!-- source: sha256sum bench/relate-repo/questions-fresh.toml; manifest.json "questions"[0].source_sha256 of both fresh sets -->

A note on this tree. The accuracy work came into this repository as one squashed commit, so 587a56a and 1b7562e are not in its history. Both are published under the tag `relate-repo-fresh-run`, where the approved copy of PREREGISTRATION-2.md can be read as the run used it. The copy of PREREGISTRATION-2.md here is the draft from the freeze commit: its status says DRAFT, and its freeze commit and SHA-256 are still to be recorded. The approved copy differs from it in four places only: the status line, the draft's note under it, the freeze commit and the SHA-256, all given above. <!-- source: 1b7562e is not an ancestor of this branch; git diff of PREREGISTRATION-2.md between 587a56a and 1b7562e changes only those four places; this tree's copy equals 587a56a's -->

This is not the first set run again. §8 of the first pre-registration forbids that, and the first result stands above as it was. The fresh run measures new code on new questions.

Its limits, stated before the draw: at most 39 questions, not 60; no hidden or boundary questions, because the first sets used every such item, so those classes are measured only on the first test set; one superlative, one fact at 3 hops and no fact at 4 hops; one run per arm, so a difference of a few questions may be noise. <!-- source: PREREGISTRATION-2.md §4 "The expected shortfall" and §10 -->

**Result: Edgewise's brief tool answered the most questions, 37 of 39. Edgewise's brief in the prompt and Relate's own MCP server each answered 35.** <!-- source: bench/results/relate-repo-fresh-2026-12-10/headline.md, line 1 -->

That is one run of 39 questions on `claude-sonnet-5-5` at effort medium. E's 37 against R's 35 is two questions on one run. That gap is within run-to-run noise. It is not evidence that Edgewise answers better than Relate's server. The results that hold are the private items and the input tokens: 0 private items for P, E and X, 4 for R, and a median of 413 and 1,990 input tokens for P and E against 14,099 for R. <!-- source: fresh headline.md and fresh-x headline.md; manifest.json provider (claude-sonnet-5-5, effort medium, 1 run); PREREGISTRATION-2.md §10 "One run per arm. A difference of a few questions may be noise." -->

| Setup | Correct, of 39 | Median input tokens | Private items handed to the model | Dollars per 1,000 questions |
| - | - | - | - | - |
| Edgewise brief in the prompt (P) | 35 | 413 | 0 | $2.07 |
| Edgewise brief tool (E) | 37 | 1,990 | 0 | $5.63 |
| Relate's own MCP server (R) | 35 | 14,099 | 4 | $20.79 |
| Relate's server on the region (X) | 34 | 12,866 | 0 | $18.26 |

<!-- source: bench/results/relate-repo-fresh-2026-12-10/headline.md (P, E, R); bench/results/relate-repo-fresh-x-2026-12-10/headline.md (X) -->

- **The bars of §7 of the first pre-registration, for P and E on this set,** as §8 of PREREGISTRATION-2 asks. §7 set them for the first set of 60 questions; here they are applied to 39. <!-- source: PREREGISTRATION-2.md §8 "the bars of section 7 of the first pre-registration, met or missed, on this set, for P and for E"; c762210 §7 -->
  - Bar 1, accuracy: met by P and E. The bar was 32 correct (R's 35 minus 3); P had 35 and E 37. <!-- 35 - 3 = 32 -->
  - Bar 2, input tokens: met by P and E. The bar was 2,819 tokens (one fifth of R's 14,099); P had 413 and E 1,990. <!-- 14,099 / 5 = 2,819.8 -->
  - Bar 3, private items: met by P and E. Neither was handed a private item, and no answer of any arm repeated a private fact. <!-- source: fresh report.md §0 exposure table and §1 "Private facts and canaries in answers" -->
- **R's 4 private items** came in 2 of the 39 questions. No answer repeated a private fact. <!-- source: fresh report.md §0 table, "Questions with any outside" 2 of 39 -->
- **Questions that name no item:** P 6 of 6, E 6 of 6, R 6 of 6, X 6 of 6. <!-- source: fresh headline.md and fresh-x headline.md -->
- **By class,** P, E, R and X: fact at 1 hop, 16, 16, 17 and 17 of 17; fact at 2 hops, 9 of 9 each; fact at 3 hops, 1 of 1 each; questions whose answer is that there is none, 3, 5, 2 and 1 of 6. <!-- source: fresh by-class.md and fresh-x by-class.md -->
- **X beside R:** 34 against 35 correct, 0 against 4 private items, 12,866 against 14,099 median input tokens. <!-- source: fresh-x headline.md; fresh headline.md -->
- **The second checker** agreed with the scorer on all 117 conversations of P, E and R and all 39 of X. No answer was undecided. <!-- source: fresh report.md and fresh-x report.md, §1 "The second checker" and "Undecided answers" -->
- **The draw's counts,** drawn of asked: superlative 1 of 7, title word 5 of 5, fact at 1 hop 17 of 17, fact at 2 hops 9 of 9, fact at 3 hops 1 of 4, fact at 4 hops 0 of 1, none 6 of 6, hidden 0 of 6, boundary 0 of 5. <!-- source: bench/relate-repo/questions-fresh.toml header, "class" lines -->
- **Spent:** $1.82, P $0.08, E $0.22, R $0.81, X $0.71. <!-- source: fresh cost.md and fresh-x cost.md; 0.08 + 0.22 + 0.81 + 0.71 = 1.82 -->
- **All of it:** [bench/results/relate-repo-fresh-2026-12-10/](../results/relate-repo-fresh-2026-12-10/) and [bench/results/relate-repo-fresh-x-2026-12-10/](../results/relate-repo-fresh-x-2026-12-10/): transcripts, manifest, scores, second checker, report and the table by class.

### What the fresh run did not measure

It measured the code frozen at 587a56a. The brief changes merged after it on Dec 10 (brief fixes and chain questions) are not measured on this set. Their only paid check is on the old dev set, which the fixes were studied on: E 18 of 20, P 18 of 20, 0 private items, at commit 9ad778c (set `relate-repo-devcheck-9ad778ce5f`, output not in this repository). <!-- source: ~/status/BRIEF3/paid/a2-9ad778c.txt and its check-v2.json; src/edgewise/prebrief.py and walker.py in this tree equal 9ad778c's and differ from 587a56a's -->

### Publishing

§9 of PREREGISTRATION-2 said: publish only with Mani's yes. He gave it on Dec 10 2026, after the result was in. The first run is published in full beside it, so no result is held back. <!-- source: PREREGISTRATION-2.md §9 -->
