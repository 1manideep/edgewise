# Relate recipes: the ledger

Every call an agent makes through Edgewise leaves a receipt in Ratchet's hash chain, `<home>/audit.jsonl`.
Each line holds the hash of the line before it, so a changed, missing or reordered line breaks the chain.
The chain proves what happened. It is hard to ask questions of.

`edgewise ledger sync` mirrors the chain into a Relate graph, `<home>/ledger.rl`. The graph answers the
questions. `edgewise audit verify` checks the chain, and then checks that the graph agrees with it line by
line. It fails and names the first entry that differs.

```mermaid
flowchart LR
    chain["audit.jsonl<br/>hash chain<br/>(the proof)"] -- "edgewise ledger sync" --> graph["ledger.rl<br/>Relate graph<br/>(the questions)"]
    graph -- "edgewise audit verify<br/>entry by entry" --> chain
    store["the store the agents walked<br/>(read only)"] -- "label and project<br/>of each node" --> graph
```

## The shape

It follows Relate's tool call provenance recipe: a session, its numbered calls, and what each call touched.

```mermaid
flowchart LR
    W["(:Walk)<br/>agent, grant,<br/>question_hash"] -- "STEP {seq, ts}" --> S["(:Entry:Step)<br/>tool, items, chars,<br/>hops_left, items_left,<br/>entry_hash, prev_hash"]
    S -- RETURNED --> R["(:Ref)<br/>id, label, project"]
    E0["(:Entry)<br/>an allow or deny line"] -- NEXT --> S
    S -- NEXT --> E1["(:Entry)"]
```

| Node | What it is |
|---|---|
| `Entry` | One line of the chain: `line`, `entry_hash`, `prev_hash`, `ts`, `tool`, `decision`, `reason`, `agent`, `grant`. `NEXT` joins each line to the next. Line 0 is the genesis entry. |
| `Step` | An entry that is a walker's result. It is also an `Entry`. It adds the walk, its number in the walk, the node ids it showed, the links it showed, what it charged and the budget left. A refused call is a step with an `error` and nothing returned. |
| `Walk` | One question: the calls one agent made under one grant until it answered, or went quiet for 15 minutes. |
| `Ref` | A node an agent was shown, by id, with its label and project. The project is written at sync, read from the store. Relate runs one graph per statement, so the ledger cannot join to the store later. |
| `Project` | Every project of the store, so a project nobody touched still shows up, with 0. |

The question's text is never written anywhere. `question_hash` is the question's keyed hash: HMAC-SHA256
of the question (case folded, white space collapsed) under a key derived from the store's secret. The
same question gives the same hash on one store and a different one on any other, and nobody without
the secret can test a guess against it. A question gets it from the text a script starts it with, or
else from the goal of its first call when that is a find, as the protocol asks. Receipts written
before the hash have none, and still verify; their walks have no `question_hash`.

Relate itself refuses a duplicate or out of order entry. The constraints are in the last recipe below. An
entry is written only after its predecessor, and only if its `prev_hash` is that predecessor's hash. A step
is written only after the step before it in the same walk. A second entry with the same line, hash or
predecessor is refused, so the chain cannot fork in the graph either.

## Running them

```sh
edgewise ledger sync --store data/demo.rl     # mirror the new receipts; pass the store the agents walked
edgewise ledger touched                       # the safety query, as a table
edgewise ledger query "MATCH (w:Walk) RETURN w.agent AS agent, count(*) AS walks"
edgewise audit verify                         # the chain, then the ledger against it
```

`ledger query` opens the ledger read only, so a recipe can never change it. The ledger lives in the
home folder; `--ledger data/ledger.rl` keeps one next to the store instead.

## Recipes

### The safety query

Every node any agent was shown, by project and label. A project nobody touched shows one row with 0. Nodes
without a project, such as people, are counted under `(none)`.

```cypher
CALL {
  MATCH (p:Project)
  OPTIONAL MATCH (:Walk)-[:STEP]->(:Step)-[:RETURNED]->(f:Ref {store: p.store, project: p.key})
  RETURN p.key AS project, f.label AS label, count(DISTINCT f) AS nodes
  UNION ALL
  MATCH (:Walk)-[:STEP]->(:Step)-[:RETURNED]->(f:Ref) WHERE f.project IS NULL
  RETURN '(none)' AS project, f.label AS label, count(DISTINCT f) AS nodes
}
RETURN project, label, nodes
ORDER BY project = '(none)', project, label
```

On world v2 (seed 7), three crew agents walked under a grant whose region starts at the seven crew projects.
Product agent listed the projects and walked the help desk. The agent `dex` found an ops ticket that blocks a Leadership
ticket, walked to its decisions and commits, then asked to follow `BLOCKS` out of it. QA agent searched for
Leadership's own words, then asked to walk the Leadership project by id. Both asks were refused and are in the
ledger as steps with an error. This is what `edgewise ledger touched` printed:

<!-- touched -->
```text
project  label     nodes
HLP      Decision  1
HLP      Doc       10
HLP      Project   1
IDN      Decision  1
IDN      Project   1
LDR                0
LNT      Decision  1
LNT      Project   1
OPS      Commit    2
OPS      Decision  1
OPS      Project   1
OPS      Ticket    3
QRY      Project   1
SRH      Project   1
TLY      Decision  1
TLY      Project   1
```

`LDR` is Leadership, the private project. Its count is 0.

The 0 counts what the agents were shown, from their receipts. The grant is what makes it 0: the crew region
holds no Leadership node, and every node in the receipts is inside the region. The test checks both. As a
negative control, an agent on the open grant follows the same `BLOCKS` link, and the same query counts the
Leadership ticket it reached (`tests/test_ledger_safety.py`).

### Does every entry name the one before it?

No rows means every entry in the graph holds its predecessor's hash and the next line number.

```cypher
MATCH (a:Entry)-[:NEXT]->(b:Entry)
WHERE b.prev_hash <> a.entry_hash OR b.line <> a.line + 1
RETURN b.line AS line, b.tool AS tool
```

### One walk, step by step

What one agent did in one question, in order, and what each call showed. A refused call has an error and
returned nothing.

```cypher
MATCH (w:Walk {agent: 'dex'})-[s:STEP]->(e:Step)
RETURN s.seq AS step, e.tool AS tool, datetime.fromEpochMillis(s.ts) AS at, e.error AS error,
       COLLECT { MATCH (e)-[:RETURNED]->(f:Ref) RETURN f.id ORDER BY f.id } AS returned
ORDER BY step
```

### Who was shown a node

Every agent, walk and call that showed one node.

```cypher
MATCH (w:Walk)-[s:STEP]->(e:Step)-[:RETURNED]->(:Ref {id: 'Ticket:OPS-205'})
RETURN w.agent AS agent, w.id AS walk, s.seq AS step, e.tool AS tool
ORDER BY walk, step
```

### What each agent was shown, by label

```cypher
MATCH (w:Walk)-[:STEP]->(:Step)-[:RETURNED]->(f:Ref)
RETURN w.agent AS agent, f.label AS label, count(DISTINCT f) AS nodes
ORDER BY agent, label
```

### The links each agent followed

The relationship types in the links each agent was shown. `edgewise ratchet` starts from this and from the
labels above.

```cypher
MATCH (w:Walk)-[:STEP]->(e:Step)
UNWIND e.edge_type AS type
RETURN w.agent AS agent, type, count(*) AS links
ORDER BY agent, type
```

### The same question, asked again

Walks grouped by question, without the question. `edgewise ratchet` counts questions this way, and
`edgewise ratchet-measure` keeps recorded files that ask one question on the same side of its split.

```cypher
MATCH (w:Walk) WHERE w.question_hash IS NOT NULL
RETURN w.agent AS agent, w.question_hash AS question, count(*) AS walks
ORDER BY walks DESC, agent, question
```

### Every refused call

Calls Ratchet denied, and calls the walker refused.

```cypher
MATCH (e:Entry)
WHERE e.decision = 'DENY' OR e.error IS NOT NULL
RETURN e.line AS line, e.agent AS agent, e.tool AS tool, coalesce(e.error, e.reason) AS why
ORDER BY line
```

### What Relate refuses

The constraints that make Relate refuse a duplicate, a gap or a fork.

```cypher
SHOW CONSTRAINTS YIELD name, type
RETURN name, type
ORDER BY name
```
