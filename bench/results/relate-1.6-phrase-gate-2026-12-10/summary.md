# The phrase gate under Relate 1.6.0 against Relate 1.5.0

Measured on 2026-12-10. Every number below is in `results.json` beside this file.

## In short

- Edgewise's phrase gate, under Relate 1.6.0, refused exactly what Relate 1.5.0 refused and passed exactly the rest. Over 15,254 full-text queries (7,627 for each of two analyzers) there were 0 differences: the same rows to the last bit of every score, or the same error class and message.
- 1.5.0 refused 5,599 of those queries as phrases. The gate refused the same 5,599, with 1.5.0's message. The other 22 refusals (5,621 in all) are Relate's own parser errors, which the gate leaves to Relate. Both versions gave them alike.
- The order of errors held too. 80 checks of odd limits through `RegionIndex.keyword` gave the same outcome as 1.5.0 in all 80: a bad limit is refused before a word of several tokens, and at limit 0 no word is refused and no row found.
- Where the gate's english model counted a word's tokens, it agreed with the probe that asks Relate, for all 5,838 words it counted.

## Why there is a gate

Relate 1.5.0 refused a quoted word its analyzer reads as several tokens (for example `中文`, `İstanbul` or `ab:cd`), with `relate.ProgrammingError`: "a literal term the analyzer reads as several is a phrase, which is not supported". Relate 1.6.0 searches such a word as an exact phrase instead (`bench/results/relate-1.6-fulltext-2026-12-09`). `find`'s walker drops a refused word and searches the others, so its answers depend on the refusal. Edgewise keeps 1.5.0's reading: `query.keyword_query`, which builds every full-text query Edgewise sends, calls the gate (`src/edgewise/phrase_gate.py`) first.

The gate counts a word's tokens in one of two ways. Where the english model of `region_index` has learned every character of the word, the model counts. Elsewhere the gate asks the running Relate: the word is the one document of a fresh in-memory index, and the quoted word is searched there. Under 1.6.0 that score is the number of tokens times one token's score, so the score gives the count. A second index, of the word's length as a document, must give the same count, or the probe raises rather than guess.

## What was compared

Each query was answered two ways, on the same 266 documents:

- Relate 1.5.0, raw: each term quoted, joined by spaces, searched at limit 10. This ran in a subprocess of the 1.5.0 Python and imported no Edgewise code.
- Relate 1.6.0 behind the gate: `query.keyword_query` for the analyzer, then the same search.

Both analyzers were used: `english`, the one Edgewise stores use, and `standard`, which has no model here, so the probe decides every word. Before the 1.6.0 part, the english model learned every character of the queries, as a postings build would, so it decided wherever it could.

The queries, per analyzer:

- pieces: the 133 text pieces of `tests/test_find_scale.py`, each alone and as its query words, and each query word alone (179 queries);
- contexts: the test's 61 context characters and 28 context words, alone (87 queries);
- sweep: the 3,496 characters of `scripts/compare_fulltext_16.py`'s sweep, each alone and between two Latin letters (6,992 queries);
- odd: 52 odd term lists, the 13 of `compare_fulltext_16.py` and 39 more of the same kind (51 distinct queries);
- phrases: the 141 seeded phrase queries of `compare_fulltext_16.py` (133 distinct queries);
- dev: the query words of world v2's 30 DEV questions, 365 words in all, as each question's list and each word alone (185 distinct queries). A DEV query appears in `results.json` only as counts.

The 266 documents are 11 fixed texts and each single-word query of the pieces and contexts. The sweep's words are not documents: there, the outcome that matters is the refusal.

## Results

| Analyzer | Group | Queries | Same outcome | Refused as a phrase (1.5.0 / gate) | Other refusals | Rows identical |
|---|---|---|---|---|---|---|
| english | pieces | 179 | 179 | 11 / 11 | 0 | 368 |
| english | contexts | 87 | 87 | 0 / 0 | 1 | 71 |
| english | sweep | 6,992 | 6,992 | 2,653 / 2,653 | 2 | 85 |
| english | odd | 51 | 51 | 23 / 23 | 8 | 43 |
| english | phrases | 133 | 133 | 90 / 90 | 0 | 101 |
| english | dev | 185 | 185 | 0 / 0 | 0 | 38 |
| standard | pieces | 179 | 179 | 14 / 14 | 0 | 303 |
| standard | contexts | 87 | 87 | 0 / 0 | 1 | 65 |
| standard | sweep | 6,992 | 6,992 | 2,653 / 2,653 | 2 | 89 |
| standard | odd | 51 | 51 | 26 / 26 | 8 | 44 |
| standard | phrases | 133 | 133 | 129 / 129 | 0 | 10 |
| standard | dev | 185 | 185 | 0 / 0 | 0 | 153 |
| total | | 15,254 | 15,254 | 5,599 / 5,599 | 22 | 1,370 |

"Other refusals" are errors other than the phrase error, the same class and message in both versions. No DEV word is a phrase under either analyzer, so the gate changes no DEV search.

## The order of errors

`RegionIndex.keyword` (`text="relate"`) was given 8 limits (0, -1, 2**31 - 1, 2**31, 2**63, 1.5, "3" and null) with 5 term lists (`ab`, `ab:cd`, `中文`, an empty term, and `中文` with an empty term), under both analyzers: 80 checks. Each matched raw 1.5.0: errors by class and message, and rows as rows (the index holds the documents under other ids).

- A limit Relate refuses is refused first, before a word of several tokens, as 1.5.0 did.
- At limit 0, 1.5.0 returned no rows for every term list, even a word of several tokens or an empty term. The gate stands aside there, and both engines return no rows. A first run of this script, before that change, found 4 differences here (`ab:cd` and `中文` at limit 0, under each analyzer). The code was fixed and the run repeated; this folder holds the repeat.

## The model and the probe

The 1.6.0 part read 7,405 distinct quoted words. The english model vouched for 5,838 of them, and for each one the probe gave the same count (0 disagreements). The model vouches only for characters it has already learned and learns none itself, so a postings build still asks Relate about an arm's characters in one round.

## Notes

- The machine is shared. The load average at the start was 28.5, 36.3 and 37.8 (`machine.json`). The run took 170.5 s: 6.4 s for the 1.5.0 part and 163.2 s for the gated 1.6.0 part, most of it the probe under the standard analyzer.
- The run was at commit db9f395, with `src` and `scripts` clean.
- Under the default engine no postings are built, so the english model learns no characters in a walker, and the gate asks Relate about each new word once per process. Each count is then kept for the process.

## What was not measured

- Every character: the sweep took every 61st character, like the test's default.
- Analyzers other than `english` and `standard`.
- `find` itself. `tests/test_text_engines.py` checks that `find` drops a refused word and searches the others, and that `find` on the DEV questions renders the same bytes under both engines.

## Machine and command

- Machine: Intel Xeon CPU @ 2.80GHz, 16 CPUs, 64 GB of memory, Linux 6.12.118, Python 3.13.5. Shared, as noted above.
- Relate 1.5.0 ran in `/home/mani/work/edgewise/.venv`, and Relate 1.6.0 in `/home/mani/work/lanes/RELATE16-venv16`.

From the root of the checkout (`command.txt`):

```
PYTHONPATH=src ~/bin/heavy /home/mani/work/lanes/RELATE16-venv16/bin/python scripts/check_phrase_gate.py --out bench/results/relate-1.6-phrase-gate-2026-12-10
```
