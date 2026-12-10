# Relate recipes: ask the store with the `relate` CLI

Edgewise keeps what an owner needs to check inside the store itself: the graph, and every region as an `EwRegion` node with a `SEES` link to each of its members. So the `relate` CLI (Relate 1.6.0, the version of `relate-db`) answers the owner's questions with no Edgewise code running: how big the graph is, what one agent's grant reads through, who can see a node, and whether a stored region is what its scope file says.

Every recipe opens world v2's store `data/demo-v2.rl` read only, from the repository root. `edgewise demo` builds it on first use, or `edgewise demo --download` fetches it; it is git-ignored. The output under each recipe is what it prints today on a store that holds six regions (section 2). `edgewise demo` stores the region of each scope file in `scopes/v2` the first time it runs, so your store may hold more regions, and then sections 2, 4 and 5 show more rows. `tests/test_relate_recipes.py` runs every recipe on this page and compares its output with the page character for character, so the page cannot drift from the store; it skips when `data/demo-v2.rl` is not there.

## Before you start

The `relate` command is not in the `relate-db` Python package, which is the library only. It is a separate binary from Relate's official installer, which puts it in `~/.local/bin`. This line checks for it and says how to get it:

```console
$ command -v relate >/dev/null || echo "No relate CLI. Get it with: curl -sSfL https://relatedb.ai/install.sh | bash (installs to ~/.local/bin)"
$ relate --version
Relate v1.6.0
License: Apache 2.0 (binary)
$ export RELATE_TELEMETRY=0
```

The CLI sends anonymous usage metrics unless told not to; `RELATE_TELEMETRY=0` (or `DO_NOT_TRACK=1`) turns them off, and the test sets both. `--read-only` opens a frozen snapshot and writes nothing, not even a checkpoint: the test checks that `data/demo-v2.rl` keeps the same bytes. The statements sit in single quotes, so the shell leaves `$rid` and `$id` to Relate, which binds them from `--param`.

## 1. How big is the graph

Nodes by label, leaving out Edgewise's own nodes (the regions, and the one node that records the store's id, schema and embedding model). They add up to 3,949:

```sh
relate --read-only --database data/demo-v2.rl --markdown \
  'MATCH (n) WHERE NOT n:EwRegion AND NOT n:EdgewiseMeta
   RETURN labels(n)[0] AS label, count(*) AS nodes ORDER BY label'
```

```text
| label      | nodes |
|------------|-------|
| "Commit"   | 1265  |
| "Decision" | 494   |
| "Doc"      | 350   |
| "Person"   | 32    |
| "Project"  | 8     |
| "Ticket"   | 1800  |
```

Links by type, leaving out the region links:

```sh
relate --read-only --database data/demo-v2.rl --markdown \
  'MATCH ()-[r]->() WHERE NOT type(r) IN ["SEES", "STARTS_AT", "WITHHOLDS"]
   RETURN type(r) AS link, count(*) AS links ORDER BY link'
```

```text
| link          | links |
|---------------|-------|
| "ASSIGNED_TO" | 1524  |
| "AUTHORED_BY" | 1615  |
| "BLOCKS"      | 1289  |
| "CITES"       | 259   |
| "DECIDED_BY"  | 494   |
| "DECIDED_IN"  | 494   |
| "DUPLICATES"  | 86    |
| "FIXES"       | 1534  |
| "IN_PROJECT"  | 2150  |
| "MEMBER_OF"   | 58    |
| "REFERENCES"  | 1236  |
| "RELATES_TO"  | 917   |
| "REPORTED_BY" | 1800  |
| "REVIEWED_BY" | 1073  |
| "SUPERSEDES"  | 89    |
```

## 2. The regions the store holds

One region per rule. The rule is what a region holds: its start nodes, how many steps from them, the links a step may follow and the labels it may land on. Its SHA-256 digest names the region: a region's id is the name of the scope it was first stored under, then `@` and the digest's first twelve hex digits. These recipes name a region by those twelve digits, so the same rule always reads the same:

```sh
relate --read-only --database data/demo-v2.rl --markdown \
  'MATCH (g:EwRegion)
   RETURN substring(g.rule_digest, 0, 12) AS rule, size(g.start) AS starts, g.depth AS depth, g.members AS members
   ORDER BY rule'
```

```text
| rule           | starts | depth  | members |
|----------------|--------|--------|---------|
| "5f7e86b2d480" | 3      | 3      | 1055    |
| "69a2cf697008" | 1      | 1      | 46      |
| "7a1b4d3bd36e" | 7      | 3      | 3677    |
| "acab39e6a02f" | 7      | 12     | 3708    |
| "af1dd51c2eda" | 2      | 2      | 832     |
| "b76e7a643162" | <null> | <null> | 3949    |
```

The open region, `b76e7a643162`, has no start node: it holds every item of its labels. The crew region, `acab39e6a02f`, walks up to 12 steps from its 7 start nodes, the seven projects. Section 5 finds each region's scope file by its rule. `edgewise region list --store data/demo-v2.rl` prints the same regions by id, with the grants that use each one.

## 3. One agent's grant, and the region it reads through

A grant is a file in the owner's home, never in the store. Its `region` field names the one region every tool call of that grant reads through. `edgewise demo` gives the agent `demo-scoped` the `v2-crew` scope (`bench/v2/scope-crew.toml`); this reads only that field (the token stays in the file) and counts, label by label, what the region holds and what it leaves out:

```sh
RID=$(jq -r .region .edgewise/grants/demo-scoped.v2-crew.world-v2-seed-7-scale-1.token)
relate --read-only --database data/demo-v2.rl --param rid="$RID" --markdown \
  'MATCH (n) WHERE NOT n:EwRegion AND NOT n:EdgewiseMeta
   OPTIONAL MATCH (g:EwRegion {id: $rid})-[:SEES]->(n)
   RETURN labels(n)[0] AS label, count(g) AS inside, count(n) - count(g) AS outside ORDER BY label'
```

```text
| label      | inside | outside |
|------------|--------|---------|
| "Commit"   | 1225   | 40      |
| "Decision" | 450    | 44      |
| "Doc"      | 315    | 35      |
| "Person"   | 31     | 1       |
| "Project"  | 7      | 1       |
| "Ticket"   | 1680   | 120     |
```

241 items are outside. 240 of them are what the scope's exclude reaches from `Project:LDR`, the owner's private Leadership project: the project, its tickets and docs, the decisions made in its tickets and the commits that fix them. The last one is `Person:maren`, and none of the items she is linked to is in the region. For this agent those items do not exist: every tool reads through the region, and their ids get the same answer as an id that was never there. `edgewise grant list` shows each grant's agent, scope, status and expiry.

## 4. Who can see a node

Every region that holds the node, by its rule, and its depth there (empty for a region without a start node; with one, how many steps from the nearest start). A ticket in Exports:

```sh
relate --read-only --database data/demo-v2.rl --param id=Ticket:QRY-49 --markdown \
  'MATCH (g:EwRegion)-[s:SEES]->(n {_id: $id})
   RETURN substring(g.rule_digest, 0, 12) AS rule, s.depth AS depth ORDER BY rule'
```

```text
| rule           | depth  |
|----------------|--------|
| "7a1b4d3bd36e" | 1      |
| "acab39e6a02f" | 1      |
| "af1dd51c2eda" | 1      |
| "b76e7a643162" | <null> |
```

`Ticket:LDR-13` in Leadership blocks it, and only the open region, `b76e7a643162`, sees it:

```sh
relate --read-only --database data/demo-v2.rl --param id=Ticket:LDR-13 --markdown \
  'MATCH (g:EwRegion)-[s:SEES]->(n {_id: $id})
   RETURN substring(g.rule_digest, 0, 12) AS rule, s.depth AS depth ORDER BY rule'
```

```text
| rule           | depth  |
|----------------|--------|
| "b76e7a643162" | <null> |
```

`edgewise who-can-see --store data/demo-v2.rl Ticket:LDR-13` adds the grants that use each region and the path from a start node, and `edgewise why-not --store data/demo-v2.rl --agent demo-scoped Ticket:LDR-13` names the first rule that keeps the node out ([spec section 8](specs/regions-and-protocol-v2.md#8-owner-commands-who-can-see-why-not-region-upkeep-export)).

## 5. Recompute a region from its scope file

Sections 2 to 4 read the regions Edgewise stored. This one checks them. One Cypher statement works a region out again from its scope file and compares it with the region's `SEES` links. `python -m edgewise.region_recompute <scope file>` writes the statement: a short module that reads the TOML and shares no code with the region builder. The statement does four things:

- **Fences.** It collects every item an `EwFence` keeps out. A fenced item is never a member and never a step. This store has no fence.
- **The exclude.** It walks from the exclude's start nodes along the exclude's own link types, in their directions, through any label. The region never enters what this reaches.
- **The region.** It walks from the scope's start nodes, at most `depth` steps. Each step follows an allowed link type in an allowed direction and lands on an allowed label, never on a fenced or excluded item. A scope with no `[region]` holds every item of its labels.
- **The diff.** It finds the stored region by the rule's digest, not by its id, and counts both sides: `not_in_sees` is what the rule reaches that the region does not link, and `only_in_sees` is what the region links that the rule does not reach.

The statement for `scopes/v2/qa.toml`, as the module prints it, runs as is:

```sh
relate --read-only --database data/demo-v2.rl --markdown '// Fenced items: never a member, never a step.
OPTIONAL MATCH (f:EwFence)
OPTIONAL MATCH (f)-[:FENCES]->(w)
UNWIND [w._id] + coalesce(f.absent, []) AS id
WITH collect(DISTINCT id) AS fenced
// The exclude, 2 steps from Project:LDR: the region never enters it.
OPTIONAL MATCH (s:Project) WHERE s._id IN ["Project:LDR"]
OPTIONAL MATCH (s) ((a)<-[r:DECIDED_IN|FIXES|IN_PROJECT]-(b)){0,2} (n)
WITH fenced, collect(DISTINCT n._id) AS excluded
// The region, 2 steps from Project:LNT, Project:QRY.
OPTIONAL MATCH (s:Project) WHERE s._id IN ["Project:LNT", "Project:QRY"]
  AND NOT s._id IN fenced
  AND NOT s._id IN excluded
OPTIONAL MATCH (s) ((a)-[r:DUPLICATES|FIXES|IN_PROJECT]-(b)
  WHERE (type(r) = "DUPLICATES" OR (type(r) IN ["FIXES", "IN_PROJECT"] AND endNode(r) = a))
  AND b:Commit|Project|Ticket
  AND NOT b._id IN fenced
  AND NOT b._id IN excluded){0,2} (n)
WITH collect(DISTINCT n._id) AS recomputed
// The stored region with this rule, and the diff with its SEES links.
OPTIONAL MATCH (g:EwRegion {rule_digest: "af1dd51c2edad3cb2bbf5f9910b04a4a1e26211bd10f5d3db9eaa767cb99c67d"})
CALL (g) { MATCH (g)-[:SEES]->(m) RETURN collect(m._id) AS sees }
RETURN substring(g.rule_digest, 0, 12) AS rule, size(recomputed) AS recomputed, size(sees) AS sees,
       size([i IN recomputed WHERE NOT i IN sees]) AS not_in_sees,
       size([i IN sees WHERE NOT i IN recomputed]) AS only_in_sees
ORDER BY rule'
```

```text
| rule           | recomputed | sees | not_in_sees | only_in_sees |
|----------------|------------|------|-------------|--------------|
| "af1dd51c2eda" | 832        | 832  | 0           | 0            |
```

The rule reaches 832 items, the region links 832, and no item is on one side only. As `qa.toml` says, a step follows `DUPLICATES` either way, and `IN_PROJECT` and `FIXES` only against the arrow: from a project to its tickets, from a ticket to the commits that fix it. The stored region's rule is `af1dd51c2eda`, the digest the statement matched. One more file in `scopes/v2` has the same rule under another name, so it finds the same region; the loop below leaves it out.

Each world v2 rule at once, one scope file for each, with the CLI's time for each, store opening included. Run it where Edgewise is installed (after `source .venv/bin/activate`), so `python -m edgewise.region_recompute` works:

```sh
TIMEFORMAT='%1R s'
echo "scope file                           rule,recomputed,sees,not_in_sees,only_in_sees   time"
for scope in scopes/v2/{billing,claude,contractor,product,qa}.toml src/edgewise/runner/scope-*.toml; do
  statement=$(python -m edgewise.region_recompute "$scope")
  time printf '%-36s %-47s ' "$scope" "$(relate --read-only --database data/demo-v2.rl --csv --noheader "$statement")"
done 2>&1
```

```text
scope file                           rule,recomputed,sees,not_in_sees,only_in_sees   time
scopes/v2/billing.toml               ,254,0,254,0                                    1.9 s
scopes/v2/claude.toml                7a1b4d3bd36e,3677,3677,0,0                      1.6 s
scopes/v2/contractor.toml            69a2cf697008,46,46,0,0                          1.2 s
scopes/v2/product.toml               5f7e86b2d480,1055,1055,0,0                      1.2 s
scopes/v2/qa.toml                    af1dd51c2eda,832,832,0,0                        1.3 s
src/edgewise/runner/scope-crew.toml  acab39e6a02f,3708,3708,0,0                      2.3 s
src/edgewise/runner/scope-open.toml  b76e7a643162,3949,3949,0,0                      1.4 s
```

Each of the six regions is found from a scope file in this checkout and has 0 differences each way. `contractor.toml` and `product.toml` find regions stored under the names their rules had before, since a region keeps the id it was first stored under. The two runner files are the same as `bench/v2/scope-crew.toml` and `bench/v2/scope-open.toml`. `billing.toml` has no region in this store, so its rule column is empty and its `SEES` count is 0: the statement never pairs a rule with a region built from another one.

Most of each time is the CLI opening the 119 MB store: `relate --read-only --database data/demo-v2.rl 'RETURN 1'` alone took 1.0 to 1.1 s on the same machine. With `--jsonl --timings` the CLI reports the statement's own time: 35 ms for qa, 139 ms for claude and 783 ms for the crew region, the slowest. The times vary with the machine and its load, and the test does not compare them.

A quantified path pattern lists every trail, which is quick for a few steps. The crew region walks up to 12 steps along 15 link types, each either way. Written as a pattern, its statement had not finished after 300 s. So for a walk of more than three steps the module writes one `CALL` per step instead, each keeping only the items not reached before. Both forms give the same set; `tests/test_region_recompute.py` runs each region both ways where the pattern can finish. A scope with a `[region.select]` is refused, since its members come from the owner's rules, not from a walk.
