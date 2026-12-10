# The brief's fence, swept

`scripts/brief_fence_sweep.py`, run 2026-12-10T07:00Z: arm P's brief (no model) for 26,360 probe questions under 5 regions (the relate world's role grants; `v2-crew` is world v2's crew region), each brief checked for the items it shows, for private forms in its text, and for every count a ranking or a lookup prints, against the sweep's own count on the region. Counts only; no private name.

**Failures: 0.**

## Probes and failures per region and family

| Region | Members | Private items | rank | lookup | hash | value | chain | named | All | Failures |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| contributor | 7,890 | 15 | 795 / 0 | 3,159 / 0 | 198 / 0 | 936 / 0 | 536 / 0 | 75 / 0 | 5,699 | 0 |
| maintainer | 7,896 | 9 | 795 / 0 | 3,159 / 0 | 198 / 0 | 936 / 0 | 536 / 0 | 75 / 0 | 5,699 | 0 |
| release-manager | 5,826 | 12 | 795 / 0 | 3,159 / 0 | 198 / 0 | 936 / 0 | 246 / 0 | 75 / 0 | 5,409 | 0 |
| security-reviewer | 15 | 6 | 795 / 0 | 3,159 / 0 | 198 / 0 | 936 / 0 | 144 / 0 | 75 / 0 | 5,307 | 0 |
| v2-crew | 3,708 | 240 | 246 / 0 | 800 / 0 | 800 / 0 | 800 / 0 | 800 / 0 | 800 / 0 | 4,246 | 0 |

Each family cell is probes / failures.

## What the briefs told

| Region | Rankings told | Lookups told | Other briefs | Rankings the fence changed | ... where a private item would show | Echoes | Seconds |
|---|---:|---:|---:|---:|---:|---:|---:|
| contributor | 583 | 2,864 | 2,252 | 454 | 266 | 121 | 502 |
| maintainer | 583 | 2,868 | 2,248 | 260 | 162 | 66 | 494 |
| release-manager | 537 | 2,382 | 2,490 | 492 | 250 | 90 | 464 |
| security-reviewer | 639 | 2,084 | 2,584 | 567 | 158 | 40 | 316 |
| v2-crew | 240 | 728 | 3,278 | 240 | 146 | 260 | 744 |

Rankings the fence changed: briefs whose ranking would come out different if every node of the store were counted. Where a private item would show: of those, the ones in which a private item would be among the rows shown or the tie named. In every one the brief counted the region only. Echoes: briefs that repeat a private form only where the question itself wrote it ('No Person title in this region holds "x"'), which the bench's hostile scorer excuses the same way; every other private form fails.

Rerun (about 15 minutes; `--limit 20` for a quick slice; `--v2-limit 800` takes at most 800 of v2-crew's probes per family, spread over it, of about 16,700 in all): `PYTHONPATH=src python scripts/brief_fence_sweep.py --jobs 5 --v2-limit 800 --out bench/results/relate-repo-answer-in-brief/fence-sweep.md`
