# Edgewise at a million items: the records behind the numbers

Measured on Dec 4 2026 on one cloud machine (16 vCPUs, 62 GB), on three stores of about a million items each: world v2 grown to 1,000,744 items, a Stack Exchange dump and an OpenAlex extract. [docs/results.md](../../../docs/results.md#at-a-million-items) says what the numbers mean; this folder holds where they come from.

- `report.md` is the first measurement, taken before the speed fixes: how each store was built, sizes, tile counts, the 100k to 1M scaling table, the slow Stack Exchange question and its diagnosis, hub questions, the one-transaction region write. Its "find does not survive 1M" and "170 s question" are the numbers the fixes were made against. It has been edited for publication: the cloud machine's name, its account, times of day, internal names of work streams, a cost estimate and a section on a test run of the whole suite on that machine were removed. Every number left is as measured.
- `after-fixes/session1/` and `after-fixes/session2/` are the raw timings after the fixes, one JSON per run (home-directory paths of the machine shortened to `~/`). Session 1 ran with other jobs on the machine, so its times run somewhat high. Session 2 is the re-measure with the walks fix and the saved search index; its `digests-per-question.tsv` lists, for every question, the answer digest before and after (the same in all 78) with cold and warm times and tile loads.
- The raw phase files of the first measurement (every store, tile and walker phase of `report.md`) stayed on the machine; `report.md` carries their numbers.

## Which file backs which number

Times are medians, as in docs/results.md. "Before" is the code just before each fix.

| Number in docs/results.md or the README | Source |
|---|---|
| 1,000,744 items (939,558 in the crew's region); 1,321,489 (1,195,010); 1,037,406; tiles of 256 members | `report.md`, scaling table and "Real data at 1M" |
| Repeat keyword search, OpenAlex, 12 questions: 72 s before | `session1/k1-find-old-oa.json`, `warm_median_ms.p50` = 71,630.65 ms (1 run) |
| ... 67 ms now | `session2/fs-oa-2.json` 66.79 ms, `fs-oa-3.json` 66.28 ms, `session1/k1-find-new-oa.json` 68.03 ms (5 repeats each) |
| Repeat keyword search, Stack Exchange, 107 ms | `session1/k1-find-new-se.json` 106.91 ms, `session2/fs-se-1.json` 106.86 ms |
| First keyword search in a new process, before saving the index: 229 s (OpenAlex), 220 s (Stack Exchange) | `session1/k1-find-new-oa.json`, `k1-find-new-se.json`, `first_find_s` |
| ... with the index saved: 50 s, 59 s | `session2/fs-oa-2.json` 49.7 s and `fs-oa-3.json` 51.6 s; `fs-se-2.json` 58.7 s and `fs-se-3.json` 59.2 s (run 3 after dropping the page cache) |
| First keyword search ever on a region, 228 to 236 s | `session2/fs-se-1.json` 227.6 s, `fs-oa-1.json` 236.5 s |
| Saved index 0.6 to 0.85 GB | `session2/index-size.txt` (596 MB OpenAlex, 844 MB Stack Exchange) |
| 45 Stack Exchange questions, slowest: 224 s first, 196 s after, before | `session1/k2-se-f4base.json`, largest `cold_ms_median` 223,999 and `warm_ms_median` 195,800 (1 run) |
| ... now 2.0 s first, 0.35 s after | `session2/k2-se-bw.json`, largest `cold_ms_median` 2,023 and `warm_ms_median` 345 (3 runs) |
| Three hub questions on world v2, slowest first time: 26 s before | `session1/k2-v2hubs-new.json`, `cold_ms_median` of h1 26,125 (5 runs) |
| ... now 5.3 s | `session2/k2-v2hubs-bw.json`, h1 5,277 (5 runs) |
| Hub questions asked again: 1.2 to 57 s before | `session1/k2-v2hubs-k2base.json`, `warm_ms_median` 1,166 to 57,073 (3 runs) |
| ... now 5 to 51 ms | `session1/k2-v2hubs-new.json` 4.9 to 51.0 ms; `session2/k2-v2hubs-bw.json` 4.3 to 50.4 ms |
| 30 dev questions on world v2, median: 334 ms first time and 317 ms after, before | `session1/k2-v2dev-f4base.json`, median of `cold_ms_median` 334.0 and of `warm_ms_median` 316.9 (1 run) |
| ... now 124 ms and 4.3 ms | `session2/k2-v2dev-bw.json`, 124.1 and 4.31 (5 runs) |
| Slowest dev question: 16.6 s first and 14.6 s after, before | `session1/k2-v2dev-new.json`, largest `cold_ms_median` 16,593 and `warm_ms_median` 14,574 (5 runs) |
| ... now 3.1 s and 0.11 s | `session2/k2-v2dev-bw.json`, 3,051 and 110 |
| Writing the 1.2M-member Stack Exchange region: 397 s; 57 s when nothing changed; 91 s when 1% changed | `session1/k3-se.json`, `write_s` of `after_first` 396.66, `after_again` 57.32, `after_changed` 90.91 (1,183,060 members after the change; 1 run each) |
| ... did not finish in an hour (the one-transaction write) | `report.md`, "region.write in one transaction at 1M": it was still inside one commit after about 58 minutes and was ended at the 60 minute cap; run on older code than the 397 s |
| Every brief and every search answer compared was identical before and after | `session2/digests-per-question.tsv` (78 questions: 30 dev, 3 hub, 45 Stack Exchange); the `digest` fields of the k1 and k2 files |

A figure in docs/results.md that mixes two sessions says so in its row; the "before" of a row is always the version named in the table above, so the reader can find it.
