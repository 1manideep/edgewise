# Relate 1.6.0 full-text SEARCH against Edgewise's postings

Measured on 2026-12-09. Every number below is in `results.json` beside this file.

## In short

- On world v2's 30 DEV questions, all four ways of answering a keyword arm gave the same rows: 720 searches, 6,129 rows, each id, order and score identical to the last bit.
- Relate 1.6.0 does better than Edgewise's own code in two places.
  - It answers a quoted word that its analyzer cuts into several tokens (for example `中文`, `アb` or `İstanbul`) as an exact phrase. Relate 1.5.0 refused such a word, and Edgewise's postings copy 1.5.0, so they refuse it too. None of the 720 DEV searches hit this case.
  - On the crew region, its time from rows to the first answer on every index is shorter than the postings': 338.6 ms against 735.6 ms (medians). Relate 1.5.0 took 321.9 ms.
- Edgewise's postings are faster on repeated searches. On the crew region the median was 0.095 ms, against 0.250 ms for 1.6.0 and 4.722 ms for 1.5.0. On a synthetic region of 100,000 members it was 1.736 ms, against 3.062 ms for 1.6.0 and 727.1 ms for 1.5.0.
- Relate 1.6.0 cuts documents and lowercases text exactly as 1.5.0 did, on everything swept here. What changed is how a quoted query word is read, not how text is cut.

## What was compared

`find` ran on world v2 for each of the 30 DEV questions, under the crew scope (`bench/v2/scope-crew.toml`) and the open scope (`bench/v2/scope-open.toml`), once with each fusion path (`auto` and `python`). Every keyword arm it sent the region index was recorded: label, property, terms (from `query.keyword_terms`) and limit. That gave 360 distinct arms per scope, all at limit 20. Each arm was then answered four ways:

- (a) Edgewise's postings, under Relate 1.5.0 (the version `pyproject.toml` pins). This is `RegionIndex.keyword` on a fresh region index, the production path.
- (b) Relate 1.6.0 FULLTEXT SEARCH on the region index.
- (c) Relate 1.5.0 FULLTEXT SEARCH on the region index.
- (d) Edgewise's postings under Relate 1.6.0.

(b) and (c) use the reference index of `tests/test_find_scale.py`: the region index before postings (commit f386032). The script reads its text from the test file and checks it against the test's digest. Each version used a copy of the store built under it: `demo-v2.rl` for 1.5.0 and `demo-v2-16.rl` for 1.6.0. Both gave the same region rows (one digest per scope). An outcome is the rows as (id, score as an exact float), or the error class and message. Questions appear in the results only by index.

## Ranks

| Scope | Searches | Rows | a = b | a = c | b = c | d = b |
|---|---|---|---|---|---|---|
| crew | 360 | 3,007 | 360 (3,007 rows) | 360 (3,007 rows) | 360 (3,007 rows) | 360 (3,007 rows) |
| open | 360 | 3,122 | 360 (3,122 rows) | 360 (3,122 rows) | 360 (3,122 rows) | 360 (3,122 rows) |
| total | 720 | 6,129 | 720 (6,129 rows) | 720 (6,129 rows) | 720 (6,129 rows) | 720 (6,129 rows) |

Each cell counts the searches whose outcomes are identical, and in brackets the rows identical in id, place and exact score. There are no differences, so there is no cause to give. No search failed, and no arm fell back to Relate (`fallbacks` is empty under both versions).

## The analyzer edge cases

Under Relate 1.6.0, `tests/test_find_scale.py` fails 4 tests (25 pass, including every character sweep). The four failures have one cause. Each is a query word that the analyzer cuts into several tokens: `アb`, `中文`, `İstanbul` and `abアイ`. In each, the postings raise ProgrammingError where Relate 1.6.0 answers. The script ran the same documents and queries under both versions to find the rules.

Rule 1. A quoted word that the analyzer reads as several tokens is a phrase in 1.6.0.
- 1.5.0 refused it with ProgrammingError: "Invalid fulltext query term '...': a literal term the analyzer reads as several is a phrase, which is not supported".
- 1.6.0 searches it as an exact phrase. Its tokens must stand next to each other, in order, inside one text. The texts of a list value do not join.
- A stopword inside the phrase is dropped but keeps its place, as a gap any token can fill. Places count from the first token that is not a stopword.
- A found phrase adds `(sum of its tokens' idf, left to right) * f / (f + 1.2 * (0.25 + 0.75 * dl / avg))` to the score. Here `f` is the number of places the phrase occurs, and each token's idf counts the documents that hold that token anywhere.
- This reading was written down and then checked against 1.6.0 over 300 seeded documents and 141 queries (97 phrase queries, 44 single-term queries). It gave all 141 outcomes and all 11,964 rows bit for bit. 1.5.0 refused all 97 phrase queries. The 44 single-term queries were identical in both versions.
- Edgewise's postings follow 1.5.0: they raise 1.5.0's error for such a word. `find`'s walker then drops the word and searches the others.

Counts for rule 1:
- Characters swept: 3,496. These are every 61st assigned character from U+00A0 to the end of plane 2, every 61st of plane 3, every 61st unassigned code point, every 61st private-use character, plus the test's context characters and the characters of its text pieces.
- Each character between two Latin letters (`ab?cd`) as a query word: for 2,653 characters the word becomes several tokens. 1.5.0 refused all 2,653. 1.6.0 answered all 2,653, and each found its own document. The other 843 were identical in both versions.
- Each character alone as a query word: identical for all 3,496.
- The test's text pieces: 148 query words. Five differ, all by this rule: `İstanbul`, `ひらがな`, `アb`, `中文` and `日本語`. 1.5.0 refused each one, and 1.6.0 answered each one.
- `İstanbul` is not a change in lowercasing. Both versions lowercase `İ` (U+0130) to `i` followed by U+0307, and U+0307 cuts the word, so it becomes two tokens in both.

Rule 2. Escaped query-syntax characters that cut a word make it a phrase too.
- Of 21 odd inputs that `RegionIndex.keyword` passes on to Relate's parser (13 term lists and 8 limits), 18 gave identical outcomes.
- The 3 that differ are the terms `ab:cd`, `ab^2` and `ab OR cd`. Quoted, each is literal text that cuts into several tokens. 1.5.0 refused each one. 1.6.0 searched each as a phrase: one row for `ab:cd`, none for the other two on the probe's documents.
- The other refusals did not change, message included: an empty term (alone or beside another), an unclosed quote, and every bad limit (-1, 2**31, 2**63, 1.5, "3" and null).

No change found in these:
- `toLower`: identical on all 203,696 code points from U+0000 to U+323AF (surrogates left out).
- Documents: 111,872 documents, each swept character set inside 32 contexts built from the test's context and side words. Every document had the same length in tokens under both versions, and the 78 searches for the context words found the same documents.
- Edgewise's character probe learned the same 138 classes under both versions and left no character uncertain.

## Time

All times are wall-clock milliseconds, given as the median and then, in brackets, the nearest-rank 95th percentile. Each engine ran in a fresh process in every round. The engine order rotated from round to round, over 7 rounds. All three engines gave the same answers (one digest per region).

- Regions:
  - crew: world v2's crew region. 3,708 members, 12 indexes, and the 360 DEV arms of that scope, each repeated 3 times a round.
  - synthetic: 100,000 members of one label, seed 20261209. Each title is built like the test's random texts: pieces from the test's list, each followed by one of its separators. Five queries at limit 100, each repeated 5 times a round.
- Engines:
  - Relate FULLTEXT: the nodes are created in an in-memory database ("load"), then the full-text indexes are created. "Build" is load plus index creation.
  - Postings: `Postings.attempt` builds them from the same rows. This includes the character probe that Edgewise runs once per process. The probe was not timed on its own.
  - In both cases the rows are already in memory, so reading the store is not included.
- Columns:
  - "First search" is the first search on each index after the build. On the crew region that is 12 searches a round (84 in all); on the synthetic region, 7.
  - "Build + first" is the build plus all of those first searches: the time from rows to an answer on every index.
  - "Repeat search": 7,560 searches on crew and 175 on synthetic.

| Region | Engine | Build | First search | Build + first | Repeat search |
|---|---|---|---|---|---|
| crew | Relate 1.5.0 | 236.6 (284.6) | 5.59 (20.5) | 321.9 (382.0) | 4.722 (17.05) |
| crew | Relate 1.6.0 | 285.9 (334.5) | 2.42 (10.5) | 338.6 (377.3) | 0.250 (0.574) |
| crew | postings | 733.8 (891.8) | 0.162 (0.386) | 735.6 (894.2) | 0.095 (0.304) |
| synthetic | Relate 1.5.0 | 4,374 (6,700) | 713.4 (1,420) | 5,053 (8,069) | 727.1 (1,078) |
| synthetic | Relate 1.6.0 | 6,235 (8,051) | 420.6 (884.5) | 6,781 (8,935) | 3.062 (10.49) |
| synthetic | postings | 2,282 (2,920) | 2.007 (2.213) | 2,284 (2,922) | 1.736 (3.071) |

Repeated searches on the synthetic region, query by query, median (p95):

| Query | Relate 1.5.0 | Relate 1.6.0 | postings |
|---|---|---|---|
| one common word | 663.1 (1,048) | 2.266 (4.547) | 1.736 (1.959) |
| three common words | 736.4 (1,280) | 5.662 (10.34) | 2.571 (2.987) |
| one word no member holds | 727.1 (1,018) | 0.346 (0.487) | 0.054 (0.083) |
| one common word and one absent word | 746.2 (1,110) | 1.809 (3.303) | 1.263 (1.494) |
| five common words | 730.1 (1,011) | 7.378 (12.85) | 2.871 (3.202) |

What the times show:
- Relate 1.6.0's posting lists and corpus cache (relate#1286, relate#1304) remove the full scan on repeated searches. At 100,000 members a repeated search fell from 727.1 ms to 3.062 ms (medians).
- The first search on an index still carries the cost of building that cache: 420.6 ms at 100,000 members, against 713.4 ms under 1.5.0.
- Creating the nodes ("load") took longer under 1.6.0: 6,157 ms against 4,304 ms at 100,000 members, and 237.8 ms against 190.3 ms on crew (medians). That is node creation, not full-text.
- On crew, the postings build (733.8 ms) costs more than Relate's load and index together, so Relate 1.6.0 reaches its first answers sooner. After that the postings answer each search faster.

## Notes

- The 1.5.0 copy of world v2 used here (`demo-v2.rl` on the measuring machine) is an older build whose embedded relate.yaml turns on the hybrid-search preview. On it, `find`'s region index opens with the preview and answers every keyword arm with Relate's FULLTEXT SEARCH, not with the postings (`find_index` in `results.json`: `own_text` false, `preview` true). Stores Edgewise builds today name no preview, and neither does the published demo-data-v2 file, so on them `find` uses the postings, as it did here under 1.6.0 (`own_text` true). The ranks are the same either way.
- The machine is shared with other jobs and was not idle during any run. Timing jobs waited for a slot through `~/bin/heavy`. The load average at the start was 6.61, 9.02 and 9.83 (`machine.json`). Read the times as one sample on a shared machine.
- Each synthetic query word occurs in many members, because the texts are built from a short list of pieces. A region with a larger vocabulary was not measured.

## What was not measured

- Every character: the sweep took every 61st character, like the test's default. Nothing ran with `EDGEWISE_CHAR_SWEEP=all`.
- Phrase scores beyond plain ASCII words. For other scripts, phrases were checked only as found or not found, through the character sweep and the text pieces.
- The `db.index.fulltext.query*` procedures, `COMBINE` (gone in 1.6.0) and fused searches. Only keyword arms were compared.
- 1.6.0's corpus cache across processes or reopened stores. Every round started new processes.
- Postings timing under 1.6.0. The postings were timed only under 1.5.0. Their ranks under 1.6.0 are column d above.

## Machine and command

- Machine: Intel Xeon CPU @ 2.80GHz, 16 CPUs, 64 GB of memory, Linux 6.12.118, Python 3.13.5. Shared, as noted above.
- Relate 1.5.0 ran in `/home/mani/work/edgewise/.venv`, and Relate 1.6.0 in `/home/mani/work/lanes/DATA-venv16`.
- Run: 2026-12-09, 23:15:08Z to 23:22:48Z, at commit 45df3a2 with the script added.

From the root of the checkout:

```
PYTHONPATH=src ~/bin/heavy /home/mani/work/edgewise/.venv/bin/python scripts/compare_fulltext_16.py --out bench/results/relate-1.6-fulltext-2026-12-09 --rounds 7
```

`command.txt` holds this command and the rerun that checks the counts (ranks and edge cases into another folder). That rerun gave the same `ranks` and `edges` sections, every count and outcome, apart from the run times.
