# Read views for Relate: a design proposal

For relatedb/relate#860. This asks for less than RBAC: a **named read view**, stored in the `.rl`, that a process opens the store through. We read `main` at [`787c69e`](https://github.com/relatedb/relate/commit/787c69e99e4f323b7abe79de79ccd066aa63cd54), and every link points to that commit. We did not build or run `main`, so what we say about it comes from reading the code.

## 1. The problem

Several agents read one store, each meant to see only its own part. Each MCP host starts `relate serve --database work.rl --mcp stdio --read-only --safe`. Every agent can then match any node, and `get_schema` describes the whole store. The stdio transport skips auth by design, because the host spawned the process ([`relate-mcp/src/lib.rs` L19-L23](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-mcp/src/lib.rs#L19-L23)). So the host is the only party that could choose a scope, and there is no option for it to pass.

The existing flags do their jobs well:

- `--read-only` takes no writer lease, and the tool list hides `write_cypher` ([`tools.rs` L607-L618](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-mcp/src/tools.rs#L607-L618)).
- `--safe` refuses two statement shapes ([`lib.rs` L373-L378](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/lib.rs#L373-L378), [ADR-0477](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0477-safe-mode.md)): a new named node without a label, and a `MATCH` read whose final projection has no `LIMIT` and no reducing aggregate. It does not bound what a read touches.
- The bounds on reads come from `--query-timeout-secs`, `--max-traversal-depth` and `--expression-memory-limit`, with or without `--safe`.

None of these says which part of the graph a reader may see.

### Scope

[`docs/limitations.md`](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/limitations.md?plain=1#L280-L284) says:

> Role-based access control, user authentication, remote/composite/sharded databases, cluster topology, and server-settings administration. Those are multi-tenant server concerns, not a single-process library.

This proposal adds no users, roles, grants or authentication. A view is a stored projection, closer to a fixed predicate on every match than to auth. Whoever spawns the process binds it at open, as they choose `--read-only` or `--safe`, and the binding carries no identity. Binding a view to a credential would be per-user authorization, and we do not ask for it.

What maintainers would be accepting is the contract in 2.4. Every future read shortcut would have to keep it. That review cost is permanent, and we would rather say so up front.

## 2. The design, as a first step

### 2.1 What a view holds

| Field | Meaning |
|---|---|
| `start` | A label, a property and a list of values. If absent, every node of a listed label is a start. |
| `depth` | How many steps from a start a member may be. |
| `labels` | A node with none of these labels is never a member. A node with one of them is a member even if it also carries an unlisted label. An unlisted label is invisible: it is not in `labels(n)`, and `MATCH (n:X)`, `n:X`, label scans and seeks match nothing for an unlisted `X`. |
| `relationships` | The types membership may walk, each with a direction. |
| `where` | Optional. A node-local, deterministic predicate with no subqueries, patterns or parameters. A node that fails it is never a member and never a step, so it acts as a wall. |

A relationship is visible when its type is listed and both of its ends are members. The first step has no per-key property projection (question 2). Property projection adds the most leak sites (seeks, `keys()`, map projection, key warnings), and it is the part closest to property-level privileges.

Views are managed by procedures: `db.view.set`, `db.view.drop` and `db.view.list`. Like `db.ontology.set` and `db.ontology.drop`, `db.view.set` and `db.view.drop` would be writes-flagged, store-level built-ins ([`procedure_registry.rs` L91-L102](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/procedure_registry.rs#L91-L102)), and `db.view.list` a read, like `db.ontology.get`, so the dialect stays Neo4j's, as ADR-0477 §4 records for safe mode. [ADR-0371](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0371-preview-feature-gating.md) gates only syntax. A preview gate for a procedure family would follow the exception [ADR-0378](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0378-ontology-procedures-preview-gate.md) made for the ontology family.

```cypher
CALL db.view.set('qa', {
  start: {label: 'Project', property: 'key', values: ['QRY', 'LNT']},
  depth: 2,
  labels: ['Project', 'Ticket', 'Commit'],
  relationships: {IN_PROJECT: 'in', FIXES: 'in'},
  where: 'n.confidential IS NULL'
})
```

Each view has an id, `<name>@<digest of the normalized rule>`. The serve banner prints the full id. Readers see only the name and a revision number, because an unsalted digest over short literals would let a reader confirm a guess about what the rule hides.

### 2.2 Where it is stored

Views take the ontology document's path. That means `ViewSet` and `ViewDrop` redo ops beside `OntologySet` and `OntologyDrop` ([`redo/mod.rs` L139-L152](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-engine-api/src/redo/mod.rs#L139-L152)), with the view captured under the read guard at admission, as `query_read` captures the ontology document ([`dispatch.rs` L638-L696](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/connection/dispatch.rs#L638-L696)). A view travels with the file, commits with the data, and is replayed on recovery.

Old binaries are a compatibility question, not a security one: an old binary that opens the store is no worse than a current one without `--view`. The risk is an old binary checkpointing and dropping the views. [ADR-0120](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0120-ontology-document-persistence.md?plain=1#L117-L121) met the same risk for the ontology and bumped the WAL magic ([L75-L84](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0120-ontology-document-persistence.md?plain=1#L75-L84)), and views would do the same. A view is not encryption.

### 2.3 How reads apply it

**Binding.** The binding is an `OpenOptions::read_view`, exposed as `--view NAME` on `serve` and `query` and as `view=` in Python. It requires an explicit `--read-only`, with no implication rule, in the spirit of [ADR-0480](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0480-one-access-flag-read-only-freshness.md). An unknown name fails the open.

The Vortex store is refused with `--view` in the first step. With it attached, the executor sends equality seeks, `IN` lookups and aggregate folds to the Vortex store's own side file, apart from the point reads ([`lib.rs` L380-L390](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/lib.rs#L380-L390), [`prop_store.rs` L1-L14](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/graph/prop_store.rs#L1-L14)).

**The mask.** The rule resolves, per `(view, commit_ts)`, to a bitset of members (125 KB per million node ids) plus the listed label and type ids. On a `.rl`, `--read-only` freezes the snapshot at open, so the mask is built once. On a followed directory store it is rebuilt outside the read guard when the commit moves.

```mermaid
flowchart TB
    surf["MCP tool, Bolt RUN, HTTP request, Python call"] --> gate["Plan gates + view gate<br/>(handle carries a view)"]
    gate -->|"refused: writes, LOAD CSV, EXPLAIN/PROFILE,<br/>SHOW, unlisted procedures, other namespaces"| err["Existing errors that name no data"]
    gate --> admit["Admission: pin snapshot, take the mask for (view, commit_ts)"]
    admit --> eg["Every ExecGraph the handle builds carries the mask"]
    eg --> pt["Point reads: out-of-view id answers 'Deleted'"]
    eg --> en["Enumerators, seeks, hops: members only"]
    eg --> st["Statistics short-circuits decline to scans"]
    eg --> cat["Catalog and warnings: from the rule's lists"]
    en --> se["Search: population = members, so BM25 and top-k count members"]
```

Where the mask goes:

1. **Gates.** Writes are refused whenever the handle carries a view, whatever the connection's `access_mode` says. Bolt sets the mode on every RUN and defaults to `"w"` ([ADR-0742](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0742-bolt-read-access-mode.md?plain=1#L44-L78) Decisions 1 and 3), so a mode forced at connect would not hold. The following are also refused under a view:
   - `LOAD CSV`, a file read the access mode admits;
   - `EXPLAIN` and `PROFILE`, because plans are priced from whole-store statistics ([`gate.rs` L151-L192](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/gate.rs#L151-L192), [ADR-0218](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0218-stats-based-match-orientation.md)), so operator choice can reveal hidden cardinalities and indexes;
   - `SHOW` commands;
   - procedures not on an allowlist (`db.view.list` included), held as a flag beside `writes` and `store_level` in `ProcSignature` ([L55-L103](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/procedure_registry.rs#L55-L103));
   - other namespaces, through `USE`, `connect_typed` or Python `namespace=`.

   Each refusal reuses the unknown-procedure or unknown-database error, as `require_visible` does for a hidden namespace ([`gate.rs` L251-L261](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/gate.rs#L251-L261)).
2. **Every view the handle builds.** That covers the snapshot read, the explicit-transaction overlay that `statement_view` picks when a scratch exists, the notification view built by the same constructor ([`dispatch.rs` L745-L781](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/connection/dispatch.rs#L745-L781)), and the pull-identity check, which builds a view only inside a transaction and otherwise reads the graph directly ([`connection/mod.rs` L405-L430](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/connection/mod.rs#L405-L430)), so its second arm must take the mask too. The mask belongs to the handle, so a new constructor cannot forget it.
3. **Point reads.** `node_prologue` and `rel_prologue` answer `Deleted` for an id outside the view ([`overlay/reads.rs` L61-L120](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/reads.rs#L61-L120)), and `node_labels` returns listed labels only.
4. **Enumerators and seeks.** These are `all_node_ids` and `all_rel_ids` ([`overlay/mod.rs` L696-L727](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/mod.rs#L696-L727)), `live_node_ids_with_label` ([`validation.rs` L107](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/validation.rs#L107)) and the index seeks.
   - The read-only seek arm returns the base answer as it is ([`overlay/seek.rs` L42-L50](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/seek.rs#L42-L50)). Under a mask, it filters the ids, and a capped lookup asks uncapped first, as the scratch arm already does.
   - Enumerators and point reads take membership from one function. The panic `"enumerated candidate {id} vanished from the read snapshot"` ([`candidates/mod.rs` L149-L156](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/candidates/mod.rs#L149-L156)) is a test tripwire; in a server it would be an answer that depends on hidden data.
5. **Hops.** The read-only hop arm goes straight to the base on purpose: "the write overlay's per-hop existence re-check is an overlay cost a read-only traversal must not pay" ([`overlay/adjacency.rs` L163-L172](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/adjacency.rs#L163-L172)). A view puts one bit test per peer back into the hottest path, in the batch kernels too.
6. **Statistics.** `sees_exact_base_stats` ([`overlay/mod.rs` L138-L160](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/mod.rs#L138-L160)) guards every statistics short-circuit that answers a count in the executor. One more, `target_statically_empty` ([`frontier_exists.rs` L34-L46](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/frontier/frontier_exists.rs#L34-L46)), answers only "empty" from a zero count, which a mask cannot make wrong. The guarded ones:
   - count-only and label-group counts, and index aggregates ([`stats_short_circuit.rs` L20-L90](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/stats_short_circuit.rs#L20-L90));
   - degree proofs;
   - `db.labels` and `db.relationshipTypes` ([`procedure_rows/mod.rs` L223-L270](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/procedure_rows/mod.rs#L223-L270); `db.propertyKeys` always walks).

   It returns false under a mask, so each of these falls back to a scan. Counts becoming scans is the regression users would notice first.
7. **Catalog.** `has_label` and `has_rel_type` answer from the rule's lists, never from the committed catalog, which keeps every name it ever held ([`overlay/catalog.rs` L39-L52](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/catalog.rs#L39-L52)). Unknown-property-key warnings ([`statement_notifications.rs` L27-L51](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/statement_notifications.rs#L27-L51)) are suppressed, because the interner holds keys that only hidden nodes carried.
8. **Search.**
   - Candidates come from `index_population`, whose relationship arm sweeps `all_rel_ids` ([`candidates/mod.rs` L261-L306](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/candidates/mod.rs#L261-L306)).
   - BM25's `N`, `df` and `avgdl` are computed over that population ([`fulltext/mod.rs` L12-L21](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/fulltext/mod.rs#L12-L21), [`corpus.rs` L192-L206](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/fulltext/corpus.rs#L192-L206)).
   - The corpus memo lives for one clause or call over one view ([`corpus.rs` L251-L253](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/fulltext/corpus.rs#L251-L253)).

   So masked enumerators give member-only scores and top-k windows. The matrix and companion vector paths read base rows behind `single_label_exact_view` ([`vector.rs` L305-L317](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/vector.rs#L305-L317)). Both have a per-row admission closure ([L356](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/vector.rs#L356), [L433](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/exec/vector.rs#L433)) that could take the mask later. The first step declines both paths under a view.
9. **Reads that skip all this.**
   - Inside the executor, `base()` exists for estimate-time readers ([`overlay/mod.rs` L133-L137](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/mod.rs#L133-L137)). We count 77 calls in 35 non-test executor files (largest: `exec/degree_count/mod.rs` 11, `exec/kernels/mod.rs` 6, the two `ms_bfs` kernels 8), plus 64 `self.base.` reads inside the overlay itself (`grep -rn '\.base()' relate/relate-executor/src` and `grep -rn 'self\.base\.' relate/relate-executor/src/overlay`, at 787c69e).
   - Outside `ExecGraph`: the planner statistics, the Vortex store, the vector paths and the pull-identity check outside a transaction.

   A runtime mask cannot make a call site fail to compile, but replacing `base()` with a few named accessors (estimate only, statistics window, masked walk) would force one review per site. This audit is most of the work.

### 2.4 The contract, and what it leaves out

Let stores S and S′ differ only outside view V, with the same id for every member. Through V, every statement must give byte-identical rows, counts, aggregates, search scores, catalog answers, warnings and errors on both.

Outside the contract:
- **Stored ids.** `id()` and `elementId()` return them, and gaps between member ids bound how many hidden elements exist.
- **Timing.** A masked scan still walks the whole store, and `adj_len` is unfiltered on purpose ([`overlay/adjacency.rs` L57-L73](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate-executor/src/overlay/adjacency.rs#L57-L73)).
- **Timeout and memory-limit errors.** The default 30 s budget gives a yes or no signal.
- **Opening the file without a view.**

This fits keeping a cooperative agent inside its part of the graph, not resisting a hostile reader with unlimited queries.

### 2.5 Audit and surfaces

`ResultStamp` ([`gate.rs` L60-L67](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/gate.rs#L60-L67)) gains the view name and revision. The MCP and HTTP envelopes and Bolt SUCCESS carry it only when a view is bound.

With MCP stdio, the parent chooses the view as it chooses the database path. `get_schema` opens its connection from the handle and runs `db.labels`, counts and sampled matches ([`schema.rs` L48-L132](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-mcp/src/schema.rs#L48-L132)), so all of its reads go through the mask. Under a view, `read_cypher` still classifies each statement first with `Connection::classify` ([`connection/plan.rs` L33-L41](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/connection/plan.rs#L33-L41)), the plan-only path `EXPLAIN` uses, and the envelope carries that plan and its notifications ([`tools.rs` L22-L31](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-mcp/src/tools.rs#L22-L31), [L767-L784](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-mcp/src/tools.rs#L767-L784)). Under a view the envelope omits the plan and drops the plan-derived notifications, such as `EagerAggregation`, whose text quotes a row estimate the planner took from whole-store statistics ([`plan_node/notifications.rs` L236-L249](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/plan_node/notifications.rs#L236-L249)). The HTTP `READ` gate classifies the same way ([`tx.rs` L158](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-http/src/tx.rs#L158)), so it needs the same rule. HTTP and Bolt apply one view per process to every request.

## 3. Where it would go

Besides the places linked in section 2: the open option beside `safe_mode` ([`lib.rs` L373-L379](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/lib.rs#L373-L379)), the view gate in `gates_classify_under_guard` ([`gate.rs` L230-L331](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/relate/relate/src/gate.rs#L230-L331)), the CLI flag ([`serve_args.rs` L549-L552](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-cli/src/serve_args.rs#L549-L552), [`serve_cmd.rs` L378-L395](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-cli/src/serve_cmd.rs#L378-L395)) and Python `connect` ([`relate/__init__.py` L169-L174](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-python/python/relate/__init__.py#L169-L174)) with the native `Database` it opens ([`relate-python/src/lib.rs` L483-L498](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/surfaces/relate-python/src/lib.rs#L483-L498)).

## 4. Tests

**Differential.** This is a `proptest` over small graphs and rules. Build an oracle store from members found by a plain breadth-first search in the test, independent of the mask code, and seed its catalog with the rule's labels and types. Then run the same generated reads through the view and on the oracle. Compare multisets by a key property, and compare full-text and vector scores exactly.

**Non-interference, the main oracle.** S′ is S plus hidden canaries, allocated after every member so member ids match:
- unique labels, keys, values and text;
- nodes with a listed label that fail `where`;
- unlisted labels on members;
- hidden relationships to members;
- a hidden node on the only short path between two members.

Counts, aggregates, degree forms, `labels(n)`, `keys(n)`, `db.labels()`, `db.propertyKeys()`, `get_schema`, seeks on canary values, path forms, `SEARCH` and `COMBINE` with canary text, canary id lookups and every refused form must give byte-identical output on S and S′ through V.

Pin that a hidden label warns like a never-seen one, and that a hidden procedure fails like a missing one.

**Persistence and surfaces.** A WAL and snapshot round trip on the Native and Memory VFS; an old binary does not drop views; `--view` without `--read-only`, a Bolt RUN with mode `"w"`, and `--view` with Vortex are all refused.

**Cost.** The query-latency suite with no view, a view admitting everything, and a view of about 10% of the graph; mask build time at 100k and 1M nodes; count statements and the per-hop bit test measured on their own.

## 5. Prior art

We maintain Edgewise, a read layer for agents on relate-db 1.6.0. It approximates a view outside the engine: a region node linked to each member in the same `.rl`, a join in each fixed query template, and a second id check in the host. Two things could not be done there. BM25 statistics count every node in the index, so search needed an in-memory copy of the members. And the host had to forbid arbitrary Cypher, because one statement without the join reads everything. We can share the test harness.

## 6. Open questions

1. Does a process-bound view with no identity fit the scope in `docs/limitations.md`? If not, what smaller form would?
2. Per-label property lists: a later step, or never?
3. Membership per snapshot, as proposed, or materialized? What rebuild cost per commit is acceptable on a followed store?
4. Starts: label, property and values, or an embedded `MATCH`?
5. Exclusion by reach ("never enter anything reachable from X"): in the rule, or left to `where`?
6. A relationship between two members: visible in both directions, or only in the directions the rule walks?
7. Plans and counts under a view: are refusal and scans acceptable at first, with view-local statistics later?
8. Which procedures and `SHOW` forms should be audited first for the allowlist?

On writes, we propose never. Uniqueness checks, `MERGE` and the connected-node delete check ([ADR-0760](https://github.com/relatedb/relate/blob/787c69e99e4f323b7abe79de79ccd066aa63cd54/docs/adr/0760-delete-connected-node-check-at-write-boundary.md)) all answer from hidden data.
