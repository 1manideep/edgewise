# Relate 1.6.0 against 1.5.0, for Edgewise

Measured on 2026-12-09. Every number below is in `results.json` beside this file.
Full-text ranks are in [relate-1.6-fulltext-2026-12-09](../relate-1.6-fulltext-2026-12-09/summary.md),
shortest paths in [relate-1.6-shortest-2026-12-09](../relate-1.6-shortest-2026-12-09/summary.md).

## In short

- Briefs: 120 of 120 briefs on world v2 under Relate 1.6.0 are byte-identical to the digests frozen under 1.5.0. That is the 30 DEV questions, crew region and open scope, on world v2 with hashed vectors and with real embeddings.
- Tool calls: 377 of 385 calls of the golden transcript on world v2 are byte-identical between the two versions. 4 `find` calls differ. Of the 4 other calls that differ, 4 differ only in the line that says what the session has left.
- Vector search, with the index declared as Edgewise declares it: 1.5.0 gave 40 of 40 top-10 lists exact, recall@10 1.000; 1.6.0 gave 17 of 40 top-10 lists exact, recall@10 0.925.
- With `vector.quantization.enabled: false` on the index, 1.6.0 gave 40 of 40 top-10 lists exact, recall@10 1.000, and 1.5.0 gave 40 of 40 top-10 lists exact, recall@10 1.000.
- The `hybrid-search` preview: 1.5.0 opens with it; 1.6.0 refuses it (`` OperationalError: semantic error: SemanticError: invalid preview value: unknown preview feature 'hybrid-search' (known features: local-callables, ontology, mixed-label-syntax, coll-zip, vortex-store) ``).
- `SEARCH ... COMBINE`: on 1.5.0 with the preview it runs; on 1.6.0 it is refused (`` OperationalError: semantic error: SemanticError: the `COMBINE` search source is not supported ``).
- Leak sweep on Relate's own repository under 1.6.0, on the same store as the 1.5.0 record ([data/relate-repo/leak-check.md](../../../data/relate-repo/leak-check.md)): 44,137 tool calls under 4 role grants reached 0 of the planted private items outside each grant. With the fences taken out, the same sweep reached 27, so the check still catches a leak ([the record](leak-check-relate-1.6.0.md)).
- A store written by 1.5.0: 1.6.0 opened it read-only and left its bytes unchanged, and opened it read-write. After the read-write open, 1.5.0 refused it: `OperationalError: storage error: unsupported snapshot version 9`.
- Hidden items: facts about 200 items the crew region hides changed 0 of 193 crew calls under 1.6.0, compared with 1.6.0 without them (0 of 193 under 1.5.0). So the hidden-facts test of tests/test_life_security.py fails under 1.6.0 only because it compares with calls frozen under 1.5.0, not because hidden items reach a result.

## Briefs under 1.6.0

| World | Scope | Briefs | Identical to 1.5.0 |
|---|---|---|---|
| hashed | crew | 30 | 30 |
| hashed | open | 30 | 30 |
| real | crew | 30 | 30 |
| real | open | 30 | 30 |

Graph digest identical to 1.5.0's: hashed yes, real yes. The real store was built under 1.6.0 by `edgewise.demo.worlds.build_v2` in 34.5 s, without compaction: the build compacts only with a `relate` command of the version Edgewise pins, and the one installed is 1.5.0.

## The golden transcript, call by call

| Calls | 1.5.0 | 1.6.0 | Identical | Different (call index) |
|---|---|---|---|---|
| crew/answer | 33 | 33 | 33 | none |
| crew/find | 36 | 36 | 34 | 29, 34 |
| crew/path | 29 | 29 | 28 | 23 |
| crew/walk | 64 | 64 | 63 | 59 |
| crew/why | 31 | 31 | 31 | none |
| open/answer | 33 | 33 | 33 | none |
| open/find | 36 | 36 | 34 | 29, 34 |
| open/path | 29 | 29 | 28 | 23 |
| open/walk | 63 | 63 | 62 | 59 |
| open/why | 31 | 31 | 31 | none |

Each `find` that differs, by the ids it returned:

- crew/find call 29: the same ids in the same order: no. Only under 1.5.0: Ticket:HLP-2. Only under 1.6.0: Doc:docs/platform/status-page-overview.md.
- crew/find call 34: the same ids in the same order: no. Only under 1.5.0: Ticket:HLP-2. Only under 1.6.0: Doc:docs/platform/status-page-overview.md.
- open/find call 29: the same ids in the same order: no. Only under 1.5.0: Ticket:HLP-2. Only under 1.6.0: Doc:docs/platform/canary-deploy-debugging.md.
- open/find call 34: the same ids in the same order: no. Only under 1.5.0: Ticket:HLP-2. Only under 1.6.0: Doc:docs/platform/canary-deploy-debugging.md.

Keyword ranks did not change on these questions (720 of 720 keyword searches identical, in the
full-text folder), so these `find` differences come from the vector side, as the vector result
above would lead one to expect. The hashed world's vectors are not real embeddings.

## Why Edgewise still pins 1.5.0

- A store whose `relate.yaml` names the `hybrid-search` preview does not open under 1.6.0, and the
  walker's `combine` path and its tests need `COMBINE`.
  Stores Edgewise builds today name no preview.
- Vector search is approximate by default in 1.6.0. One index option,
  `vector.quantization.enabled: false`, makes it exact on both versions.
  Edgewise does not set it yet.
- A quoted word that the analyzer cuts into several tokens is a phrase in 1.6.0, where 1.5.0 and
  Edgewise's postings refuse it (4 tests of `tests/test_find_scale.py`; see the full-text folder).
- A read-write open moves a store to a format 1.5.0 cannot read.

## Machine and command

- Machine: Intel(R) Xeon(R) CPU @ 2.80GHz, 16 CPUs, Python 3.13.5, shared with other jobs. No times are reported here.
- Relate 1.5.0 and 1.6.0, in two virtual environments that differ only in `relate-db`.

From the root of the checkout:

```
PYTHONPATH=src ~/bin/heavy python scripts/check_relate_16.py --out bench/results/relate-1.6-upgrade-2026-12-09
```
