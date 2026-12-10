# Relate recipes: ask the store with the `relate` CLI

Edgewise keeps what an owner needs to check inside the store itself: the graph, and every region as an `EwRegion` node with a `SEES` link to each of its members. So the `relate` CLI (Relate 1.5.0) answers the owner's questions with no Edgewise code running: how big the graph is, what one agent's grant reads through, and who can see a node.

Every recipe opens the committed demo store `data/demo.rl` read only, from the repository root. The output under each one is what it prints today. `tests/test_relate_recipes.py` runs every recipe on this page and compares its output with the page character for character, so the page cannot drift from the store.

## Before you start

The `relate` command is not in the `relate-db` Python package, which is the library only. It is a separate binary from Relate's official installer, which puts it in `~/.local/bin`. This line checks for it and says how to get it:

```console
$ command -v relate >/dev/null || echo "No relate CLI. Get it with: curl -sSfL https://relatedb.ai/install.sh | bash (installs to ~/.local/bin)"
$ relate --version
Relate v1.5.0
License: Apache 2.0 (binary)
$ export RELATE_TELEMETRY=0
```

The CLI sends anonymous usage metrics unless told not to; `RELATE_TELEMETRY=0` (or `DO_NOT_TRACK=1`) turns them off, and the test sets both. `--read-only` opens a frozen snapshot and writes nothing, not even a checkpoint: the test checks that `data/demo.rl` keeps the same bytes. The statements sit in single quotes, so the shell leaves `$rid` and `$id` to Relate, which binds them from `--param`.

## 1. How big is the graph

Nodes by label, leaving out Edgewise's own nodes (the regions, and the one node that records the store's id, schema and embedding model):

```sh
relate --read-only --database data/demo.rl --markdown \
  'MATCH (n) WHERE NOT n:EwRegion AND NOT n:EdgewiseMeta
   RETURN labels(n)[0] AS label, count(*) AS nodes ORDER BY label'
```

```text
| label      | nodes |
|------------|-------|
| "Commit"   | 80    |
| "Decision" | 40    |
| "Doc"      | 30    |
| "Person"   | 12    |
| "Project"  | 3     |
| "Ticket"   | 120   |
```

Links by type, leaving out the region links:

```sh
relate --read-only --database data/demo.rl --markdown \
  'MATCH ()-[r]->() WHERE NOT type(r) IN ["SEES", "STARTS_AT"]
   RETURN type(r) AS link, count(*) AS links ORDER BY link'
```

```text
| link          | links |
|---------------|-------|
| "ASSIGNED_TO" | 99    |
| "BLOCKS"      | 19    |
| "DECIDED_BY"  | 40    |
| "DECIDED_IN"  | 40    |
| "DUPLICATES"  | 8     |
| "FIXES"       | 80    |
| "IN_PROJECT"  | 150   |
| "REFERENCES"  | 38    |
| "RELATES_TO"  | 18    |
| "REPORTED_BY" | 120   |
```

## 2. The regions the store holds

One region per rule. Its id is the scope's name and the first twelve hex digits of the rule's digest, so the same rule always names the same region:

```sh
relate --read-only --database data/demo.rl --markdown \
  'MATCH (g:EwRegion) RETURN g.id AS region, g.scope AS scope, g.members AS members ORDER BY region'
```

```text
| region                      | scope          | members |
|-----------------------------|----------------|---------|
| "no-people@4d2a7bd34ef8"    | "no-people"    | 273     |
| "open@c01172340644"         | "open"         | 285     |
| "project-only@81c0f9127cc6" | "project-only" | 123     |
```

`edgewise region list` prints the same regions with the grants that use each one.

## 3. One agent's grant, and the region it reads through

A grant is a file in the owner's home, never in the store. Its `region` field names the one region every tool call of that grant reads through. `edgewise demo --world v1` gives the agent `demo-scoped` the `no-people` scope; this reads only that field (the token stays in the file) and counts, label by label, what the region holds and what it leaves out:

```sh
RID=$(jq -r .region .edgewise/grants/demo-scoped.no-people.demo-seed-7.token)
relate --read-only --database data/demo.rl --param rid="$RID" --markdown \
  'MATCH (n) WHERE NOT n:EwRegion AND NOT n:EdgewiseMeta
   OPTIONAL MATCH (g:EwRegion {id: $rid})-[:SEES]->(n)
   RETURN labels(n)[0] AS label, count(g) AS inside, count(n) - count(g) AS outside ORDER BY label'
```

```text
| label      | inside | outside |
|------------|--------|---------|
| "Commit"   | 80     | 0       |
| "Decision" | 40     | 0       |
| "Doc"      | 30     | 0       |
| "Person"   | 0      | 12      |
| "Project"  | 3      | 0       |
| "Ticket"   | 120    | 0       |
```

No person is inside, so for this agent no person exists: every tool reads through the region, and a person's id gets the same answer as an id that was never there. `edgewise grant list` shows each grant's agent, scope, status and expiry.

## 4. Who can see a node

Every region that holds the node, and its depth there (empty for a region without a start node; with one, how many steps from the nearest start):

```sh
relate --read-only --database data/demo.rl --param id=Ticket:QRY-3 --markdown \
  'MATCH (g:EwRegion)-[s:SEES]->(n {_id: $id})
   RETURN g.id AS region, g.scope AS scope, s.depth AS depth ORDER BY region'
```

```text
| region                      | scope          | depth  |
|-----------------------------|----------------|--------|
| "no-people@4d2a7bd34ef8"    | "no-people"    | <null> |
| "open@c01172340644"         | "open"         | <null> |
| "project-only@81c0f9127cc6" | "project-only" | <null> |
```

A person is seen by one region only:

```sh
relate --read-only --database data/demo.rl --param id=Person:bram --markdown \
  'MATCH (g:EwRegion)-[s:SEES]->(n {_id: $id})
   RETURN g.id AS region, g.scope AS scope, s.depth AS depth ORDER BY region'
```

```text
| region              | scope  | depth  |
|---------------------|--------|--------|
| "open@c01172340644" | "open" | <null> |
```

`edgewise who-can-see Person:bram` adds the grants that use each region and the path from a start node, and `edgewise why-not --agent demo-scoped Person:bram` names the first rule that keeps the node out ([spec section 8](specs/regions-and-protocol-v2.md#8-owner-commands-who-can-see-why-not-region-upkeep-export)).
