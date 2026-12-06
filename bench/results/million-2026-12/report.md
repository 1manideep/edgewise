# The 1M check: world v2, Stack Exchange and OpenAlex at about a million items

This is the first measurement, taken on Dec 4 before the speed fixes described in docs/results.md. The numbers after the fixes are the files in `after-fixes/`; see README.md in this folder for which file backs which number. Where the two disagree, the later files win.

Machine: one cloud virtual machine, n2-standard-16 (16 vCPUs), 62 GB RAM, Debian 13, Python 3.13.5. No secrets or API keys were on it.

**Engine versions.** Every number names the engine source it ran on.
- "8d079f9-src" means the engine source of commit 8d079f9. The harness commits 8e9b870, bb79e07, 2fe3429 and cdb09be carry identical source; only scripts/ and tests/ differ.
- "a334cec" adds the 64 MiB commit budget in store.py (commit 190d8e7). It was used only for store builds started after it arrived.
- "pre" = b4f6b5b (8d079f9's parent line plus the harness scripts), before the cliff fix.

## Verdict in five lines

1. **1M builds and serves, and every correctness check holds at 1M.**
   - v2 1M region: independent = stored = compute_links, spot checks 500/500 inside and 0/500 outside.
   - Briefs are identical walker vs tiles on 30/30 v2 questions, 40/40 named SE and 40/40 named OA, and with vs without vectors.
   - Store counts equal the JSONL counts on every SE count.
2. **Tiles serve named questions fast on real data**: SE p50 18-24 ms, OA p50 3.5 ms warm. **On v2 at 1M they do not**: warm p50 529 ms, p95 5.1 s. A hub question reads 1,536 tiles in 21.7 s, or 67.5 s with vectors. The cause is v2's 32 people and 8 projects, whose degree grows with scale (max 95,354), plus about 55 ms per tile load.
3. **One SE question took 170 s.** Two ordinary words named people, which turned the question into a three-anchor join; a hub's search then thrashed the tile cache. The scratch fix B (exact) brings it to 9.6 s with byte-identical briefs. The walker answers the same question in under 150 ms in memory. Details below.
4. **`find` does not survive 1M.**
   - p50 per call: 21.7 s on v2 (13.2 s hybrid, with vectors), 53 s on OA, 80 s on SE (1.25 s at 100k). The first call takes 134-266 s and +1-10 GB.
   - The walker holds 7.8 GB on v2 and 19-20 GB on SE and OA.
   - The plan predicted about 5-6 s per call and about 3 GB.
5. **Vectors at 1M work.**
   - 927,557 distinct texts embedded at 402 texts/s on 10 workers.
   - Store with vectors: 11.4 GB, written in 1,302 s under the 64 MiB commit budget, with no commit error.
   - **The region.write single transaction did not finish at 1,195,010 members.** No error was raised, but it stayed CPU-bound inside `Connection.commit` (details under "region.write").

## Scaling table (all measured on the VM; plan = the prediction made before the run)

v2 world, crew scope, budget 256 MB, no vectors unless noted. Runs and commits:
- s2.5 and s25 builds: 8e9b870. Their walker and compare were rerun on cdb09be (the find fix in the harness only).
- s256 (1M): world and store on 8e9b870. Region, tiles, tilesj, serve, walker and compare on 8e9b870, with the run driver at bb79e07.
- All of these are 8d079f9-src.
- Vectors at 1M: a334cec.

| measured | 10k (s2.5) | 100k (s25) | 1M (s256) | plan at 1M |
|---|---|---|---|---|
| nodes / links | 9,813 / 36,459 | 97,765 / 364,621 | 1,000,744 / 3,732,646 | |
| region members | 9,213 | 91,788 | 939,558 | |
| generate world | 0.32 s | 17.6 s | 2,474 s (41 min) | 17-24 min |
| store write, no vectors | 2.5 s | 28 s | 291 s (nodes 90, links 194) | about 2 min |
| region compute / write | 0.55 / 0.37 s | 7.2 / 5.3 s | 84 / 136 s (tiles_region, chunked) | 1.5-2 min |
| store on disk, no vectors | 10.4 MB | 71 MB | 206 MB | 0.12 GB |
| tiles build (from store) | 10.1 s, 5.5 MB, 74 tiles | 119 s, 44 MB, 422 tiles | 936 s, 457 MB, 4,196 tiles (526 hub tiles), peak 3.9 GB | |
| tiles build (from JSONL) | 9.4 s | 111 s | 1,100 s, peak 1.1 GB | |
| tile map / open | 0.85 MB / 0.04 s | 9 MB / 0.44 s | 94 MB / 9.5 s | |
| max degree / hubs (cap 64) | 917 / 38 | 9,411 / 38 | 95,354 / 38 | |
| tile serve warm p50 / p95 / max | 1.4 / 3.6 / 44 ms | 3.1 / 8.2 / 970 ms | 529 ms / 5.1 s / 21.7 s | |
| tiles read by the hub question (d30) | 17 | 151 | 1,536 | |
| tile serve RSS | 175 MB | 410 MB | 842 MB | |
| walker grant / open | 0.31 / 0.19 s | 2.0 / 1.3 s | 51 / 33 s | |
| walker first brief (briefer build) | 0.96 s | 10.2 s | 220 s, RSS 6.3 GB | about 50 s, 3 GB |
| walker warm brief p50 / p95 | 7.6 / 14 ms | 7.9 / 13 ms | 13 / 53 ms | about 0.9 / 2 s |
| walker first find | 0.59 s | 6.1 s | 134 s | 26 s, 0.7 GB |
| walker find p50 | 114 ms | 1.25 s | 21.7 s | 5-6 s |
| walker peak RSS | 200 MB | 0.9 GB | 7.8 GB | about 3 GB open |
| briefs walker = tiles | 30/30 | 30/30 | 30/30 | |
| leak sweep (planted fence canaries) | 21 leaks, 32 s | 24 leaks, 650 s, 1.8 GB | not run (estimated over 2 h) | |

The cliff fix, the same questions before (b4f6b5b) and after (8d079f9-src):
- 10k tile serve warm p50: 9.63 to 1.43 ms.
- 100k tile serve warm p50: 111.4 to 3.11 ms.
- 100k walker warm brief p50: 122.3 to 7.9 ms.

The leaks are the same two ids at both sizes: Doc:docs/search/synonyms-list-runbook.md and Ticket:HLP-1, the known fence canaries. Members are unchanged by planting.

**Real vectors** (fastembed, the pinned model; texts embedded once, then read by the store and tile builds):

| measured | 100k (cdb09be) | 1M (a334cec) | plan at 1M |
|---|---|---|---|
| texts / distinct | 173,624 / 107,176 | 1,777,688 / 927,557 | |
| embedding | 513 s, 209 texts/s, 8 workers (29.6 per worker) | 2,307 s, 402 texts/s, 10 workers (43 per worker) | 98-130 texts/s on the laptop |
| vector shards | | 1.38 GB | about 1 GB sidecar |
| store write with vectors | 79 s, 0 cache misses | 1,302 s (nodes 1,069, links 224), 0 misses of 1,777,688, peak 11.2 GB | 3 vec about 11 min |
| store on disk | 1,442 MB (vs 71 MB without) | 11.4 GB (vs 206 MB without) | 1 vec about 4.4 GB, 3 vec about 12 GB |
| tiles with vectors | 144 s, 435 MB, 61,132 vectors | 1,451 s, 4.46 GB, 625,927 vectors, peak 6.8 GB | |
| tile serve warm p50 / p95 / max | 81 ms / 701 ms / 6.0 s | 405 ms / 2.6 s / 67.5 s | |
| briefs with vectors = without | 30/30 | 30/30 (and = walker 30/30) | |
| region digest with = without vectors | | equal (89ed685e...) | |

**Real data at 1M** (8d079f9-src; tilesj on b4f6b5b, whose tile build code is the same):

| measured | Stack Exchange | OpenAlex (about 786k works fetched) |
|---|---|---|
| nodes / links | 1,321,489 / 4,571,707 | 1,037,406 / 6,867,854 (779,683 papers) |
| region members | 1,195,010 | 844,545 |
| store write | 845 s (nodes 296, links 527), peak 9.1 GB | 1,031 s (nodes 183, links 835), peak 7.7 GB |
| region compute / write | 89 / 193 s (chunked) | 123 / 136 s (chunked) |
| store on disk | 997 MB | 857 MB |
| tiles (from JSONL) | 1,524 s, 1.37 GB, 9,750 tiles (5,100 hub tiles), peak 1.2 GB | 1,486 s, 1.13 GB, 7,742 tiles (4,459 hub tiles) |
| max degree / hub cap / hubs | 210,609 / 64 / 4,779 | 282,631 / 79 / 4,146 |
| tile map / open | 135 MB / 6.5 s | 98 MB / 4.8 s |
| tile serve, named, warm p50 / max | 24 ms / 43 ms (30) | 3.5 ms / 5.9 ms (30) |
| tile serve, hub questions, warm p50 / max | 2.1 s / 3.7 s, 35-52 tiles (10) | 13 ms / 13 ms, 1 tile (10) |
| tile serve, loose, worst | 154-170 s (one question, see diagnosis) | 0.6 ms (no anchor, nothing to search without a model) |
| walker grant / open / first brief | 58 / 32 / 146 s | 38 / 22 / 140 s |
| walker warm brief p50 / p95 / max | 8.1 / 21 / 148 ms | 10 ms / 53 s / 120 s (the 5 loose ones fall back to search) |
| walker first find / find p50 / title find p50 | 202 s / 80 s / 77 s | 54 s / 53 s / 81 s |
| walker RSS | 20.5 GB | 19.1 GB |
| briefs walker = tiles | 40/40 named, 5/5 loose | 40/40 named; loose 0/5 (tiles have no search fallback without a model) |

## Slow hub question: diagnosis

Question `loose:Question:academia/29880` on SE (1,195,010 region members), served from tiles, engine src = 8d079f9 (run at cdb09be, source identical). The text is the harness's loose template, "Anything about <three words of a title>?" (text stays in questions.json on the VM, not here).

Measured again tonight, same VM, same tiles, budget 256 MB: cold 169.7 s, warm 169.5 s, 1,208 tiles touched, 6,616 tile loads, 1,487 MB read, 14,038 evictions over the run.

### 1. Exact code path

1. `brief.plan` (src/edgewise/brief.py:129). The title loop at brief.py:152-160 calls `title_candidates` (brief.py:118) -> `TitleIndex.candidates` (title_index.py:118), which returns every region title the question writes out at word edges. Three one-word titles match, each unique in the region:
   - "anything" -> `Person:a12306371` (an SE user whose display name is that word; 850 region titles contain the word)
   - "default" -> `Person:a2261786` (same; 2,472 titles contain the word)
   - "rejection" -> `Tag:academia/rejection` (329 titles contain the word)
   A unique title hit becomes an anchor; nothing in the planner asks whether a one-word name is also an ordinary word. So "Anything" and "default" resolve to people.
2. `build` dispatches on the anchor count (brief.py:293-299): three anchors -> `_many` (brief.py:496) -> `connect.join` (connect.py:580).
3. `connect.join` sets `limit = g.ceiling + 2 * max(g.h[a] for a in anchors)` (connect.py:591), then runs three full bounded Dijkstra searches, `reach` (connect.py:534), one per anchor, and intersects the settled sets.
   - Region: hub cap 64 (= `hub_min`, because the 99.5% degree quantile is below 64), 4,779 hubs, ceiling 13,644.
   - Anchors: Person a12306371 degree 11, toll h 896; Tag academia/rejection degree 293, a hub, h 2,050; Person a2261786 degree 30, h 1,239.
   - The hub's toll sets the bound for all three searches: limit = 13,644 + 2 x 2,050 = 17,744.
   - `reach` skips expanding a hub except the start node (`if u != s and ... hub[u]`, connect.py:651), so the search that starts at the hub expands all 293 of its neighbours and runs out to the widened limit.
4. Every expansion reads `adj[u]` = `TileAdj.__getitem__` (tiles.py:762) -> `TileCache.rows` (tiles.py:655) -> `_get` (tiles.py:624). A tile not in the cache is reopened (`_open`, which also adds its bytes to `bytes_read`), and its rows are REBUILT by a full Cypher `MATCH (a)-[r]->(b)` over the tile (`_rows`, tiles.py:668). The rows then add `ENTRY_BYTES` (360) per entry to the tile's estimate and `_fit` (tiles.py:641) evicts least-recently-used tiles to stay under 256 MB.

Measured per search (diag.py, same src, cold, one search at a time):

| search from | settled | tiles | loads | MB read | s | evictions |
|---|---|---|---|---|---|---|
| Person a12306371 (deg 11) | 497 | 125 | 125 | 28 | 2.1 | 0 |
| Tag academia/rejection (deg 293, hub) | 14,670 | 940 | 6,134 | 1,379 | 143.2 | 6,113 |
| Person a2261786 (deg 30) | 1,318 | 288 | not recorded | 359 | 8.9 | not recorded |

The cache thrash is in the hub search: Dijkstra pops nodes in cost order, which jumps between tiles, so the 940 tiles it needs cycle through a 256 MB budget that holds far fewer of them once their rows are built; each tile is loaded 6.5 times on average and its rows rebuilt by Cypher each time.

### 2. Supernode or name resolution?

Both, in sequence:
- Name resolution is the trigger. Two ordinary words name people, so a question that names one Tag becomes a three-item join. Measured on the same tiles (baseline src, in memory only): the Tag as the only anchor briefs in 5.8 ms cold, 1 tile; with "Anything" added (two anchors, Person + Tag) it takes 4.9 s, 236 tiles, 287 loads, and the brief reads "a12306371 (Person: anything) and academia/rejection (Tag: rejection): no meaningful link in this region ...", so the false anchor is also visible to the reader, not only slow.
- The supernode is the cost. The Tag is a hub (degree 293 against a cap of 64). Its toll widens the bound of all three searches (limit 17,744 against a ceiling of 13,644), and the search that starts at it expands all 293 neighbours. That one search is 143 of the 170 s and 6,134 of the 6,616 loads.
- The tile cache turns the wide search into a thrash (rows rebuilt on every reload).
- Control, measured: the walker answers the same 45 SE questions from its in-memory graph with the same briefs (walker = tiles on 40/40 named and 5/5 loose digests) and its slowest brief is 148 ms (p50 8.1 ms, p95 21 ms; 1M SE walker phase, cdb09be, 8d079f9-src). The same three searches over 16,485 settled nodes are cheap in memory. So most of the 170 s is tile I/O and row rebuilding, not the size of the search: the search size is the multiplier, the tile cache is where the time goes.

Scope of the problem in the 45 SE questions: 43 have one anchor, 1 has two, this one has three. Of the 5 loose questions, 4 get `Person:a12306371` ("Anything") as an anchor; one-word Person names are 6 of the 48 anchors over all 45 questions, all 6 in loose questions (the other one-word anchors are 3 Tags, all real). The word "Anything" comes from the harness's loose template, but any real question that starts with "Anything" does the same on SE.

### 3. Candidate fixes

- **B (exact, tried below): join searches only as far as it must.** Run the smallest-degree anchor first; each later search stops once it has settled every node all earlier searches share (`reach(..., until=common)`), and `join` returns None as soon as the shared set is empty. A meeting node must be settled by every search, and a settled node's cost and step back never change, so the meeting node, the three chains and the brief are identical. connect.py only, 57-line diff below.
- **A (behaviour change, not tried): a one-word name of a Person names its item only when it is not also an ordinary word of the region.** For example: a one-word Person title anchors only when it is quoted, written with the name's own capitals away from the start of the sentence, or its word appears in fewer than K region titles (here "anything" is in 850 titles and "default" in 2,472; but `Tag:diy/electrical`, a real named Tag, is in 2,113, so the rule has to be limited to Person names, not all one-word titles). This removes the false anchors at the source and changes which briefs come back, so it needs the bench and Mani's call.
- **C (cache): stop the thrash; the largest lever by the control above.** Keep built rows for a tile across a reload (or size the budget in rows, not estimated bytes), or give a single question a tile cap and answer "too broad, name one more thing" past it. Mechanical, but in tiles.py and it changes memory use.

### 4. Fix B measured in a scratch copy (VM only, not committed)

Scratch src = the 8d079f9 source plus the diff below. Same VM, same SE tiles, budget 256 MB, all 45 questions cold then warm, baseline (8d079f9 source) and patch run back to back while the two 1M walkers and the v2 1M tiles build were running (so absolute times carry that load equally).
- connect and brief tests on the scratch src: 35 passed.

| | baseline | fix B |
|---|---|---|
| slow question, cold | 169,661 ms, 1,208 tiles, 6,616 loads, 1,487 MB | 9,603 ms, 411 tiles, 483 loads, 109 MB |
| slow question, warm | 169,463 ms | 9,585 ms |
| named (title) questions, cold p50 / p95 / max (n=30) | 17.8 / 28.2 / 36.2 ms | 17.5 / 27.7 / 33.3 ms |
| named (title) questions, warm p50 / p95 / max | 24.2 / 38.8 / 42.9 ms | 21.7 / 32.8 / 157.5 ms |
| hub questions, cold p50 / max (n=10) | 1,744 / 2,461 ms | 1,762 / 2,469 ms |
| all 45, cold p50 / total | 19.4 ms / 188.4 s | 19.0 ms / 28.2 s |
| brief digests equal to baseline | | 45/45 cold, 45/45 warm |
| cache evictions over the run | 14,038 | 1,772 |

The one warm named outlier under the patch (157.5 ms) is a single question on a loaded machine; tiles and loads for every question other than the slow one are identical between the two runs, so the patch does no extra work there. Fix B removes 94% of the slow question's time with byte-identical briefs. The remaining 9.6 s is the two Person searches plus the hub search cut short; fix A would remove the false anchors altogether and turn this into a one-anchor brief on the Tag (5.8 ms measured above).

Proposed diff (connect.py, scratch only):

```diff
--- a/src/edgewise/connect.py
+++ b/src/edgewise/connect.py
@@ -539,9 +539,11 @@
     types: frozenset[str] | None = None,
     *,
     history: bool = False,
+    until: set[int] | None = None,
 ) -> tuple[dict[int, int], dict[int, Step | None]]:
     """Every node within ``limit`` of ``s`` (at most ``max_hops`` links), with its cost and its step back.
-    Under a mask, a masked ``s`` reaches nothing and no masked member is reached."""
+    Under a mask, a masked ``s`` reaches nothing and no masked member is reached. With ``until``, the
+    search stops once every node of ``until`` is settled: their costs and steps are final by then."""
     if history:
         g = g.for_history()
     if g.alive is not None and not g.alive[s]:
@@ -553,6 +555,7 @@
     hops = {s: 0}
     done: set[int] = set()
     heap = [(0, s)]
+    left = len(until) if until is not None else -1
     while heap:
         d, u = heapq.heappop(heap)
         if u in done or d != dist[u]:
@@ -560,6 +563,10 @@
         if d > limit:
             break
         done.add(u)
+        if until is not None and u in until:
+            left -= 1
+            if left == 0:
+                break
         if p.hub_doors and hub[u] and u != s:
             continue
         if hops[u] >= max_hops:
@@ -589,10 +596,18 @@
         return None
     p = g.p
     limit = g.ceiling + 2 * max(g.h[a] for a in anchors)
-    runs = [reach(g, a, limit, p.hops, types) for a in anchors]
-    common = set(runs[0][0])
-    for r in runs[1:]:
-        common &= set(r[0])
+    # The cheapest side first (fewest links), and every later search only as far as it must: a meeting
+    # node has to be reached from every anchor, so once the earlier searches share none the answer is
+    # None, and a later search can stop once it has settled every node they share. Same answer, same
+    # chains: a settled node's cost and step back never change.
+    runs: list[tuple[dict[int, int], dict[int, Step | None]]] = [({}, {})] * len(anchors)
+    common: set[int] | None = None
+    for k in sorted(range(len(anchors)), key=lambda k: (g.degree[anchors[k]], k)):
+        runs[k] = reach(g, anchors[k], limit, p.hops, types, until=common)
+        common = set(runs[k][0]) if common is None else common & set(runs[k][0])
+        if not common:
+            return None
+    assert common is not None
     best, bx = INF, -1
     for x in sorted(common):
         if p.hub_doors and g.hub[x] and x not in anchors:
```

## Supernodes (measured)

**Method** (`check_1m.py` phase `hubs`):
- Degrees are counted twice: in the store from links.jsonl, and in the region from the walker's RegionGraph.
- Two groups of 20 anchors: the 20 highest-degree region members with a title, and 20 titled members at the median degree.
- For each anchor:
  - a fresh `find` on its title line;
  - the brief "What is <name> connected to?";
  - `connect.connect` to 5 random members (p50 and p95 of 5);
  - the brief "How is <name> connected to <other>?" for those 5.
- SE runs on cdb09be and OA on 2fe3429, both 8d079f9-src. The v2 numbers come from the serve and tiles phases above.

### Degree distribution

| | Stack Exchange | OpenAlex | v2 1M |
|---|---|---|---|
| store degree max / p50 / p99 / p999 | 210,609 / 3 / 23 / 261 | 282,631 / 7 / 61 / 238 | 95,354 (max) |
| region degree max / p50 / p99 / p999 | 210,609 / 4 / 23 / 262 | 282,631 / 6 / 55 / 216 | |
| top 5 (store) | Project:softwareengineering 210,609; Project:unix 161,881; Project:security 150,374; Project:academia 145,995; Project:diy 143,183 | Project:AI 282,631; Project:VISION 272,689; Project:INFOSYS 235,488; Project:NETWORKS 160,614; Project:THEORY 65,029 | 32 Person and 8 Project nodes (fixed counts at every scale) |
| hub cap / hubs | 64 (hub_min; the 99.5% quantile is lower) / 4,779 | 79 / 4,146 | 64 / 38 |
| hubs by label | Person 2,016, Project 8, Question 95, Tag 2,660 | Paper 2,515, Person 205, Project 10, Topic 201, Venue 1,215 | |
| busiest 20 by label | Project 8, Tag 10, Person 2 | Project 10, Topic 8, Venue 2 | |

- Project:VISION is in OA's store top 5 but not in the region's: the crew scope leaves it out.

### Latency, busiest 20 vs median 20

| | SE busiest | SE median (degree 4) | OA busiest | OA median (degree 6) |
|---|---|---|---|---|
| brief "what is X connected to", p50 / max | 22 ms / 74.7 s | 9.2 ms / 78.2 s | 21 ms / 34 ms | 9.8 / 15.6 ms |
| connect to a random member, p50 of the per-anchor p50s | 134 ms | 0.17 ms | 322 ms | 0.87 ms |
| connect, worst per-anchor p95 | 4.3 s (Project:softwareengineering) | 4.7 ms | 5.8 s (Project:INFOSYS) | 11 ms |
| "how is X connected to Y" brief, p50 / worst p95 | 116 ms / 3.8 s | 8.3 / 8.8 ms | 337 ms / 20.0 s (Project:GRAPHICS) | 9.3 / 11.1 ms |
| connect outcome over 100 tries | none 93, weak 2, linked 5 | none 100 | none 39, weak 27, linked 34 | none 100 |
| hub in the middle of a returned chain | 0 | 0 | 0 | 0 |
| find on the anchor's title: p50, anchor found | 73.6 s, 4/20 | 74.6 s, 20/20 | 52.1 s, 2/20 | 53.6 s, 20/20 |

What this says:
- **Briefs that name a hub stay flat:** about 20 ms at degree 280k vs 10 ms at degree 4-6, because the hub doors keep the walk from expanding a hub.
- **Connect does not stay flat.** Its p50 is 130-320 ms from a hub vs 0.2-0.9 ms from a median node, about 400-800x. The worst p95 is 4-6 s, and the worst "how is X connected to Y" brief from a hub is 20 s on OA. The search from a hub start node expands every neighbour (connect.py:651 skips only hubs other than the start).
- **Hub doors work as designed.** No returned chain has a hub in its middle, and 19 of the 200 connects on each dataset named a shared hub instead.
- **The 74-78 s briefs are not a supernode effect.** For 7 SE Tags/Persons and 1 Question, the harness asked with the item's gist line, not its title. The planner found no title, so the walker fell back to search, and search costs a `find` (about 74 s at 1M). Those briefs did not name the item (brief_named 13/20 busiest, 19/20 median).
- **`find` is O(region), not O(degree).** It costs the same 52-80 s for both groups. On a busiest node's title it rarely returns the node itself (4/20 SE, 2/20 OA), because names like "AI" or "unix" are short words that many items share.
- **Queries that blew up:**
  - v2's hub question at 1M on tiles: 21.7 s over 1,536 tiles, and 67.5 s with vector tiles. It grows linearly with the person's degree: 17, 151 and 1,536 tiles at 10k, 100k and 1M.
  - On SE tiles, 10 hub questions take 1.7-3.8 s over 33-52 tiles.
  - The SE 170 s question (see the diagnosis).
  - In memory (walker), no hub brief went over 34 ms except the search fallbacks.

## First brief through the 1M store

| measured (v2 1M, 939,558 members) | no vectors (8d079f9-src) | with vectors (a334cec) |
|---|---|---|
| store copy into the walker's home | 0.14 s (206 MB) | 40 s (11.4 GB) |
| grant / open | 51 / 33 s | 251 / 127 s |
| first brief (briefer build) | 220 s, RSS 6.3 GB | 118 s, RSS 9.1 GB |
| warm brief p50 / p95 / max | 13 / 53 / 651 ms | 8.8 / 36 / 300 ms |
| first find (builds the region index) | 134 s | 266 s |
| find p50 (keyword / hybrid) | 21.7 s | 13.2 s |
| walker peak RSS | 7.8 GB | 16.4 GB |
| briefs walker = tiles | 30/30 | 30/30 |

From a cold store, the first brief takes about 5 min without vectors and about 9 min with them. After that, briefs are fast. Every find is slow.

## region.write in one transaction at 1M

- The harness writes regions with `tiles_region.write`, which commits in chunks. That path wrote every 1M region without error (8d079f9-src and a334cec):
  - SE: 1,195,010 members in 193 s.
  - OA: 844,545 in 136 s.
  - v2: 939,558 in 136 s; with vectors, 139 s on a334cec.
- To check `region.py`, `region.write` (one transaction for every SEES link) was run on a COPY of the SE store, with a334cec source (190d8e7).
  - It reads the 1,195,010 members, then writes the region with `region.write`.
  - The process wrote 239,226,880 bytes and then sat CPU-bound at 100% inside `Connection.commit` (region.py:328 -> store.py:381 `Store.transaction` -> relate connection.py:215).
  - It did not finish. No exception was raised and RSS stayed flat at 7.9 GB.
  - Attempt 1: stopped after about 10 min (machine memory). Attempt 2: stopped after about 23 min (machine memory). Attempt 3 ran with free memory (55 GB available) under a 60 min cap: it was still inside the same commit after about 58 min and was ended by the cap.
- So there is no error to record and no member count at failure. The single-transaction path does not complete in practical time at 1.2M members, while the chunked path takes 193 s. region.py was not changed.

## Data findings (counts only)

### Stack Exchange (SE world: 1,321,489 nodes, 4,571,707 links; store built on 2fe3429, 8d079f9-src)

Every count below was run on the store AND recounted independently from the JSONL the store was built from; they agree on every line (`store_equals_jsonl` all true).

| count | value | query |
|---|---|---|
| questions | 416,923 | `MATCH (q:Question) RETURN count(q) AS n` |
| answers | 846,766 | `MATCH (a:Answer) RETURN count(a) AS n` |
| DUPLICATE_OF links | 19,503 | `MATCH (:Question)-[d:DUPLICATE_OF]->(:Question) RETURN count(d) AS n` |
| questions closed as duplicates | 18,249 | from `MATCH (a:Question)-[:DUPLICATE_OF]->(b:Question) RETURN a._id AS a, b._id AS b`, distinct `a` |
| closed into more than one question | 1,119 | same pairs |
| chain length (links followed until a question that is not a duplicate) | 1: 17,358; 2: 824; 3: 60; 4: 7 | same pairs, walked in Python (`dup_chains`) |
| chains longer than one link | 891 | same |
| cycles | 0 | same |
| answers on duplicates | 27,761 (3.28% of all answers) | `MATCH (x:Answer)-[:ANSWERS]->(q:Question)-[:DUPLICATE_OF]->(:Question) RETURN count(DISTINCT x) AS n` |
| accepted answers on duplicates (accepted flag) | 5,447 | same + `WHERE x.accepted = true` |
| accepted answers on duplicates (ACCEPTED_ANSWER link) | 5,447 | `MATCH (q:Question)-[:DUPLICATE_OF]->(:Question) MATCH (q)-[:ACCEPTED_ANSWER]->(x:Answer) RETURN count(DISTINCT x) AS n` |
| answers on canonical questions | 44,157 | `MATCH (x:Answer)-[:ANSWERS]->(q:Question)<-[:DUPLICATE_OF]-(:Question) RETURN count(DISTINCT x) AS n` |
| accepted answers on canonicals | 7,090 | same + `WHERE x.accepted = true` |
| accepted answers in all | 208,262 | `MATCH (x:Answer) WHERE x.accepted = true RETURN count(x) AS n` |

So 5,447 of 208,262 accepted answers (2.6%) sit on questions closed as duplicates, and 891 duplicates point at a question that is itself a duplicate (a reader following one link lands on another closed question).

### OpenAlex (about 786k works fetched; 779,683 papers in the store)

- Paper properties in the data: abstract, authors, citations, doi, id, published, title, venue, year. There is no retraction field.
- The raw fetch filtered `is_retracted:false` (fetch-manifest.json `filter`), and the converter drops retracted works (realdata_openalex.py:286 and :301).
- So retracted works = 0 and citations to them = 0 by construction. A real count needs a new fetch with retracted works included; the brief forbids fetching more, so it is not done.

## Other findings

1. **`find` at 1M takes 13-80 s per call** (above), and its first call builds a per-walker region index (+1 to +10 GB).
   - Stack: `walker.find -> _search -> _fuse -> _fuse_in_relate` (walker.py:659) `-> RegionIndex.run` (region_index.py:75), which runs the fused full-text statement from `query.hybrid_search` on the in-memory region index.
   - 100k to 1M is 1.25 s to 21.7 s on v2, so it grows faster than linearly.
   - Not diagnosed further. A plausible cause, NOT verified: the keyword arm is a plain OR of every word of the question, including common words, so on 1M bodies it ranks most of the index.
   - Not changed here.
2. **Walker memory at 1M:**
   - 7.8 GB on v2 without vectors and 16.4 GB with them;
   - 19-20.5 GB on SE and OA (open 5.5-6.1 GB, briefer +3.5 GB, region index +10 GB).
   - The plan expected about 3 GB open. Three walkers at once nearly exhausted 62 GB, so the OA hubs phase ran behind the v2 1M walker.
3. **v2 serve on tiles at 1M costs about 55 ms per tile load:**
   - connect 14 ms, MATCH 12 ms, and about 30 ms to build rows in Python (cProfile, question d17: 48 tiles, 2.77 s);
   - it was about 8 ms per load at 100k.
   - `_same_kind` (brief.py:430) walks rows over many tiles for questions that name a busy person or project.
   - The warm pass does not help: the 256 MB budget holds too few tiles once their rows are built, so warm = cold.
4. **Common words become anchors on real data.** SE user display names such as "Anything" and "default" are unique titles, so any question using those words gets a Person anchor (fix A above). 4 of the 5 loose SE questions anchored on "Anything", and the brief prints "Person: anything".
5. **Tiles have no search fallback without a model.** The OA loose questions (no anchor) return an empty brief from tiles (0.6 ms), while the walker searches (53-120 s). Hence walker vs tiles is 0/5 on OA loose.
6. **v2 world generation is superlinear**: 0.32 s, 17.6 s and 2,474 s for 10k, 100k and 1M (the plan said 17-24 min).
7. **Vectors grow the store about 55x at 1M** (206 MB to 11.4 GB; 20x at 100k). The tile set grows 10x (457 MB to 4.46 GB) and serve gets slower with it (the 1,536-tile question goes from 21.7 to 67.5 s).
8. **Harness bug, found and fixed (cdb09be).**
   - Calling `find` with no session reuses one walker session, whose item budget runs out, so later finds returned nothing (find_title_hits zero 30/30).
   - `fresh_find` now starts a session per call. All walker, compare and hubs numbers above were taken after the fix.
9. **OA retraction counts are 0 by construction** (fetch filter `is_retracted:false`). See Data findings.
