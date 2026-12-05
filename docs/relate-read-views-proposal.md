# Read views for Relate: a design proposal

A proposal for Relate issue #860 ("Feature requests - basic RBAC for read/write controls"). It asks for something smaller than RBAC: a **named read view**, stored in the `.rl` file, that a process applies to every read it serves. It names the files and functions where we think each part would go, at the commit we read, and the tests we would want before trusting it.

We read Relate's `main` at [`787c69e`](https://github.com/relatedb/relate/commit/787c69e99e4f323b7abe79de79ccd066aa63cd54) (Dec 5 2026). Every path and line range below is at that commit. The repro and the measurements use relate-db 1.5.0. We could not build or run `main`, so every statement about `main` comes from reading its code and ADRs. Where we were unsure, we say so.

**Contents**

1. [The problem](#1-the-problem)
2. [The design: named read views](#2-the-design-named-read-views)
3. [Where it would go in Relate's code](#3-where-it-would-go-in-relates-code)
4. [Tests a maintainer would want](#4-tests-a-maintainer-would-want)
5. [What Edgewise does today, outside the engine](#5-what-edgewise-does-today-outside-the-engine)
6. [Open questions for the maintainers](#6-open-questions-for-the-maintainers)

---

## 1. The problem

Several agents often share one store. A QA agent should read two projects and the commits that fix them. A planning agent should read every project except the owner's private one. Today each agent gets the same server, because the only things a server can be told are how it may be used, not what it may see:

```bash
# Agent A and agent B are each spawned like this (relate-db 1.5.0):
relate serve --database work.rl --mcp stdio --read-only --safe
```

- `get_schema` describes every label, relationship type and property in the store.
- `read_cypher` can match any node. Nothing narrows a `MATCH`, a count, a search or a path.
- `--auth USER:PASSWORD` takes one user, and the MCP stdio transport skips auth by design, because the host spawned the process.
- There is no per-process, per-client or per-session read scope.

The flags that exist do their jobs well, and this proposal keeps all of them as they are. `--read-only` opens the store without a writer lease and the MCP surface stops listing `write_cypher`. `--safe` refuses the statement shapes agents tend to get wrong: label-less new nodes, and a `MATCH` read with no `LIMIT` and no reducing aggregate ([ADR-0477](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0477-safe-mode.md)). It refuses shapes; it does not bound what a read touches. The resource bounds come from `--query-timeout-secs`, `--max-traversal-depth` and `--expression-memory-limit`, which apply with or without `--safe`. In our runs, safe mode refused 179 statements over three runs of 60 questions, and the agent still answered 55 of 60 on the median run. None of these flags is about *which part* of the graph a reader may see, and that is the gap.

### Scope: staying inside what the embedded engine is for

Relate's [`docs/limitations.md`](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/limitations.md#L280-L284) (lines 280 to 284) says:

> Role-based access control, user authentication, remote/composite/sharded databases, cluster topology, and server-settings administration. Those are multi-tenant server concerns, not a single-process library.

This proposal does not add users, roles, grants or authentication. A read view is a stored projection of the graph, like a fixed predicate the engine adds to every match, and a process opens the store *through* one view or through none. The binding is a fact about the open, like `safe_mode` or the access mode, and it carries no identity. With `--mcp stdio`, each MCP host already starts its own `relate serve`, so "one view per process" covers the agent case with no auth at all. Binding a view to a credential, for `--mcp PORT`, Bolt or HTTP, would touch the out-of-scope area. Section 2.7 keeps it as an optional later step and says so.

---

## 2. The design: named read views

```mermaid
flowchart LR
    subgraph today["Today: one view for every agent"]
        A1["MCP host, agent A"] -->|spawns| S1["relate serve --mcp stdio<br/>--read-only --safe"]
        B1["MCP host, agent B"] -->|spawns| S2["relate serve --mcp stdio<br/>--read-only --safe"]
        S1 --> W1[("work.rl<br/>every node")]
        S2 --> W1
    end
    subgraph proposed["Proposed: each process opens through a stored view"]
        A2["MCP host, agent A"] -->|spawns| T1["relate serve --mcp stdio<br/>--read-only --safe --view qa"]
        B2["MCP host, agent B"] -->|spawns| T2["relate serve --mcp stdio<br/>--read-only --safe --view planning"]
        T1 -->|"reads only view qa"| W2[("work.rl<br/>data + stored views")]
        T2 -->|"reads only view planning"| W2
    end
```

### 2.1 What a view holds

A view is a small document with a name. It holds a rule, not a member list:

| Field | Meaning |
|---|---|
| `start` | Where membership starts: a label, a property and a list of values (`{label: 'Project', property: 'key', values: ['QRY', 'LNT']}`). Absent: every node of the allowed labels is a start. |
| `depth` | How many steps from a start node a member may be. Absent with a `start`: start nodes only. Ignored without a `start`. |
| `labels` | The labels a member may carry. A node with none of them is never a member. A member shows only these labels in `labels(n)`. |
| `relationships` | The relationship types membership may walk, each with a direction (`out`, `in` or `both`). |
| `properties` | Per label (and per relationship type), the keys a reader sees. An unlisted key reads as absent. Absent field: every key of an allowed label. |
| `where` | Optional. A node-local boolean expression over `n` (`n.confidential IS NULL`). A node that fails it is never a member and never a step, so membership cannot walk through it. |

Membership is a function of the rule and a snapshot: every node of an allowed label, reached from a start within `depth` steps over allowed types and directions, passing `where` at every step. A relationship is visible when its type is allowed and both of its ends are members. The `relationships` directions govern the membership walk; once both ends are members, a reader sees the relationship as stored (question 6 in section 6 asks whether that is the right call).

The `where` expression is restricted to what can be checked on one node: property reads, comparisons, `IS NULL`, `IN` over literals, boolean connectives. No subqueries, no patterns, no parameters, and no non-deterministic functions, so the same rule over the same snapshot always gives the same members.

Each view has an id, `<name>@<digest>`, where the digest covers the normalized rule. A changed rule is a new id, so an audit line names the exact rule that served a read.

A view document, as it might be written:

```cypher
CALL db.view.set('qa', {
  start: {label: 'Project', property: 'key', values: ['QRY', 'LNT']},
  depth: 2,
  labels: ['Project', 'Ticket', 'Commit', 'Decision'],
  relationships: {IN_PROJECT: 'in', DUPLICATES: 'both', FIXES: 'in', DECIDED_IN: 'in'},
  properties: {Ticket: ['key', 'title', 'status', 'priority'], Project: ['key', 'name']},
  where: 'n.confidential IS NULL'
})
```

We propose procedures (`db.view.set`, `db.view.drop`, `db.view.list`) rather than new Cypher syntax, for the reason ADR-0477 §4 gives for safe mode: the dialect stays Neo4j's. `db.view.set` and `db.view.drop` would be writes-flagged, store-level built-ins, like `db.ontology.set` and `db.ontology.drop`. The family would sit behind a preview row until it graduates ([ADR-0371](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0371-preview-feature-gating.md), [ADR-0719](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0719-store-committed-config-file.md)).

### 2.2 Where it is stored

In the `.rl` file, through the WAL, by the same path the ontology document takes. `RedoOp` already carries store-level ops that are not graph ops: `OntologySet { database, spec }` and `OntologyDrop { database }` ([`relate-engine-api/src/redo/mod.rs` L139-L152](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-engine-api/src/redo/mod.rs#L139-L152)). A view would add `ViewSet { database, name, spec }` and `ViewDrop { database, name }`. Then:

- a view travels with the file: copy the `.rl`, and the views come with it, including through `relate clone`;
- a view change is a commit like any other, replayed on recovery, and visible to readers from the commit that wrote it;
- readers capture the view document under the read guard at admission, as `query_read` already captures the ontology document beside the snapshot pin ([`relate/relate/src/connection/dispatch.rs` L638-L694](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/connection/dispatch.rs#L638-L694)).

A note on old readers: the `RedoOp` comments say removing a variant makes serde reject the old record and fail the open ([ADR-0114](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0114-wal-recovery-rejects-undecodable-records.md)). By the same rule, a release that predates views would refuse a store whose WAL holds a `ViewSet` record. Refusing is the safe outcome: an old reader must not open a store that has views and serve it unrestricted. Section 6 asks whether the ADR-0719 capability floor should name this explicitly. A view is not encryption. Whoever holds the file can open it without `--view` and read everything, as today.

### 2.3 How the executor applies it to every read

A process binds a view at open. The engine resolves the rule against each statement's pinned snapshot into a **membership mask**: one bit per node id, plus the allowed label, type and property-key sets as interned ids. At a million node ids the bitset is 125 KB. The mask is computed once per `(view id, commit_ts)` and shared by every connection that reads that snapshot. On a `--read-only` (snapshot) open it is computed once, at open.

Then the mask is applied where the executor already decides what a statement can see. Relate has one such place: the `ExecGraph` read view ([`relate-executor/src/overlay/mod.rs` L44-L110](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/mod.rs#L44-L110)). Its point reads start from a "visibility prologue" in which "a scratch deletion hides the element" ([`overlay/reads.rs` L61-L120](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/reads.rs#L61-L120)), and its enumerators drop the scratch's deleted ids ([`overlay/mod.rs` L696-L727](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/mod.rs#L696-L727)). A node outside the view should take exactly that path: to the executor it is a node that does not exist at this snapshot. Everything built on these reads inherits the rule without knowing views exist.

```mermaid
flowchart TB
    surf["Surface: MCP tool, Bolt RUN, HTTP request, Python call"] --> conn["Connection<br/>(handle opened with a view: read access forced)"]
    conn --> gates["gates_classify_under_guard<br/>+ view gate: procedure allowlist, namespace"]
    gates --> admit["query_read: under the read guard,<br/>pin snapshot + capture view mask"]
    admit --> eg["ExecGraph::read_at(...).with_read_view(mask)"]
    eg --> pro["Point reads: node / rel / labels / props<br/>out-of-view = the 'Deleted' answer"]
    eg --> en["Enumerators: all_node_ids, live_node_ids_with_label,<br/>hop iteration: mask applied"]
    eg --> sc["Statistics short-circuits: sees_exact_base_stats() = false<br/>so count, label, index-aggregate and degree shortcuts decline to the scan"]
    eg --> cat["Catalog questions: has_label, has_rel_type, has_property_key<br/>answer from the view's allowed sets"]
    en --> search["Full-text and vector SEARCH: population = members,<br/>so BM25 statistics and top-k count members only"]
    pro --> rows["Rows, notifications, plan (estimates stripped)"]
    en --> rows
    sc --> rows
    cat --> rows
    search --> rows
    rows --> stamp["Result stamped with the view id"]
```

The parts, in the order a statement meets them:

1. **The connection is read-only.** A handle opened through a view runs every statement with the ADR-0742 read access mode, so the plan gate refuses writes with the existing `Neo.ClientError.Statement.AccessMode` error. Views over writable connections are out of scope.
2. **Plan gates.** Under a view, a procedure call must be on a reviewed allowlist (section 2.4); anything else fails exactly as an unknown procedure does. A statement routed by `USE` to another namespace is refused as an unknown database, the fail-closed form ADR-0593 already uses for a hidden namespace ([`relate/relate/src/gate.rs` L261](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/gate.rs#L261)).
3. **Point reads and enumerators** apply the mask, as above. A relationship whose far end is outside the mask is not yielded by a hop.
4. **Statistics short-circuits decline.** One predicate already guards every statistics answer: `ExecGraph::sees_exact_base_stats` ([`overlay/mod.rs` L138-L160](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/mod.rs#L138-L160)). It is consulted by the count-only operator, the label-set groups, the index aggregates ([`exec/stats_short_circuit.rs` L20-L38](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/stats_short_circuit.rs#L20-L38)), the degree proofs, and `db.labels` and `db.relationshipTypes` ([`exec/procedure_rows/mod.rs` L223-L270](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/procedure_rows/mod.rs#L223-L270)). Returning `false` while a view is bound sends each of them to its scan, which reads through the mask. A view-local count table built with the mask could restore the count shortcuts later (section 6, question 8).
5. **Catalog questions.** The unknown-label, unknown-type and unknown-property warnings read `ExecGraph::has_label`, `has_rel_type` and `has_property_key` ([`relate/relate/src/statement_notifications.rs` L28-L36](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/statement_notifications.rs#L28-L36), [`overlay/catalog.rs` L43-L60](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/catalog.rs#L43-L60)). Under a view they answer from the view's allowed sets, so a hidden label warns exactly like a label the store never had.
6. **Search.** Full-text and vector `SEARCH` draw their candidates from `index_population` and `node_population_ids` ([`exec/candidates/mod.rs` L246-L305](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/candidates/mod.rs#L246-L305)), which enumerate through `ExecGraph`. The full-text corpus and its BM25 statistics are built per statement from that population ([`exec/fulltext/corpus.rs` L192-L206](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/fulltext/corpus.rs#L192-L206); the formula's `N`, `df` and `avgdl` are "over the index's own entity population", [`exec/fulltext/mod.rs` L12-L21](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/fulltext/mod.rs#L12-L21)). With the mask on the enumerators, scores are computed as if the store held only the members, and each source's top-k window, `COMBINE` sources included, fills with members. That closes the two search channels Edgewise could only close by copying members into a second database (section 5). The packed-matrix and binary-companion vector paths read the base matrix directly and are gated by `single_label_exact_view` ([`exec/vector.rs` L305-L317](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/vector.rs#L305-L317)). Both already take a per-row admission closure before a row enters the window (`push_if_passes`, L319-L360), so the mask check can go there; declining both paths under a view is the simpler first step.
7. **Plans.** `EXPLAIN` and `PROFILE` render `EstimatedRows`, priced from whole-store statistics (`GraphPatternStats` over `self.inner.graph`, [`gate.rs` L175-L193](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/gate.rs#L175-L193)). The MCP `read_cypher` envelope carries the classified plan on every call. Under a view, the rendered plan keeps its operators and drops `EstimatedRows` and `DbHits`, since both can count hidden records. Plans can still be priced from global statistics, so the template-keyed plan cache ([ADR-0503](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0503-template-keyed-plan-cache.md)) stays shared across views: the view is applied at execution, never baked into a plan.

Why at the read view and not by rewriting the plan: a rewrite would have to add a membership filter after every operator that produces a node or a relationship, and every new operator would be a new place to forget it. The read view is where Relate already enforces "this element is not here" for uncommitted deletes, and the code says so in its own words. The cost is an audit of the reads that skip it, which section 3 counts.

### 2.4 Fail-closed semantics

**Rule:** an out-of-view node behaves exactly like a node that does not exist at the statement's snapshot. No row carries it, no count includes it, no score is shaped by it, and no error, warning or plan names it. Two stores that differ only outside a view must give byte-identical answers through that view (section 4.2 turns this into the main test).

| Statement form | Under a view |
|---|---|
| `MATCH (n)`, `MATCH (n:L)`, id and `elementId` lookups | Members only. A hidden id matches nothing; no error names it. |
| `count(*)`, `count(n)`, `count(n.p)`, grouped counts | Counted by scan over members; the statistics short-circuits decline (2.3 item 4). |
| `sum`, `avg`, `min`, `max`, `collect` over properties | Hidden properties read as null and drop out, as an absent key does today. Index-aggregate shortcuts decline. |
| `EXISTS { … }`, `COUNT { … }`, pattern predicates, degree (`size`, `COUNT { (n)--() }`) | Evaluated over masked hops. The exact-degree proofs decline (`exact_degree_proof`, [`overlay/mod.rs` L164-L184](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/mod.rs#L164-L184)). |
| `shortestPath`, `allShortestPaths`, quantified path patterns, variable-length patterns | Every interior node and every step is a member: the walk never enters a hidden node, so a path that only exists through one is no path. |
| `labels(n)`, `keys(n)`, `properties(n)`, `type(r)` | The view's labels and keys only. A relationship with a hidden end is never bound. |
| Full-text and vector `SEARCH`, `COMBINE`, `db.index.fulltext.query*`, `db.index.vector.query*` | Population is the members; BM25 statistics and every top-k window count members only. An index over a hidden label or property is reported as missing, with the missing-index error. |
| `CALL` procedures | Allowlist only. First list: `db.labels`, `db.relationshipTypes`, `db.propertyKeys` (all walk under the mask once the stats path declines), the four index query procedures above, `db.ping`, `dbms.components`. Every other procedure, `db.stats.retrieve`, `db.schema.*` and `db.ontology.get` included, fails with the unknown-procedure error until someone audits it. A `view_safe` flag beside `writes` and `store_level` in `ProcSignature` ([`procedure_registry.rs` L56-L102](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/procedure_registry.rs#L56-L102)) would hold the list. |
| `SHOW INDEXES`, `SHOW CONSTRAINTS` | Only rows whose labels, types and properties are all visible. |
| Unknown-name warnings | Computed against the view's catalog, so a hidden label and a never-seen label give the same warning. Without this, `MATCH (n:Secret) RETURN n LIMIT 1` would return no rows and no warning, and the missing warning would prove the label exists. |
| `EXPLAIN`, `PROFILE` | Operators shown; `EstimatedRows` and `DbHits` dropped (2.3 item 7). |
| `SHOW TRANSACTIONS` | Already shows only the caller's own transaction on an embedded engine (`SELF_TRANSACTION_ID`, [`exec/catalog_show/transactions.rs` L37-L38](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/catalog_show/transactions.rs#L37-L38)); no change. |
| Writes, schema commands | Refused by the read access mode (2.3 item 1). |

What a view does not stop, stated so nobody relies on it: timing (a statement over a node with many hidden relationships can take longer, and `adj_len` is deliberately unfiltered for side selection, [`overlay/adjacency.rs` L57-L75](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/adjacency.rs#L57-L75)), and anyone who can open the file without a view.

### 2.5 How it composes with the existing flags

| Flag | With `--view NAME` |
|---|---|
| `--read-only[=snapshot\|live]` | Required. `--view` without it is a usage error. We would rather not add an implication rule ("view implies read-only"), for the reason ADR-0480 gives for folding `--follow` into `--read-only`: implication and precedence rules are "the class of subtle rule that generates doc paragraphs and bugs". On `=live`, the mask is recomputed when the followed `commit_ts` moves. |
| `--safe` | Independent. Shape rules apply to the statement as written; the view applies to what it reads. Both run. |
| `--max-traversal-depth` | Independent. It bounds the hop counts a statement may ask for, at admission ([ADR-0466](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0466-traversal-depth-admission-limit.md)). A view's `depth` bounds membership, which is a different question. |
| `--query-timeout-secs`, `--expression-memory-limit` | Independent; they bound the work, as today. |
| `--auth` | Unchanged. In the first step a view binds to the process, so every request on every surface of that process reads through it, authenticated or not. |

An unknown view name refuses the open, naming the flag and the value. A process never falls back to the whole store.

### 2.6 Audit: which view served each read

`ResultStamp`, the metadata every result is stamped with ([`gate.rs` L60-L67](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/gate.rs#L60-L67)), gains the view id beside the namespace and the query type. Surfaces pass it on: a `view` key in the MCP tool envelope and the HTTP envelope, and in Bolt's SUCCESS metadata, each present only when a view is bound, so the bytes are unchanged for everyone else. The `relate serve` banner names the view id and its member count at open. Relate stamps; keeping a log is the host's job, as it is today.

### 2.7 MCP stdio, HTTP and Bolt

**MCP stdio, the first step.** `relate serve --database work.rl --mcp stdio --read-only --safe --view qa`. Each host spawns its own process, so the parent chooses the view, exactly as it chooses the database path today. No credential is involved, which keeps the stdio story of ADR-0232 §1 intact: the stdio transport skips the auth challenge because the parent spawned it ([`surfaces/relate-mcp/src/lib.rs` L19-L23](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-mcp/src/lib.rs#L19-L23)). `tools/list` already hides `write_cypher` on a read-only handle. `get_schema` needs no change: `collect_schema` opens its own connection from the `Database` and asks `CALL db.labels()`, `count(n)` per label and sampled nodes and relationships ([`surfaces/relate-mcp/src/schema.rs` L48-L132](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-mcp/src/schema.rs#L48-L132)), and every one of those reads goes through the mask when the handle carries the view.

**MCP over HTTP, HTTP and Bolt, same step.** One view per process, for every request. Two agents that need different views run two processes on two ports. That is less convenient, and it needs nothing new.

**A credential-bound view, a later and optional step.** Binding view `qa` to one presented credential and view `planning` to another is per-user authorization, the area `docs/limitations.md` places out of scope, so we only sketch the narrowest form and leave the decision to the maintainers. The `Authenticator` trait ([`surfaces/relate-auth/src/lib.rs` L100-L127](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-auth/src/lib.rs#L100-L127)) is already the embedder's own check (`AuthConfig::Custom`, ADR-0428). One more defaulted method that returns a view name for an accepted credential would let an embedder that owns identity choose a view per request, with no user table in Relate. The connection would then take the view per request, as it takes the access mode (`Connection::set_access_mode`) and the statement budget (`set_statement_limit`) today.

---

## 3. Where it would go in Relate's code

All links are at `787c69e`. The table lists the places we read and what each would need. We have not written or compiled any of it.

| Part | File and lines | What it would need |
|---|---|---|
| Store-level op | [`relate/relate-engine-api/src/redo/mod.rs` L139-L152](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-engine-api/src/redo/mod.rs#L139-L152) | `ViewSet` and `ViewDrop` beside `OntologySet` and `OntologyDrop`, with a bounded document size like `MAX_ONTOLOGY_SPEC_BYTES`. |
| Procedures | [`relate/relate-executor/src/procedure_registry.rs` L56-L102](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/procedure_registry.rs#L56-L102) | `db.view.set`, `db.view.drop` (writes, store-level), `db.view.list`; a `view_safe` flag on every signature, `false` by default. |
| Open options | [`relate/relate/src/lib.rs` L373-L379](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/lib.rs#L373-L379) (`safe_mode`), [L717-L726](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/lib.rs#L717-L726) (`is_safe_mode`) | `OpenOptions::read_view: Option<String>`, fixed for the life of the handle like `safe_mode`, and `Database::read_view()`. An unknown name fails the open. |
| Connection | [`relate/relate/src/connection/mod.rs` L85-L139](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/connection/mod.rs#L85-L139), [L341-L343](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/connection/mod.rs#L341-L343) (`set_access_mode`) | Inherit the handle's view in `Database::connect` ([`lib.rs` L518-L520](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/lib.rs#L518-L520)) and force `AccessMode::Read`. A connection must not be able to drop a view its handle carries. |
| Plan gates | [`relate/relate/src/gate.rs` L230-L331](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/gate.rs#L230-L331) (`gates_classify_under_guard`), [L361-L364](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/gate.rs#L361-L364) (`access_mode_gate_error`) | A view gate after `validate_calls`: allowlisted procedures only, home namespace only. Its refusals reuse the unknown-procedure and unknown-database errors. Runs on cached plans too, like its siblings. |
| Admission | [`relate/relate/src/connection/dispatch.rs` L638-L694](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/connection/dispatch.rs#L638-L694) (`query_read`), [L751-L758](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/connection/dispatch.rs#L751-L758) (`statement_view`) | Capture the mask for `(view id, pin.ts())` under the same read guard as the snapshot pin and the ontology document; carry it in `ReadAdmission`. The explicit-transaction arm (`query_in_txn`) does the same at `BEGIN`. |
| Read view | [`relate/relate-executor/src/overlay/mod.rs` L44-L110](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/mod.rs#L44-L110), [L138-L160](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/mod.rs#L138-L160) | `ExecGraph::with_read_view(&ViewMask)`, attached like `with_ontology_document`; `sees_exact_base_stats` returns `false` when a mask is attached. |
| Point reads | [`overlay/reads.rs` L61-L151](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/reads.rs#L61-L151) | `node_prologue` and `rel_prologue` answer `Deleted` for an id outside the mask; property reads project to the allowed keys. |
| Enumerators and hops | [`overlay/mod.rs` L696-L727](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/mod.rs#L696-L727), [`overlay/validation.rs` L107](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/validation.rs#L107) (`live_node_ids_with_label`, which `node_population_ids` uses), [`overlay/adjacency.rs` L163-L182](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/adjacency.rs#L163-L182) | Filter `all_node_ids`, `all_rel_ids` and `live_node_ids_with_label`. The read-only hop arm delegates straight to the base walk today, by design ("the write overlay's per-hop existence re-check is an overlay cost a read-only traversal must not pay"); under a view it adds one bit test per peer. |
| Catalog | [`overlay/catalog.rs` L43-L60](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/catalog.rs#L43-L60) | `has_label`, `has_rel_type`, `has_property_key` answer from the view's sets. |
| Search | [`exec/candidates/mod.rs` L246-L305](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/candidates/mod.rs#L246-L305), [`exec/vector.rs` L305-L380](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/vector.rs#L305-L380) | Population follows the enumerators. The matrix and companion paths either decline under a mask or check it in their `push_if_passes` closure. Enumeration and point reads must agree, or `expect_enumerated_candidate` panics with "enumerated candidate vanished" ([L149-L156](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/candidates/mod.rs#L149-L156)); that invariant is a useful tripwire for a missed site. |
| Reads that skip the read view | `ExecGraph::base()` call sites in `relate/relate-executor/src` | We counted 77 calls in 35 non-test files at this commit (largest: `exec/degree_count/mod.rs` 11, `exec/kernels/mod.rs` 6, the `exec/frontier/ms_bfs` kernels 10). Each one either serves an estimate or side selection, declines under a mask, or must take the mask. Making `base()` unavailable while a mask is attached, except through a named, reviewed accessor, would turn this audit into a compile error per site. This is the largest part of the work. |
| Result stamp | [`relate/relate/src/gate.rs` L60-L67](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/gate.rs#L60-L67) | `view: Option<ViewId>`. |
| Plan render | `relate/relate/src/plan_node/` (`EstimatedRows` is serialized in `serialize.rs`) | Drop `EstimatedRows` and `DbHits` when the result carries a view id. |
| Serve flags | [`surfaces/relate-cli/src/serve_args.rs` L397-L401](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-cli/src/serve_args.rs#L397-L401) (access flag), [L426-L434](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-cli/src/serve_args.rs#L426-L434) (`--auth`), [L549-L552](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-cli/src/serve_args.rs#L549-L552) (`--safe`) | `--view NAME`, once-only, post-verb; a usage error without `--read-only`. `RELATE_VIEW` only if the maintainers want an env rung like `RELATE_SAFE_MODE`. Flag tables in `docs/api/cli/spec.md` and `--help` per AGENTS.md §3. |
| Serve wiring | [`surfaces/relate-cli/src/serve_cmd.rs` L378-L395](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-cli/src/serve_cmd.rs#L378-L395) (`store_options`), [L839-L862](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-cli/src/serve_cmd.rs#L839-L862) (`run_mcp_stdio`) | Put the view in `OpenOptions`; print the view id in the banner. |
| MCP surface | [`surfaces/relate-mcp/src/tools.rs` L675-L726](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-mcp/src/tools.rs#L675-L726) (`call_tool`, `call_cypher`), [`schema.rs` L48-L132](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-mcp/src/schema.rs#L48-L132) | Nothing for enforcement, since every call connects from the handle. The envelope gains the `view` key. |
| Python | [`surfaces/relate-python/src/lib.rs` L484-L497](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-python/src/lib.rs#L484-L497) | A `view=` keyword beside `read_only=` and `preview=`. The C ABI and WASM later, through the same open option. |
| Credential binding (later, optional) | [`surfaces/relate-auth/src/lib.rs` L100-L138](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-auth/src/lib.rs#L100-L138) | A defaulted `Authenticator` method returning a view name. Touches the out-of-scope area (section 1). |

Conventions we tried to respect: the proposal adds no Cypher syntax; it follows the ontology document's persistence path and the access mode's per-connection resolution rather than inventing new ones; its refusals reuse existing errors, as ADR-0593 and ADR-0371 do for hidden names ("an error must not advertise a name the catalog does not list", quoted in [`gate.rs` L251-L260](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/gate.rs#L251-L260)); and the flag follows AGENTS.md §3 and ADR-0480. Other related ADRs we read: [ADR-0126](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0126-bolt-basic-auth.md) (Bolt basic auth: "Multi-user authz is out of scope (LABS-79's later slices)"), [ADR-0742](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0742-bolt-read-access-mode.md) (read access mode), [ADR-0773](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0773-classify-statement-as-sent-for-access-gates.md) (classify the statement as sent), [ADR-0273](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0273-adr-session-plumbing.md) (the connection's principal is display-only and "confers no authorization"), and [ADR-0678](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0678-search-complex-patterns-and-entity-constrained-window.md) (the search window pages over entities that satisfy the whole statement). We found no ADR that already plans read views. ADR-0477 defers a declarative `--safe=<feature list>` (LABS-703), and ADR-0480 mentions a per-query read-only scope (LABS-692); neither covers a read scope over the graph's contents, as far as we could tell.

---

## 4. Tests a maintainer would want

These follow the layers in AGENTS.md §4 and the differential approach in `docs/testing/query-surface-proptest-findings.md`.

### 4.1 A view's reads equal the reads on its exported subgraph

A differential property test, with `proptest` (already a dev-dependency of `relate-executor`):

1. Generate a small graph and a view rule (start values, depth, labels, typed directions, property lists, a `where` from the restricted grammar).
2. Build the oracle store independently of the mask code: compute members with a plain breadth-first search in the test, then create only the members, with their allowed labels and keys, and the relationships whose type is allowed and whose ends are both members.
3. Run the same generated read statements on the original store through the view and on the oracle store with no view. Compare results as multisets (as ordered lists under `ORDER BY`). Compare nodes by a stable key property, since element ids differ between the two stores.
4. Include full-text and vector `SEARCH` and `COMBINE`, comparing scores exactly. The two stores must give the same BM25 numbers, because the corpus statistics are built from the population. Include ties, so the tie order is checked too.

### 4.2 Leak tests: two stores that differ only outside the view

The sharpest oracle we know for "fails closed" is non-interference. Take store S and store S′, identical except outside view V: S′ adds hidden canary nodes with unique labels, keys, values and text, hidden relationships to members, and hidden nodes on the only short path between two members. Every statement below, run through V, must return **byte-identical** results, warnings, errors and rendered plans on S and S′:

- `count(*)`, `count(n)`, `count(n:L)`, grouped counts, `size`, `COUNT { }`, `EXISTS { }`, degree forms;
- `sum`, `avg`, `min`, `max`, `collect`, `percentileCont` over properties that only canaries carry;
- `labels(n)`, `keys(n)`, `properties(n)`, `db.labels()`, `db.relationshipTypes()`, `db.propertyKeys()`, MCP `get_schema`;
- `shortestPath`, `allShortestPaths`, a quantified path pattern, a variable-length pattern across the canary bridge;
- full-text and vector `SEARCH`, `COMBINE`, `db.index.fulltext.queryNodes`, with queries built from canary text;
- `MATCH (n:CanaryLabel)`, `n.canaryKey`, `elementId` and `id` lookups of canary ids;
- every procedure not on the allowlist, `SHOW INDEXES`, `SHOW CONSTRAINTS`, `USE system`;
- `EXPLAIN` and `PROFILE` of each statement above.

The error and warning cases deserve their own pins: a hidden label and a never-seen label give the same warning; a hidden procedure and a nonexistent procedure give the same error bytes; an index over a hidden property and a missing index give the same error.

### 4.3 Persistence and surfaces

- WAL and snapshot round trip of `ViewSet` and `ViewDrop`, on the Native and Memory VFS; a view survives `relate clone`; a release without views refuses a store that has one.
- `relate serve --mcp stdio --read-only --view qa`: `tools/list` lists no write tool; `get_schema` equals `get_schema` on the oracle store; `read_cypher` results carry the view id; `--view` without `--read-only` and an unknown view name are usage errors that name the flag.
- `PROFILE` plan-shape assertions, per AGENTS.md §4, showing which shortcuts decline under a mask, so a later optimization that skips the mask shows up as a plan change.

### 4.4 The cost

- The query-latency suite (`testing/relate-query-latency`, the 30 LDBC queries) three ways: no view, a view that admits everything, and a view of about 10% of the graph. The middle run isolates the cost of the mask and of the declined shortcuts.
- Mask build time and memory at 100k and 1M nodes, for depths 1 to 4 and for a view without a start. Recompute time per commit on a `--read-only=live` follower under a steady writer.
- Count-shaped statements (`MATCH (n:L) RETURN count(n)`) separately: they move from a statistics read to a scan, and that is the regression a user would notice first.

For scale, from Edgewise on relate-db 1.5.0, computing the same kind of membership in Cypher on an M2 laptop: a label-grouped frontier walk took 158 ms for 6,979 members of a 100k-node store, and writing them as links took 82 ms more. A native walk over a bitset should be cheaper; we have not measured one.

---

## 5. What Edgewise does today, outside the engine

[Edgewise](../README.md#how-it-uses-relate) is a read layer for agents, built on relate-db 1.5.0. It does the job of a read view without engine support:

- **Regions in the same `.rl`.** Each scope's members are written into the store as one `EwRegion` node with a `SEES` relationship to every member (carrying its depth) and `STARTS_AT` to every start node ([`src/edgewise/region.py`](../src/edgewise/region.py)). The region id is `<scope>@<digest of rule and members>`. Regions live in the data file because Relate 1.5.0 cannot join across files, and readers and the writer exclude each other, so regions are written by the owner before any server opens the file.
- **Every agent read is joined through its region**, `MATCH (g:EwRegion {id: $rid}) ... WHERE (g)-[:SEES]->(n)`, inside each fixed query template. Agents never write Cypher; they get five fixed tools.
- **A second check in Python.** Every id a query returns is checked against the member set loaded at open. A miss is dropped and recorded as a `REGION_GUARD` alarm in that call's receipt. The two layers share no code.
- **Search on a copy.** A search on the store, even joined, scores members with BM25 statistics that count hidden nodes, and each `COMBINE` source takes its top k before the join filters. So the walker copies a region's members into an in-memory Relate database and searches there: about 0.3 s and 25 MB for a 3,708-node region, once per walker ([`src/edgewise/region_index.py`](../src/edgewise/region_index.py)).
- **A snapshot.** A region is written at a point in time. A node added later stays outside every region until the owner refreshes it, which fails closed but goes stale.

Measured on Edgewise's counted test set (one language model in both arms, 60 questions, 3 runs, a 3,949-node synthetic work graph in which the agent's part is 3,708 nodes; [report](../bench/results/counted-test-2026-12-03/report.md)):

| | Relate MCP server, `relate serve --mcp stdio --read-only --safe`, whole store | Edgewise, agent's region |
|---|---|---|
| Correct answers (median run, of 60) | 55 | 55 |
| Items outside the agent's part handed to the model, per run | 16 to 17 | 0 |
| Answers that told the user a hidden item exists, on the 11 questions whose answer sat outside the agent's part (exploratory measure) | 11 of 11, every run | 0 of 11, every run |

The model answered as well with the whole store as with its part. The difference is what it read and what it repeated. Every item a tool returns is sent to the model provider, so the 16 to 17 items are the exposure, whatever the answer says. The existence measure was registered for the sealed question set only, so on this set it is exploratory.

What an engine-level view would do better than Edgewise:

- **It would allow arbitrary read Cypher.** Edgewise is safe only because agents cannot write queries. With a view in the engine, `read_cypher` itself becomes safe to hand out.
- **One layer at the reads, instead of one per template.** A new query shape needs no new join to be correct.
- **No staleness.** Membership is computed at each statement's snapshot, so there is no refresh step and no drift to verify.
- **Counts, statistics, plans and catalog answers** are handled inside the engine, where the shortcuts live, rather than avoided by never exposing them.
- **Search without a copy.** BM25 statistics and top-k windows would count members only, from the population the engine already builds.
- **No reserved names in user data.** `EwRegion`, `SEES` and `STARTS_AT` appear in `db.labels()` for any reader that opens the file without Edgewise.

---

## 6. Open questions for the maintainers

1. **Scope.** Does a stored, process-bound read view, with no identity attached, fit what the embedded engine is for, given `docs/limitations.md`? If not, is there a smaller form you would take?
2. **Spelling.** Procedures (`db.view.*`), new syntax, or a section of `relate.yaml` (ADR-0719)? We prefer procedures plus a WAL record, so a view change is transactional with the data. `relate.yaml` would travel with the store too, but, as we read ADR-0719, it is a client contract read at open rather than state under the snapshot guard.
3. **Membership.** Per snapshot, as proposed, or materialized and stored like Edgewise's regions? What recompute cost per commit is acceptable on a live follower, and is incremental maintenance worth it?
4. **Start nodes.** A label, a property and values, as proposed, or an embedded `MATCH ... RETURN` statement? The second is more flexible and harder to bound.
5. **Exclusion by reach.** Edgewise needs "never enter anything reachable from the private project". The `where` predicate covers property-based fences, not reach-based ones. Should a view hold an exclude rule, or should that stay outside the engine?
6. **Relationship direction at read time.** We propose that a relationship between two members is visible as stored, whatever direction membership walked it. Edgewise also refuses to walk it the other way. Which do you expect users to want?
7. **Plans.** Strip `EstimatedRows` and `DbHits` under a view, as proposed, or price plans from view-local statistics?
8. **Counts.** Is the scan fallback for count shortcuts acceptable at first, or should the mask build also produce view-local label and type counts?
9. **The procedure allowlist.** Which `db.schema.*` and `dbms.*` procedures are worth auditing for the first list?
10. **The `base()` audit.** Would you accept a type-level change, such as `base()` unavailable while a mask is attached, to make each bypass visible at compile time?
11. **Old readers.** Is refusing a store with views on an older release enough, or should the ADR-0719 capability floor name the feature?
12. **Credential-bound views.** Should this ever happen in Relate, given the limitations note? If it does, is an `Authenticator` method enough, so identity stays with the embedder?
13. **Bolt and drivers.** Should a Bolt client be able to see which view it is reading through, beyond the SUCCESS metadata key?
14. **Writes.** We left writes under a view out. Is that the right line for good?
15. **Side channels.** Is it acceptable to document timing as out of scope, as above?
