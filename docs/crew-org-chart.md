# The crew org chart

The idea is [crew-org-chart](https://github.com/jexp/relate-ideas/blob/main/Project/crew-org-chart.md)
in jexp/relate-ideas: model a team of agents as a graph of roles, tools, models and data, so "who may call
what, with which budget" is a policy query, and what a crew was *granted* against what it *exercised* is
a diff query.

Edgewise builds it on what already binds an agent here. `edgewise crew import` gives each role of a crew
its own agent identity and a grant: a Ratchet token pinned to one scope, to the region that scope stored
in the store, and to an expiry. The gate checks that grant on every MCP call, and every call leaves a
receipt in a hash chain. The org chart is drawn from the grants into the ledger (`ledger.rl`), the
Relate graph the receipts are already mirrored into. Both halves of the diff sit in one file, and one
Cypher statement joins them.

One rule holds throughout: **the org chart describes and indexes; the gate enforces.** No command here
changes what a region or a grant means. Where the chart and the gate could disagree, the command shows
both, and the gate wins.

```mermaid
flowchart LR
    subgraph ledger ["ledger.rl: one Relate graph"]
        chart["org chart<br/>(:Role)-[:MAY_USE_TOOL]->(:Tool)<br/>(:Role)-[:MAY_READ_DATA]->(:Data)"]
        receipts["receipts<br/>(:Walk)-[:STEP]->(:Step)<br/>(:Entry)"]
    end
    folder["crew folder<br/>agents.yaml, crew.jsonc<br/>or team.json<br/>+ edgewise-crew.toml"] -- "edgewise crew import" --> grants["per role: an identity<br/>and a grant (token pinned to<br/>scope, region, expiry<br/>and any budget)"]
    grants -- "drawn from the grants" --> chart
    agent["CrewAI, LangGraph<br/>or AutoGen agent"] -- "MCP over stdio" --> serve["edgewise serve<br/>with the role's grant"]
    grants --> serve
    serve -- "the gate and the budget,<br/>on every call" --> chain["audit.jsonl<br/>hash chain"]
    chain -- "edgewise ledger sync" --> receipts
    owner["the owner:<br/>crew who-can-read<br/>crew can, crew drift,<br/>crew budgets"] -- "Cypher" --> ledger
```

## Run it

```bash
bash examples/crew-org-chart/run.sh
```

It needs the main README's setup first: the environment active, and `edgewise demo` run once so that
`data/demo-v2.rl` exists. run.sh names its scratch folder on its last line (set `WORK=<folder>` before it
to choose one). The commands below that take no `--home` run on the home it leaves behind once you
`export EDGEWISE_HOME=$WORK/home`.

The worked example ([examples/crew-org-chart](../examples/crew-org-chart/README.md)) imports a CrewAI
crew of three onto world v2 (`data/demo-v2.rl`), puts each role to work through `edgewise serve` and
asks the three questions. It works on a copy of the store, with a home of its own. Three runs in a row on
Dec 10 took 45.5 s to 46.6 s each on a 16-core VM shared with other jobs
([the three runs](../bench/results/crew-example-timing-2026-12-10/README.md)).

**The example's walks are scripted, not model runs.** Each role makes MCP calls chosen in advance, through
the same server its printed config starts. No llm runs. The receipts they leave are real, because every
call goes through the gate.

Every output on this page is real: from a run of the example on Dec 9 (its scratch folder shortened to `$WORK`), from commands
run on the home it left behind, or, for the live framework checks, AutoGen and budgets per tool and per
model, from the same crew imported in a scratch folder of its own (also shortened to `$WORK`). Every
command prints the Cypher it ran, on the ledger or on the store, exactly as Relate ran it (1.5.0 when this page was recorded; the budget statements, which now count
with `COUNT {}`, were printed again on 1.6.0): its
parameters are written in as literals, so a statement on the ledger can be pasted into `edgewise ledger
query` as it is. A test runs every printed statement again
(`test_every_printed_statement_runs_as_printed`).

## Every requirement, and where it is met

Each sentence of the idea that asks for something has a row: its "What", its "Why RelateDB" and its
"What it needs". "Met" means it is built as the idea says. "Met, differently" means the need is met in
another way, and the row says how and why. Every command, statement and test named here exists and runs:
a test parses this table and checks it (`test_every_requirement_has_a_row_with_its_command_cypher_and_test`).

| # | The idea asks for | Here | Command | Cypher | Test |
|---|---|---|---|---|---|
| 1 | "Role, Tool, Model, and Data nodes" | Met. Drawn into the ledger from the grants on import, under a `Crew` node. A `Model` is drawn when the crew's config names an llm. | `edgewise crew import`, `edgewise crew show` | `MATCH (n) WHERE n:Role OR n:Tool OR n:Data OR n:Model RETURN labels(n)[0] AS label, count(*) AS nodes` | `test_the_org_chart_says_what_the_grants_enforce` |
| 2 | "edges for `:MAY_USE_TOOL`, `:REPORTS_TO`, `:MAY_READ_DATA`, `:SUPERVISES`" | Met, with `IN_CREW` and `USES_MODEL` beside them. | `edgewise crew show` | `MATCH (:Role)-[x]->() RETURN type(x) AS link, count(*) AS links ORDER BY link` | `test_the_org_chart_says_what_the_grants_enforce` |
| 3 | "each carrying constraints (budget, rate limits, time windows) as properties" | Met. `MAY_USE_TOOL` carries a tool's calls per sliding window (`max_calls`, `per`) and its UTC hours (`hours`); `USES_MODEL` carries the model pool's `max_calls`, `max_chars` and `per`; `MAY_READ_DATA` carries the read limits per question; `MAY_USE_TOOL` and `MAY_READ_DATA` also carry `expires`. Each is read from the signed grant, never from the crew's files. | `edgewise crew import`, `edgewise crew budgets` | `MATCH (r:Role)-[u:MAY_USE_TOOL]->(t:Tool) WHERE u.max_calls IS NOT NULL OR u.hours IS NOT NULL RETURN r.name AS role, t.name AS tool, u.max_calls AS calls, u.per AS per, u.hours AS hours ORDER BY role, tool` | `test_the_chart_reads_the_budgets_from_the_grants`, `test_the_org_chart_says_what_the_grants_enforce` |
| 4 | "which roles can reach the payment tool?" is "a traversal through supervision chains" | Met. The example has no payment tool, so `walk` stands in. | `edgewise ledger query` | `MATCH (boss:Role)-[:SUPERVISES*0..]->(r:Role)-[:MAY_USE_TOOL]->(:Tool {name: 'walk'}) RETURN boss.name AS role, collect(r.name) AS reaches_walk_through ORDER BY role` | `test_the_governance_queries_answer_as_printed` |
| 5 | "who can read customer data" is "a policy query" | Met, for a node, a label or a project. | `edgewise crew who-can-read` | printed by the command: `MATCH (g:EwRegion)-[s:SEES]->(n ...)` on the store, then the roles on the ledger ([section 3](#3-a-policy-check-before-dispatch)) | `test_who_can_read_is_who_can_see_for_every_node_and_every_role` |
| 6 | "which agents share an over-budget tool" "joins usage edges to budget edges" | Met. A tool's budget is per role, so a role is over budget on a tool when it has used up the tool's calls in the window. The statement joins each role's receipts to its budget on `MAY_USE_TOOL`, and the used-up tool to every other role granted it. A model pool is a budget that roles share outright: `crew budgets` shows its calls and characters against all of them. | `edgewise crew budgets` | printed by the command: `MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[u:MAY_USE_TOOL]->(t:Tool) ... WITH c, r, u, t, used WHERE used >= u.max_calls OPTIONAL MATCH (other:Role)-[:MAY_USE_TOOL]->(t) ...` ([budgets](#budgets-per-tool-and-per-model)) | `test_crew_budgets_reports_what_the_guard_counts`, `test_every_budget_statement_runs_as_printed` |
| 7 | "The same graph is documentation, enforcement source, and audit target" | Met, differently. The chart (documentation) and the receipts (audit target) are one graph, `ledger.rl`. The enforcement source is the signed grant: the chart is drawn from it and redrawn when it changes, and the budget check runs on a graph built from the same grant. A chart edited by hand cannot widen what a role may do. | `edgewise crew show`, `edgewise crew drift` | the join of chart and receipts in `crew drift`: `MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[g:MAY_READ_DATA]->(d:Data) ... OPTIONAL MATCH (w:Walk {agent: r.agent, store: d.store})-[s:STEP]->(e:Step) WHERE w.grant IN r.tokens ...` | `test_an_edited_chart_is_written_again_from_the_grants`, `test_a_revoked_grant_shows_at_once` |
| 8 | "a runtime policy check is `MATCH` before dispatch" | Met. Before every call of a role with a budget, `edgewise serve` runs one Cypher statement on the role's in-memory Relate graph, and a refusal is a receipt. Ratchet's gate and the walker's region are checked too. | `edgewise serve` (on every call); `edgewise crew can` asks the gate and the region without a call | the guard's statement, `MATCH (r:Role) OPTIONAL MATCH (r)-[u:MAY_USE_TOOL]->(:Tool {name: $tool}) ...` ([section 3](#3-a-policy-check-before-dispatch)) | `test_n_calls_pass_the_next_is_refused_and_the_window_slides`, `test_every_decision_matches_a_model_of_the_log` |
| 9 | "every actual call is an edge appended to the WAL" | Met, differently. Every call, allowed, refused or over budget, appends a line to the home's hash chain (`audit.jsonl`) as it happens. `ledger sync` mirrors each line as an `Entry` with a `NEXT` edge from the one before, and each walker call as a `STEP` edge from its `Walk`. The chain, not Relate's own write-ahead log, is the record, because it is hash-linked and checkable without Relate. | `edgewise ledger sync`, `edgewise audit verify` | `MATCH (p:Entry)-[:NEXT]->(e:Entry) WHERE e.decision IS NOT NULL RETURN e.line AS line, e.agent AS agent, e.tool AS tool, e.decision AS decision ORDER BY line` | `test_a_ledger_with_a_crew_passes_ledger_check_and_ratchet`, `test_refusals_reach_the_ledger_and_every_check_still_passes` |
| 10 | "*granted* policy vs. *exercised* policy is a diff query" | Met. One statement over the chart and the receipts. | `edgewise crew drift` | printed by the command ([section 4](#4-call-logging-the-diff-and-budgets)) | `test_drift_counts_what_the_ratchet_counts`, `test_drift_from_a_ledger_alone` |
| 11 | "The policy engine is just Cypher", "evaluated at in-memory speed so a pre-dispatch check costs effectively nothing" | Met, and measured. The budget check is one statement on an in-memory graph. Its time grows with the calls in the window: a median of 1.92 ms with none, 3.48 ms with 100, 17.60 ms with 1,000 and 204.26 ms with 10,000 (one run on Dec 10, on a 16-core VM shared with other jobs). | `PYTHONPATH=src python tests/bench_budget_check.py` | the guard's statement, as in row 8 | timing only, not a pass or fail test: `tests/bench_budget_check.py` |
| 12 | "Embedded in the crew orchestrator process", "not an external OPA server" | Met, differently. Relate runs inside `edgewise serve`, the process the crew's own MCP client starts over stdio, one per role. No policy server runs. It is not inside the crew's own Python process. The grant that server checks is signed, so the crew's code cannot widen it. | `edgewise crew config` | none: this is where the check runs, not a query | `test_configs_start_edgewise_serve_with_the_roles_own_grant`, `test_the_printed_configs_run_as_pasted` |
| 13 | "WAL history makes every grant and every actual call durable and ordered", "the audit trail *is* the write-ahead log" | Met, differently. Every call is durable and ordered in `audit.jsonl`, each line holding the hash of the one before. `edgewise audit verify` checks the chain, then that the ledger equals it line by line. Grants are not lines in the chain: each is a signed file, and every receipt carries the id of the token it ran under. | `edgewise audit verify` | `MATCH (e:Entry) WHERE NOT EXISTS { MATCH (e)-[:NEXT]->() } RETURN e.line AS last_line, e.entry_hash AS head` | `test_any_mix_of_chart_and_chain_fails_the_check` |
| 14 | "A `:memory:` clone of the org chart serves each crew as its private view" | Met, differently. Each role's server holds its own `relate.connect(":memory:")` graph in the chart's shape, built from its own verified grant rather than copied from `ledger.rl`, so an edited chart cannot reach it. It is one view per role, not per crew; roles that share a model pool see each other's calls through the home's one audit chain. | `edgewise serve` | the view: `(:Role)-[:MAY_USE_TOOL]->(:Tool)`, `(:Role)-[:USES_MODEL]->(:Model)`, `(:Call)-[:UNDER]->(:Token)` | `test_a_model_pool_is_shared_across_grants_and_servers`, `test_a_budget_edited_removed_or_added_fails_verification` |
| 15 | "the C ABI / Python binding plus MCP stdio make the policy store reachable from any framework without rewiring them" | Met for the Python binding and MCP over stdio, the only two Edgewise uses. Each framework gets a block to paste; none is rewired. The C ABI is not used. | `edgewise crew config --for autogen` (or `crewai`, `langgraph`) | none: config text | `test_the_printed_configs_run_as_pasted`, `test_the_printed_autogen_block_runs_as_pasted`; run once against the real frameworks: `tests/live_crewai_check.py`, `tests/live_langgraph_check.py`, `tests/live_autogen_check.py` |
| 16 | "A crew schema: Role/Tool/Model/Data nodes; MAY_USE/REPORTS_TO/SUPERVISES/MAY_READ edges with budget and constraint properties" | Met: rows 1, 2 and 3. | `edgewise crew import` | as in rows 1 to 3 | `test_the_org_chart_says_what_the_grants_enforce`, `test_the_chart_reads_the_budgets_from_the_grants` |
| 17 | "Framework adapters: translate CrewAI/AutoGen/LangGraph team configs into the graph on load (CrewAI's config-to-graph mapping is the first target)" | Met for all three: CrewAI in both its layouts, AutoGen's saved team, and LangGraph through `edgewise-crew.toml`. | `edgewise crew import` | printed by the command: `MATCH (c:Crew)<-[:IN_CREW]-(r:Role) ...` ([section 2](#2-framework-adapters)) | `test_crewais_json_first_layout_draws_the_same_chart`, `test_the_example_crew_as_an_autogen_team_draws_the_same_chart`, `test_a_langgraph_crew_needs_no_agents_yaml_and_names_its_llm` |
| 18 | "A policy-check hook: MATCH-before-dispatch enforcement in at least one runtime" | Met: row 8, in `edgewise serve`. | `edgewise serve` | as in row 8 | `test_n_calls_pass_the_next_is_refused_and_the_window_slides`, `test_why_is_checked_like_every_other_tool` |
| 19 | "Call-logging edges appended to the WAL during runs" | Met, differently: row 9. | `edgewise ledger sync` | as in row 9 | `test_a_ledger_with_a_crew_passes_ledger_check_and_ratchet` |
| 20 | "granted-vs-exercised diff queries as the report" | Met: row 10. | `edgewise crew drift` | as in row 10 | `test_drift_counts_what_the_ratchet_counts` |
| 21 | "budget accounting as edge properties updated per call (or derived from the Agent Trace Warehouse's spans)" | Met, differently: derived per call from the receipts, the idea's second way, with the receipts standing in for spans. Before each call the guard counts the calls in its window; `crew budgets` shows what each role used and has left. Nothing is written in place on an edge, so a count cannot drift from the receipts. | `edgewise crew budgets` | printed by the command: per tool, `... OPTIONAL MATCH (x:Entry) WHERE x.decision = 'RESULT' AND x.tool = t.name AND x.grant IN r.tokens ... RETURN count(x) AS used ...`; per pool, `... RETURN count(x) AS calls, coalesce(sum(x.chars), 0) AS chars` ([budgets](#budgets-per-tool-and-per-model)) | `test_crew_budgets_reports_what_the_guard_counts`, `test_each_row_counts_only_its_own_refusals`, `test_the_window_frees_the_calls_and_the_report_follows` |

## What the idea needs, item by item

The idea's "What it needs" list has four items. Each one is below, with the command that does it, its
Cypher and its output.

### 1. A crew schema

> Role/Tool/Model/Data nodes; MAY_USE/REPORTS_TO/SUPERVISES/MAY_READ edges with budget and constraint
> properties

```mermaid
flowchart LR
    C["(:Crew)<br/>name, framework,<br/>folder, digest, store"]
    R["(:Role)<br/>crew, name, agent, role, goal,<br/>status, grant, tokens, tasks"]
    B["(:Role)<br/>its supervisor"]
    T["(:Tool)<br/>name"]
    D["(:Data)<br/>store, region, members, labels,<br/>links, start, depth, digests"]
    M["(:Model)<br/>name"]
    R -- IN_CREW --> C
    R -- REPORTS_TO --> B
    B -- SUPERVISES --> R
    R -- "MAY_USE_TOOL<br/>{grant, expires, expires_ms,<br/>max_calls, per, per_ms, hours}" --> T
    R -- "MAY_READ_DATA<br/>{grant, scope, scope_digest, expires, expires_ms, depth,<br/>max_items_per_session, max_chars_per_session,<br/>max_hops_per_session, max_items_per_call}" --> D
    R -.->|"USES_MODEL {pool, max_calls, max_chars, per, per_ms}<br/>only when the config names an llm"| M
```

Every permission and limit on the chart is read from what is enforced, never from the crew's own config.
Only descriptions come from the crew's files: a role's `role`, `goal` and tasks, who reports to whom, and
which llm each role names. Nothing enforces those.

| On the chart | Read from | Enforced by |
|---|---|---|
| `MAY_USE_TOOL` to each `Tool` | the tool caveat of the role's signed token | the gate (Ratchet), on every call |
| `MAY_READ_DATA` to `Data` | the region the token's scope stored in the store, less what a fence or the sync holds back: what the walker serves | the walker, which serves members only |
| `max_items_per_session`, `max_chars_per_session`, `max_hops_per_session`, `max_items_per_call`, `depth` | the `[limits]` and `[region]` of the scope text the token pins by digest | the walker, per question and per call |
| `max_calls`, `per` (and `per_ms`, the window in milliseconds), `hours` on `MAY_USE_TOOL` | the budget the token pins by digest: calls per sliding window, and UTC hours | the budget check before dispatch, on every call |
| `pool`, `max_calls`, `max_chars`, `per` and `per_ms` on `USES_MODEL` | the same budget: the model pool every role on that llm shares | the same check, which also caps what a call may return |
| `expires` and `expires_ms` on `MAY_USE_TOOL` and `MAY_READ_DATA` | the token's expiry | the gate |
| `Role.status` | the grant's state: active, expired, revoked, invalid or missing | the gate |
| `Role.tokens` | the grant's token chain: the ids its receipts carry | nothing: it is the join key for the diff |
| `REPORTS_TO`, `SUPERVISES` | `reports_to` in `edgewise-crew.toml` | nothing: it describes the crew |
| `USES_MODEL` to `Model` | the agent's `llm` in its config | nothing: Edgewise never sees the crew's llm (only the budget on the edge is enforced) |

The idea's "budget and constraint properties" are, here, what Edgewise enforces: calls per tool in a
sliding window (a rate limit), the UTC hours a tool is open (a time window), a model pool's calls and
characters, the scope's read limits per question, and the token's expiry. Budget properties appear only
on a role whose grant pins a budget ([Budgets per tool and per model](#budgets-per-tool-and-per-model)).
There is no money property, because nothing here sees a price (see
[What is not covered](#what-is-not-covered)). A `Model` node is drawn only when an agent's config names
its llm; the example's CrewAI agents name none, so its chart has no `Model`.

What the example's import drew:

```text
$ edgewise ledger query "MATCH (n) WHERE n:Crew OR n:Role OR n:Tool OR n:Data OR n:Model
RETURN labels(n)[0] AS label, count(*) AS nodes ORDER BY label"
label  nodes
Crew   1
Data   3
Role   3
Tool   5

$ edgewise ledger query "MATCH (:Role)-[x]->() RETURN type(x) AS link, count(*) AS links ORDER BY link"
link           links
IN_CREW        3
MAY_READ_DATA  3
MAY_USE_TOOL   12
REPORTS_TO     2
SUPERVISES     2
```

qa's data edge, with the limits the walker holds qa to and the region it may read:

```text
$ edgewise ledger query "MATCH (r:Role {name: 'qa'})-[g:MAY_READ_DATA]->(d:Data)
RETURN g.max_items_per_session AS items, g.max_chars_per_session AS chars, g.max_hops_per_session AS hops,
       g.max_items_per_call AS per_call, substring(g.expires, 0, 10) AS expires,
       d.region AS region, d.members AS members, d.start AS start, d.depth AS depth"
items  chars  hops  per_call  expires     region           members  start                           depth
25     12000  8     10        2027-01-08  qa@af1dd51c2eda  832      ['Project:LNT', 'Project:QRY']  2
```

contractor's tool edges: each carries the grant it comes from and that grant's expiry, 28 days out.

```text
$ edgewise ledger query "MATCH (r:Role {name: 'contractor'})-[u:MAY_USE_TOOL]->(t:Tool)
RETURN t.name AS tool, u.grant = r.grant AS same_grant, substring(u.expires, 0, 10) AS expires ORDER BY tool"
tool    same_grant  expires
answer  True        2027-01-06
find    True        2027-01-06
```

`edgewise crew show` prints the whole chart, one row per role (the same table `crew import` ends with,
shown in [the example](../examples/crew-org-chart/README.md#the-import)).

**The chart stays true.** Before every `crew` command, each crew's chart is read back from the ledger and
compared with what its record, its live grants and the store say now. If anything differs (an expiry
passed, a grant was revoked or narrowed, someone edited the ledger by hand), that crew's chart is written
again from them, in one transaction. Tests: `test_a_revoked_grant_shows_at_once`,
`test_an_edited_chart_is_written_again_from_the_grants`, `test_a_narrowed_grant_counts_as_unchanged`.

**Half-made nodes are refused.** Each org label has a node key, so Relate itself refuses a `Role` without
its crew and name, or a `Data` node without its store and region:

```text
$ edgewise ledger query "SHOW CONSTRAINTS"
id  name         type                             entityType    labelsOrTypes  properties           ownedIndex   propertyType  enforcedLabel
0   crew_name    NODE_KEY                         NODE          ['Crew']       ['name']             crew_name
0   data_key     NODE_KEY                         NODE          ['Data']       ['store', 'region']  data_key
0   model_name   NODE_KEY                         NODE          ['Model']      ['name']             model_name
0   role_key     NODE_KEY                         NODE          ['Role']       ['crew', 'name']     role_key
0   tool_name    NODE_KEY                         NODE          ['Tool']       ['name']             tool_name
```

(The org chart's five, of the ledger's constraints; the chain's own are left out.)

**The chart never mixes into the chain.** The receipts in the same file are evidence, so the ledger's
check (`ledger.check`, which `edgewise audit verify`, `edgewise ratchet` and `crew drift` run before they
read the ledger) fails on any link between an org node and a chain node (`Ledger`, `Entry`, `Step`, `Walk`,
`Ref`, `Project`), and on any node that carries labels of both. A ledger with a crew imported, walked and synced
passes that check and `ratchet` unchanged.
Tests: `test_any_mix_of_chart_and_chain_fails_the_check`, `test_a_ledger_with_a_crew_passes_ledger_check_and_ratchet`,
and the ledger's own tests in `tests/test_ledger.py`.

### 2. Framework adapters

> translate CrewAI/AutoGen/LangGraph team configs into the graph on load (CrewAI's config-to-graph mapping
> is the first target)

`edgewise crew import <folder>` reads the crew where its framework keeps it:

- **CrewAI, classic layout:** `config/agents.yaml` and `config/tasks.yaml`, the layout CrewAI's
  `@CrewBase` loads (`crewai create crew --classic`).
- **CrewAI, JSON-first layout:** `crew.jsonc` and `agents/<name>.jsonc`, what `crewai create crew` writes
  as of CrewAI 1.15.50 (comments and trailing commas read as CrewAI reads them). The same crew in either
  layout draws the same chart (`test_crewais_json_first_layout_draws_the_same_chart`).
- **AutoGen:** `team.json`, a team saved the way AutoGen 0.4 and later saves one:
  `team.dump_component()`, written out as JSON. Its docs give the same format for teams loaded into
  AutoGen Studio. Set `framework = "autogen"`, or let the import find `team.json`. The reader was checked
  against autogen-agentchat 0.7.5, and five real dumps from it are the test fixtures.
- **LangGraph:** a LangGraph graph has no team file to read, so `edgewise-crew.toml` names the agents
  itself (`framework = "langgraph"`, and per agent its `role`, `goal` and `llm`).

Beside it, one small file says what the framework's config cannot: per agent, the scope file it reads
through, who it reports to, how long its grant lives and, when narrower than the read tools, which tools
it may call. What an agent may read always comes from the scope, never from `agents.yaml`.

| In CrewAI's files | In an AutoGen `team.json` | On the org chart |
|---|---|---|
| an agent's key (`product`) | a participant's `config.name` | a `Role`, and an agent identity of its own (the key in lower case, with `_` as `-`, unless `agent =` says otherwise) |
| `role`, `goal` | `config.description`, `config.system_message` | `Role.role`, `Role.goal` |
| a task's `agent` | nothing: AutoGen has no tasks | `Role.tasks` |
| `llm` | `config.model_client.config.model` | `USES_MODEL` to a `Model` |
| (the layout) | the team's `provider`, such as `RoundRobinGroupChat` | the crew record's layout |
| `scope` (edgewise-crew.toml) | the same | a grant pinned to the scope, and `MAY_READ_DATA` to its `Data` with its limits |
| `tools` (edgewise-crew.toml) | the same | the token's tool caveat, and `MAY_USE_TOOL` to each `Tool` |
| `expires` (edgewise-crew.toml) | the same | the token's expiry |
| `reports_to` (edgewise-crew.toml) | the same | `REPORTS_TO`, and `SUPERVISES` the other way |
| `budget`, `[models]` (edgewise-crew.toml) | the same | a budget pinned in the token, and its properties on `MAY_USE_TOOL` and `USES_MODEL` ([budgets](#budgets-per-tool-and-per-model)) |

Nothing else in `team.json` is read. No `model_client` field other than the model's name is kept, so no
key reaches the record or the chart (AutoGen masks the `api_key` it dumps anyway;
`test_no_key_or_other_model_client_field_is_kept`).

The first import issues the grants and draws the chart:

```text
$ edgewise crew import examples/crew-org-chart --store $WORK/demo-v2.rl --config none
product-crew: a crewai crew of 3 agents, on $WORK/demo-v2.rl

  role        plan  why
  contractor  add   new
  product     add   new
  qa          add   new

Issued 3 grants, revoked 0. The crew's record: $WORK/home/crews/product-crew.json

The org chart ($WORK/home/ledger.rl):

  crew          role        agent       reports_to  grant   tools                          nodes  labels                          items  chars   hops  expires     llm
  product-crew  contractor  contractor  product     active  answer, find                   46     Doc, Project                    20     8,000   6     2027-01-06  -
  product-crew  product     product     -           active  answer, find, path, walk, why  1,055  Decision, Doc, Project, Ticket  25     12,000  8     2027-01-08  -
  product-crew  qa          qa          product     active  answer, find, path, walk, why  832    Commit, Project, Ticket         25     12,000  8     2027-01-08  -

Cypher (ledger):
  MATCH (c:Crew)<-[:IN_CREW]-(r:Role) WHERE c.name IN ['product-crew']
  OPTIONAL MATCH (r)-[:REPORTS_TO]->(boss:Role)
  OPTIONAL MATCH (r)-[g:MAY_READ_DATA]->(d:Data)
  OPTIONAL MATCH (r)-[:USES_MODEL]->(m:Model)
  RETURN c.name AS crew, r.name AS role, r.agent AS agent, boss.name AS reports_to, r.status AS grant,
         COLLECT { MATCH (r)-[:MAY_USE_TOOL]->(t:Tool) RETURN t.name ORDER BY t.name } AS tools,
         d.members AS nodes, d.labels AS labels, g.max_items_per_session AS items,
         g.max_chars_per_session AS chars, g.max_hops_per_session AS hops,
         substring(g.expires, 0, 10) AS expires, m.name AS llm
  ORDER BY crew, role
```

**A re-import is idempotent, and shows its plan first.** With contractor given `walk` and a 60-day grant, in a
copy of the folder (`my-crew`):

```text
$ edgewise crew import my-crew --store $WORK/demo-v2.rl --config none
product-crew: a crewai crew of 3 agents, on $WORK/demo-v2.rl

  role        plan    why
  contractor  change  its tools changed to find, walk, answer; its lifetime changed to 60d
  product     keep    -
  qa          keep    -

Nothing was changed. Run again with --yes to apply this plan.
--yes also revokes the grant contractor holds now and issues the new one.
```

Only `--yes` applies it, and only `--yes` revokes a grant: the one a changed role holds, or the grant of
a role that left the crew. The same import run again prints `Nothing to change`. Tests:
`test_reimport_is_idempotent`, `test_a_changed_crew_is_planned_and_applied_only_with_yes`,
`test_a_first_import_over_a_grant_it_did_not_issue_asks_for_yes`.

**Every refusal is one sentence that names the agent and the fix**, and nothing is issued before it:

```text
$ edgewise crew import no-table --store $WORK/demo-v2.rl --config none
The agent contractor in config/agents.yaml has no [agents.contractor] table in edgewise-crew.toml: add one with its scope file.

$ edgewise crew import loop --store $WORK/demo-v2.rl --config none
The agents contractor -> product -> contractor report to each other in a circle: break it in edgewise-crew.toml.

$ edgewise crew import other-store --store $WORK/demo-v2.rl --config none
The scope contributor of the agent qa does not fit this store (scope contributor names the label 'Repo', which is not in the schema): fix contributor.toml or import the crew on the store it was written for.
```

The tests hold every refusal to one sentence (`test_every_refusal_is_one_sentence_naming_the_fix`,
`test_every_json_first_refusal_is_one_sentence`).

**The same crew as an AutoGen team.** In a copy of the folder, `config/` is replaced by `team.json`: the
example's three agents in a `RoundRobinGroupChat`, dumped by autogen-agentchat 0.7.5
(`tests/fixtures/autogen/team-roundrobin.json`). `edgewise-crew.toml` says `framework = "autogen"` and
keys each agent by its name in the team. AutoGen needs that name to be a Python identifier, so a dash in a
CrewAI key becomes `_`:

```text
$ edgewise crew import my-team --store $WORK/demo-v2.rl --config none
product-crew: an autogen crew (RoundRobinGroupChat) of 3 agents, on $WORK/demo-v2.rl

  role        plan  why
  contractor  add   new
  product     add   new
  qa          add   new

Issued 3 grants, revoked 0. The crew's record: $WORK/home/crews/product-crew.json

The org chart ($WORK/home/ledger.rl):

  crew          role        agent       reports_to  grant   tools                          nodes  labels                          items  chars   hops  expires     llm
  product-crew  contractor  contractor  product     active  answer, find                   46     Doc, Project                    20     8,000   6     2027-01-06  gpt-4o-mini
  product-crew  product     product     -           active  answer, find, path, walk, why  1,055  Decision, Doc, Project, Ticket  25     12,000  8     2027-01-08  gpt-4o
  product-crew  qa          qa          product     active  answer, find, path, walk, why  832    Commit, Project, Ticket         25     12,000  8     2027-01-08  gpt-4o-mini
```

It is the CrewAI chart, role for role, with the llm each participant names
(`test_the_example_crew_as_an_autogen_team_draws_the_same_chart`). A `UserProxyAgent` is a person, not
an agent: it gets no role and no grant, and the import says so. A participant that is a team, or wraps one
(`SocietyOfMindAgent`), is refused, since one grant cannot stand for a team:

```text
$ edgewise crew import with-user --store $WORK/demo-v2.rl --config none
product-crew: an autogen crew (SelectorGroupChat) of 3 agents, on $WORK/demo-v2.rl
user is a UserProxyAgent, a person: it gets no role and no grant.
...

$ edgewise crew import with-nested --store $WORK/demo-v2.rl --config none
The participant inner_team in team.json wraps a team (SocietyOfMindAgent): list the agents of that team as participants instead, and import again.
```

Tests: `test_a_user_proxy_is_a_person_with_no_role_and_no_grant`, `test_the_swarm_imports`,
`test_a_nested_team_is_refused_naming_it_and_the_fix`, and, for AutoGen's own refusals,
`test_every_refusal_is_one_sentence_naming_the_fix` in `tests/test_crew_autogen.py`.

**Config to paste.** Without `--config none`, the import prints each role's client config: for CrewAI and
for LangGraph, or, for an AutoGen crew, for AutoGen. `edgewise crew config <crew>` prints it again, and
`--for crewai`, `langgraph` or `autogen` picks one. It is config text only: Edgewise installs no
framework. Each block starts `edgewise serve` over stdio with the role's own grant. The CrewAI
block for contractor is in [the example](../examples/crew-org-chart/README.md#use-it-from-crewai-or-langgraph);
the LangGraph one for qa:

```text
$ edgewise crew config product-crew --role qa --for langgraph

LangGraph, qa (langchain_mcp_adapters.MultiServerMCPClient over stdio):

# qa: QA for Exports and Mobile
from langchain_mcp_adapters.client import MultiServerMCPClient

client = MultiServerMCPClient(
    {
        "edgewise-qa": {
            "command": "edgewise",
            "args": [
                "serve",
                "--store",
                "$WORK/demo-v2.rl",
                "--grant",
                "$WORK/home/grants/qa.qa.world-v2-seed-7-scale-1.token",
                "--home",
                "$WORK/home",
            ],
            "transport": "stdio",
        },
    }
)
qa_tools = await client.get_tools(server_name="edgewise-qa")
```

The blocks follow these sources, read for this work:

- CrewAI's MCP adapter over stdio, `MCPServerAdapter(StdioServerParameters(...))`:
  [docs/edge/en/mcp/stdio.mdx](https://github.com/crewAIInc/crewAI/blob/main/docs/edge/en/mcp/stdio.mdx)
  and [crewai_tools/adapters/mcp_adapter.py](https://github.com/crewAIInc/crewAI/blob/main/lib/crewai-tools/src/crewai_tools/adapters/mcp_adapter.py).
- CrewAI's two agent layouts, JSONC and classic YAML:
  [docs/v1.15.50/en/concepts/agents.mdx](https://github.com/crewAIInc/crewAI/blob/main/docs/v1.15.50/en/concepts/agents.mdx).
- LangGraph's `MultiServerMCPClient` with a `"transport": "stdio"` connection:
  [langchain_mcp_adapters/client.py](https://github.com/langchain-ai/langchain-mcp-adapters/blob/main/langchain_mcp_adapters/client.py).
- AutoGen's saved teams, `dump_component()`:
  [Serializing Components](https://microsoft.github.io/autogen/stable/user-guide/agentchat-user-guide/serialize-components.html),
  and the same JSON for AutoGen Studio:
  [AutoGen Studio usage](https://microsoft.github.io/autogen/stable/user-guide/autogenstudio-user-guide/usage.html).
- AutoGen's `McpWorkbench(server_params=StdioServerParams(command, args, read_timeout_seconds))`:
  [autogen_ext.tools.mcp](https://microsoft.github.io/autogen/stable/reference/python/autogen_ext.tools.mcp.html).

CrewAI also accepts MCP servers natively (`Agent(mcps=[MCPServerStdio(...)])`, in
[docs/v1.15.50/en/mcp/overview.mdx](https://github.com/crewAIInc/crewAI/blob/main/docs/v1.15.50/en/mcp/overview.mdx));
the same `edgewise serve` command and arguments go there unchanged.

No framework is installed in Edgewise's environment, so a test runs each printed block as pasted, with
stand-ins for CrewAI's and LangGraph's classes and the real MCP SDK and `agents.yaml`, and checks each
framework is handed exactly the server the role's walks start (`test_the_printed_configs_run_as_pasted`;
for AutoGen, `test_the_printed_autogen_block_runs_as_pasted`).

The AutoGen block for contractor, from the AutoGen team above:

```text
$ edgewise crew config product-crew --role contractor --for autogen

AutoGen, contractor (autogen_ext McpWorkbench over stdio):

# contractor: Contractor for the Help center
from autogen_agentchat.agents import AssistantAgent
from autogen_ext.models.openai import OpenAIChatCompletionClient
from autogen_ext.tools.mcp import McpWorkbench, StdioServerParams

contractor_edgewise = StdioServerParams(
    command="edgewise",
    args=[
        "serve",
        "--store",
        "$WORK/demo-v2.rl",
        "--grant",
        "$WORK/home/grants/contractor.contractor.world-v2-seed-7-scale-1.token",
        "--home",
        "$WORK/home",
    ],
    read_timeout_seconds=60,
)
async with McpWorkbench(server_params=contractor_edgewise) as contractor_workbench:
    contractor = AssistantAgent(
        "contractor",
        model_client=OpenAIChatCompletionClient(model="gpt-4o-mini"),
        workbench=contractor_workbench,
        description="Contractor for the Help center",
        system_message="Answer from the Help center's docs and nothing else.",
    )
```

AutoGen's own classes were also run once against that server, outside the suite, in a throwaway venv
with autogen-agentchat and autogen-ext 0.7.5 (and mcp 1.30.0, since autogen-ext's MCP code needs mcp
below 2). `tests/live_autogen_check.py` opens the real `McpWorkbench` with the block's command and args,
lists the tools and calls `find`:

```text
$ /tmp/autogen-probe/venv/bin/python -I tests/live_autogen_check.py edgewise serve --store $WORK/demo-v2.rl --grant $WORK/home/grants/contractor.contractor.world-v2-seed-7-scale-1.token --home $WORK/home --text "help center refunds"
tools the role sees (5): find, walk, path, answer, why
find('help center refunds') is_error=False
session be64e852. Budget: 6 hops, 20 nodes, 8000 characters. Region: 46 nodes; Project, Doc; links IN_PROJECT in.
Doc:docs/help/contact-form-debugging.md | Debugging the contact form | body: How to find out why the contact form failed for one account. ...
...
```

(Five docs came back; the lines are cut here.) The server lists all five read tools to every role, as it
did before; the gate refuses a call outside the role's grant (see `crew can` below).

CrewAI's and LangGraph's own classes were run the same way, in two more throwaway venvs: crewai and
crewai-tools 1.15.51, and langchain-mcp-adapters 0.3.2 with langchain-core 1.9.3 (both on mcp 1.30.0 and
Python 3.13.5). `tests/live_crewai_check.py` opens the real `MCPServerAdapter` over
`StdioServerParameters`, and `tests/live_langgraph_check.py` the real `MultiServerMCPClient` with a
`"transport": "stdio"` connection, each with the command and args of a printed block. Neither needs a
model or a key. `--call` calls one more tool, to show what the framework hands its agent when the gate
refuses:

```text
$ /tmp/crewai-probe/venv/bin/python -I tests/live_crewai_check.py edgewise serve --store $WORK/demo-v2.rl --grant $WORK/home/grants/qa.qa.world-v2-seed-7-scale-1.token --home $WORK/home
tools the role sees (5): find, walk, path, answer, why
find({"text": "pricing decision for invoices"})
session d927192a. Budget: 8 hops, 25 nodes, 12000 characters. Region: 832 nodes; Project, Ticket, Commit; links IN_PROJECT in, DUPLICATES both, FIXES in.
Ticket:QRY-157 | PDF report is slow for large accounts | status: done | priority: medium | updated: 2026-11-18T13:37:00Z
Ticket:LNT-189 | Share sheet is slow for large accounts | status: backlog | priority: low | updated: 2026-03-30T02:38:00Z
Ticket:LNT-74 | Note editor is slow for large accounts | status: open | priority: high | updated: 2026-08-26T15:00:00Z
Ticket:QRY-240 | Report scheduler is slow for large accounts | status: backlog | priority: highest | updated: 2026-10-04T23:04:00Z
Ticket:QRY-83 | Report filter is slow for large accounts | status: done | priority: high | updated: 2026-08-13T14:35:00Z

$ /tmp/crewai-probe/venv/bin/python -I tests/live_crewai_check.py edgewise serve --store $WORK/demo-v2.rl --grant $WORK/home/grants/contractor.contractor.world-v2-seed-7-scale-1.token --home $WORK/home --text "help center refunds" --call walk '{"node": "Doc:docs/help/help-widget-limits.md"}'
tools the role sees (5): find, walk, path, answer, why
find({"text": "help center refunds"})
session c209945a. Budget: 6 hops, 20 nodes, 8000 characters. Region: 46 nodes; Project, Doc; links IN_PROJECT in.
Doc:docs/help/contact-form-debugging.md | Debugging the contact form | body: How to find out why the contact form failed for one account. ...
Doc:docs/help/help-widget-overview.md | How the help widget works | body: How the help widget works and which parts it depends on. ...
Doc:docs/help/help-widget-limits.md | Help widget limits | body: The limits of the help widget and why each one is set where it is. ...
Doc:docs/help/contact-form-faq.md | Contact form questions | body: Questions people ask about the contact form, with short answers. ...
Doc:docs/help/help-article-overview.md | How the help article works | body: How the help article works and which parts it depends on. ...
walk({"node": "Doc:docs/help/help-widget-limits.md"})
Error executing tool walk: Not allowed (CAVEAT_NOT_SATISFIED): this grant does not cover that call.

$ /tmp/langgraph-probe/venv/bin/python -I tests/live_langgraph_check.py edgewise serve --store $WORK/demo-v2.rl --grant $WORK/home/grants/contractor.contractor.world-v2-seed-7-scale-1.token --home $WORK/home --text "help center refunds" --call walk '{"node": "Doc:docs/help/help-widget-limits.md"}'
tools the role sees (5): find, walk, path, answer, why
find({"text": "help center refunds"})
[{'type': 'text', 'text': 'session e2733fa6. Budget: 6 hops, 20 nodes, 8000 characters. Region: 46 nodes; Project, Doc; links IN_PROJECT in.\nDoc:docs/help/contact-form-debugging.md | ...
walk({"node": "Doc:docs/help/help-widget-limits.md"})
[{'type': 'text', 'text': 'Error executing tool walk: Not allowed (CAVEAT_NOT_SATISFIED): this grant does not cover that call.', 'id': 'lc_53363a84-e31d-4873-b840-8a0b709d6070'}]
```

In qa's list, the last two tickets (QRY-240 and QRY-83) are close; on another build of world v2 they can swap.

(The docs' bodies are cut here.) Both frameworks list all five tools to contractor, whose grant has two, and
the gate refuses the walk, though the node is in contractor's own region. Neither framework raises: CrewAI
hands its agent the refusal as the tool's result, LangGraph as a content block, so the agent reads why
and goes on. The AutoGen, CrewAI and LangGraph runs were each made once, in throwaway venvs, before this
section was written on Dec 9; the transcripts on this page are their only record.

### 3. A policy check before dispatch

> MATCH-before-dispatch enforcement in at least one runtime

The runtime is `edgewise serve`, the MCP server each role's config starts with the role's grant. Before
every tool call is dispatched, these checks run, and all must pass:

1. **The gate** (`grants.Gate.authorize`): Ratchet checks the role's token, its signature, its expiry, the
   revocation list, its tool caveat and its pins to the store and the scope. A refusal is a receipt too.
2. **The walker's members**: a tool only ever returns, names, counts or steps on members of the role's
   region. The members are read when the server opens, with one `MATCH` on the store, and checked against
   the count and digest stored on the region node; what a fence or the sync holds back is taken out:

```cypher
MATCH (:EwRegion {id: $id})-[s:SEES]->(n) RETURN n._id AS id, s.depth AS depth
```

3. **The budget** (`budgets.BudgetGuard`), for a role whose grant pins one: after the gate, one `MATCH` on
   a Relate graph the role's server holds in memory (`relate.connect(":memory:")`). The graph is built
   from the verified grant and nothing else, in the chart's own shape, and every counted call read from
   the audit chain is a `Call` node in it:

```text
(:Role {agent, scope})-[:MAY_USE_TOOL {calls, per, start, end}]->(:Tool {name})
(:Role)-[:USES_MODEL {calls, chars, per}]->(:Model {name, pool})
(:Token {id})-[:HELD_BY]->(:Role)              each token of the grant's chain
(:Token {id})-[:SHARES]->(:Model)              each token of a grant in the same model pool
(:Call {at, chars, tool})-[:UNDER]->(:Token)   each call that counts, read from audit.jsonl
```

   The statement, run before every call of a role with a budget (`budgets.CHECK`):

```cypher
MATCH (r:Role)
OPTIONAL MATCH (r)-[u:MAY_USE_TOOL]->(:Tool {name: $tool})
OPTIONAL MATCH (r)-[m:USES_MODEL]->(model:Model)
CALL {
  WITH r, u
  OPTIONAL MATCH (r)<-[:HELD_BY]-(:Token)<-[:UNDER]-(c:Call {tool: $tool})
  WHERE u IS NOT NULL AND u.per IS NOT NULL AND c.at > $now - u.per
  WITH c ORDER BY c.at
  RETURN collect(c.at) AS tool_calls
}
CALL {
  WITH model, m
  OPTIONAL MATCH (model)<-[:SHARES]-(:Token)<-[:UNDER]-(c:Call)
  WHERE m IS NOT NULL AND c.at > $now - m.per
  WITH c ORDER BY c.at
  RETURN collect(CASE WHEN c IS NULL THEN null ELSE [c.at, c.chars] END) AS model_calls
}
WITH u, m, tool_calls, model_calls,
     reduce(spent = 0, x IN model_calls | spent + x[1]) AS chars_spent
RETURN u IS NOT NULL AS budgeted, u.calls AS calls, u.per AS per, u.start AS start, u.end AS end,
       CASE
         WHEN u IS NULL OR u.start IS NULL THEN true
         WHEN u.start < u.end THEN $minute >= u.start AND $minute < u.end
         ELSE $minute >= u.start OR $minute < u.end
       END AS in_hours,
       u.calls IS NULL OR size(tool_calls) < u.calls AS calls_ok,
       tool_calls,
       m.calls AS model_calls_max, m.chars AS model_chars_max, m.per AS model_per,
       m.calls IS NULL OR size(model_calls) < m.calls AS model_calls_ok,
       CASE WHEN m.chars IS NULL THEN null ELSE m.chars - chars_spent END AS chars_left,
       model_calls
```

   A call over budget is not dispatched. The agent gets one sentence saying which budget is spent and
   when the next call is allowed, and the receipt's reason is `OVER_BUDGET`. A budget that cannot be read
   refuses the call: it fails closed.

The check is one statement on a small in-memory graph, so it is cheap, but it is not free: its time grows
with the calls in the window. Measured with `tests/bench_budget_check.py`, which times 200 checks of a role
with a tool budget and a model pool. One run on Dec 10, on a 16-core Debian VM shared with other jobs (load 3 to 6
during the run):

```text
$ PYTHONPATH=src python tests/bench_budget_check.py
one guard, a tool budget and a model pool; 200 checks per row
 calls in the window  median ms   p95 ms
                   0       1.92     2.86
                  10       1.79     2.01
                 100       3.48     5.16
               1,000      17.60    26.91
              10,000     204.26   259.20
```

That is the enforcement. The org chart in the ledger is not what is checked: the checks read the grant,
the budget it pins and the region, and the chart is drawn from the same three. `edgewise crew can` puts
the grant and the region side by side with the chart. It asks the gate itself, with the role's own grant
(its log line goes to a scratch file, so asking leaves no receipt), and the walker's member set, and
evaluates the chart's Cypher beside them:

```text
$ edgewise crew can product walk Decision:D-527
product may call walk on Decision:D-527.

  gate (Ratchet, product's grant):  ALLOW
  node (the walker's members):      in product's region, 2 steps from a start node
  org chart (Cypher below):         allowed

The org chart agrees with the gate and the walker.

Cypher (ledger):
  MATCH (r:Role {crew: 'product-crew', name: 'product'})-[g:MAY_READ_DATA]->(d:Data {store: 'world-v2-seed-7-scale-1'})
  RETURN r.status = 'active' AND EXISTS { MATCH (r)-[:MAY_USE_TOOL]->(:Tool {name: 'walk'}) } AS may_call,
         d.region AS region

Cypher (store):
  MATCH (:EwRegion {id: 'product@5f7e86b2d480'})-[s:SEES]->(n:Decision {_id: 'Decision:D-527'})
  RETURN s.depth AS depth

$ edgewise crew can contractor walk Project:HLP
contractor may not call walk on Project:HLP.

  gate (Ratchet, contractor's grant):  DENY (CAVEAT_NOT_SATISFIED: this grant does not cover that call)
  node (the walker's members):         in contractor's region, 0 steps from a start node
  org chart (Cypher below):            refused

The org chart agrees with the gate and the walker.

$ edgewise crew can qa walk Ticket:LDR-13
qa may not call walk on Ticket:LDR-13.

  gate (Ratchet, qa's grant):   ALLOW
  node (the walker's members):  outside qa's region
  org chart (Cypher below):     refused

The org chart agrees with the gate and the walker.
```

(The Cypher of the last two is the same pair, with contractor's and qa's values.) Exit 0: allowed; 1:
refused; 2: the chart disagrees with the gate, which then decides, and the command says to import the
crew again. A property test draws 150 random (role, tool, node) triples: nodes in the role's region,
fenced, in no region, missing from the store, or anywhere in world v2; the five read tools, `brief`,
`remember`, `propose` and made-up tool names; and a fourth role whose grant was revoked. Each time `crew can` gives
the walker's own answer (its gate on the same call, and its member set) and the chart agrees
(`test_can_agrees_with_the_gate_on_random_triples`).

**Who can read X** is the same pair of facts, asked of a node, a label or a project:

```text
$ edgewise crew who-can-read Decision:D-527
Decision:D-527: 1 of 3 roles can read it.

  role     agent    grant   region                depth  path from a start node
  product  product  active  product@5f7e86b2d480  2      Project:TLY <-IN_PROJECT- Ticket:TLY-155 <-DECIDED_IN- Decision:D-527

Cannot read it: contractor, qa.

Cypher (store):
  MATCH (g:EwRegion)-[s:SEES]->(n:Decision {_id: 'Decision:D-527'}) WHERE g.id IN ['contractor@69a2cf697008', 'product@5f7e86b2d480', 'qa@af1dd51c2eda']
  RETURN g.id AS region, s.depth AS depth ORDER BY region

Cypher (ledger):
  MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[:MAY_READ_DATA]->(d:Data {store: 'world-v2-seed-7-scale-1'})
  WHERE c.name IN ['product-crew'] AND d.region IN ['product@5f7e86b2d480']
  RETURN c.name AS crew, r.name AS role, r.agent AS agent, r.status AS grant, d.region AS region
  ORDER BY crew, role
```

For a node it is `edgewise who-can-see`'s answer, named by role: a test checks the two give the same
answer for every node of world v2 (3,949) and every role, and that both equal the members each role's own
walker serves (`test_who_can_read_is_who_can_see_for_every_node_and_every_role`).

### 4. Call logging, the diff, and budgets

> Call-logging edges appended to the WAL during runs; granted-vs-exercised diff queries as the report;
> budget accounting as edge properties updated per call (or derived from the Agent Trace Warehouse's
> spans)

**Call logging.** During a run, every call a role makes, allowed or refused, appends one line to the
home's audit chain (`audit.jsonl`): its grant, its tool, and what it returned or why it was refused. Each
line holds the hash of the one before it. `edgewise ledger sync` mirrors the chain into the same
`ledger.rl` as `(:Walk)-[:STEP {seq, ts}]->(:Step)` and `(:Entry)` nodes ([the ledger
recipe](relate-recipes-ledger.md)), and the ledger's check proves the mirror equals the chain, line by
line. So the calls reach the ledger at sync, not during the run: `crew drift` syncs first, and checks.

**The diff.** `edgewise crew drift` is one Cypher statement over the chart and the receipts, joined on
`w.grant IN r.tokens`:

```text
$ edgewise crew drift
Granted against exercised, the last 30 days (since 2026-11-09):

  role        questions  calls  denied  nodes seen  tools used  labels seen  links followed
  contractor  1          2      1       5 of 46     2 of 2      1 of 2       0 of 1
  product     1          4      0       6 of 1,055  3 of 5      2 of 4       1 of 4
  qa          1          4      0       6 of 832    3 of 5      2 of 3       1 of 3

Granted, never used:
  contractor: labels Project; links IN_PROJECT
  product: tools path, why; labels Project, Ticket; links DECIDED_IN, IN_PROJECT, SUPERSEDES
  qa: tools path, why; labels Project; links DUPLICATES, IN_PROJECT

Refused by the gate (calls outside the grant):
  contractor: 1 call to walk

The ratchet's narrower grant, from the same receipts (edgewise ratchet --since 30d):
  contractor: The grant already matches what it used. Nothing to narrow.
  product: 347 of 1,055 nodes; stop following SUPERSEDES (in), SUPERSEDES (out); start only from Project:TLY; depth 3 to 2
  qa: 416 of 832 nodes; stop following DUPLICATES (in), DUPLICATES (out); start only from Project:QRY
  Issue one with: edgewise ratchet --agent <agent> --store <store> --since 30d

Cypher (ledger):
  MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[g:MAY_READ_DATA]->(d:Data)
  WHERE c.name IN ['product-crew']
  CALL (r) {
    OPTIONAL MATCH (r)-[:MAY_USE_TOOL]->(t:Tool)
    RETURN collect(t.name) AS tools_granted
  }
  CALL (r, d) {
    OPTIONAL MATCH (w:Walk {agent: r.agent, store: d.store})-[s:STEP]->(e:Step)
    WHERE w.grant IN r.tokens AND s.ts >= 1794258604303
    RETURN count(DISTINCT w) AS questions, count(e) AS calls, count(e.error) AS refused,
           collect(DISTINCT e.tool) AS tools_called
  }
  CALL (r, d) {
    OPTIONAL MATCH (w:Walk {agent: r.agent, store: d.store})-[s:STEP]->(e:Step)
    WHERE w.grant IN r.tokens AND s.ts >= 1794258604303
    UNWIND coalesce(e.nodes, []) + coalesce(e.edge_from, []) + coalesce(e.edge_to, []) AS seen
    RETURN count(DISTINCT seen) AS nodes_seen, collect(DISTINCT split(seen, ':')[0]) AS labels_seen
  }
  CALL (r, d) {
    OPTIONAL MATCH (w:Walk {agent: r.agent, store: d.store})-[s:STEP]->(e:Step)
    WHERE w.grant IN r.tokens AND s.ts >= 1794258604303
    UNWIND coalesce(e.edge_type, []) AS link
    RETURN collect(DISTINCT link) AS links_followed
  }
  CALL (r) {
    OPTIONAL MATCH (x:Entry {decision: 'DENY', agent: r.agent})
    WHERE x.grant IN r.tokens AND x.ts >= 1794258604303
    RETURN count(x) AS denied, collect(DISTINCT x.tool) AS tools_denied
  }
  RETURN c.name AS crew, r.name AS role, r.agent AS agent, d.members AS region, nodes_seen,
         d.labels AS labels_granted, labels_seen,
         [l IN d.labels WHERE NOT l IN labels_seen] AS labels_unused,
         [l IN d.links | substring(l, 0, size(l) - 1)] AS links_granted, links_followed,
         tools_granted, tools_called, [t IN tools_granted WHERE NOT t IN tools_called] AS tools_unused,
         questions, calls, refused, denied, tools_denied
  ORDER BY crew, role
```

The last block is `edgewise ratchet`'s own proposal: `crew drift` calls `ratchet.calls` and
`ratchet.propose` as they are, on the same receipts, and narrows nothing itself. A property test runs
random walks and checks the drift statement counts what `ratchet.used` counts, role by role
(`test_drift_counts_what_the_ratchet_counts`).

**From a ledger alone.** A crew can run on another machine. `--ledger-only` reads a copy of its ledger as
it is: no home, no store, no sync and no llm. It cannot check the chain or propose a narrower grant (both
need the home and the store), and says so by leaving that block out:

```text
$ edgewise crew drift --ledger-only --ledger ledger.rl
Granted against exercised, the last 30 days (since 2026-11-09):

  role        questions  calls  denied  nodes seen  tools used  labels seen  links followed
  contractor  1          2      1       5 of 46     2 of 2      1 of 2       0 of 1
  product     1          4      0       6 of 1,055  3 of 5      2 of 4       1 of 4
  qa          1          4      0       6 of 832    3 of 5      2 of 3       1 of 3

Granted, never used:
  contractor: labels Project; links IN_PROJECT
  product: tools path, why; labels Project, Ticket; links DECIDED_IN, IN_PROJECT, SUPERSEDES
  qa: tools path, why; labels Project; links DUPLICATES, IN_PROJECT

Refused by the gate (calls outside the grant):
  contractor: 1 call to walk

(--ledger-only: no sync, no check against the chain, no narrower grant proposed.)
```

**Budgets per question.** The first budget Edgewise enforces is a read budget per question: items,
characters and hops, the limits on `MAY_READ_DATA`. Each call's `Step` records what it charged and what the question had left
after it (`items_left`, `chars_left`, `hops_left`), so budget accounting is per call, on the call's node
rather than on an edge, and "how close did each role come to its limits" is one statement:

```text
$ edgewise ledger query "MATCH (r:Role)-[g:MAY_READ_DATA]->(), (w:Walk {agent: r.agent})-[s:STEP]->(e:Step)
WHERE w.grant IN r.tokens AND e.items_left IS NOT NULL
WITH r, g, w, e ORDER BY s.seq DESC
WITH r, g, w, collect(e)[0] AS last
RETURN r.name AS role, g.max_items_per_session - last.items_left AS items_used, g.max_items_per_session AS of_items,
       g.max_chars_per_session - last.chars_left AS chars_used, g.max_chars_per_session AS of_chars,
       g.max_hops_per_session - last.hops_left AS hops_used, g.max_hops_per_session AS of_hops ORDER BY role"
role        items_used  of_items  chars_used  of_chars  hops_used  of_hops
contractor  5           20        1357        8000      0          6
product     6           25        694         12000     2          8
qa          6           25        664         12000     2          8
```

There is no money in it: Edgewise does not see what a crew's llm costs (see below).

#### Budgets per tool and per model

A crew file can also ask for budgets that span questions: calls per tool in a sliding window, the UTC
hours a tool is open, and, per model, one pool of characters and calls that every role of the crew on
that llm shares. Here is the example crew as an AutoGen team, with three tables added to its
`edgewise-crew.toml`:

```toml
[agents.contractor.budget]
find = { calls = 2, per = "1h" }

[agents.qa.budget]
walk = { hours = "09:00-17:00" }

[models."gpt-4o-mini"]
calls = 4
chars = 6000
per = "1d"
```

The import pins each role's budget in its token by digest, as it pins the scope, so a grant file whose
budget was edited, added or removed fails verification
(`test_a_budget_edited_removed_or_added_fails_verification`). The import prints what each grant pins, and
`edgewise crew show` prints it again:

```text
$ edgewise crew import my-team --store $WORK/demo-v2.rl --config none
...
Budgets, as each grant pins them:
  contractor: find 2 calls per 1h; model gpt-4o-mini (pool product-crew/gpt-4o-mini): 6,000 characters and 4 calls per 1d
  qa: walk 09:00-17:00 UTC; model gpt-4o-mini (pool product-crew/gpt-4o-mini): 6,000 characters and 4 calls per 1d
```

The pool is named `<crew>/<llm>`, so the crew's roles on the same llm share it. The chart carries each
budget on the role's `MAY_USE_TOOL` and `USES_MODEL` edges, read from the verified grant, never from the
crew file (`test_the_chart_reads_the_budgets_from_the_grants`).

Each role then asked three times through AutoGen's own `McpWorkbench` (`tests/live_autogen_check.py`, as
above). The first two calls of each ran. Each role's third call was refused, for two different reasons:
contractor's by its tool budget, and qa's by the pool, which the four calls before it had used up:

```text
$ /tmp/autogen-probe/venv/bin/python -I tests/live_autogen_check.py edgewise serve --store $WORK/demo-v2.rl --grant $WORK/home/grants/contractor.contractor.world-v2-seed-7-scale-1.token --home $WORK/home --text "help center refunds"
tools the role sees (5): find, walk, path, answer, why
find('help center refunds') is_error=True
Error executing tool find: This role's budget for find is 2 calls per 1h and all are used; the next call is allowed after 01:05 UTC.

$ /tmp/autogen-probe/venv/bin/python -I tests/live_autogen_check.py edgewise serve --store $WORK/demo-v2.rl --grant $WORK/home/grants/qa.qa.world-v2-seed-7-scale-1.token --home $WORK/home --text "export to CSV fails"
tools the role sees (5): find, walk, path, answer, why
find('export to CSV fails') is_error=True
Error executing tool find: This role's budget for its model gpt-4o-mini is 4 calls per 1d and all are used; the next call is allowed after 2026-12-11 00:05 UTC.
```

AutoGen hands the refusal to its agent as an error result, so the agent reads which budget and when it
may call again. Each refusal is also a receipt in the chain, with reason `OVER_BUDGET`, and reaches the
ledger like any other refusal. `edgewise crew budgets` reads each pinned budget against the receipts:

```text
$ edgewise crew budgets
Budgets against the receipts, in each window that ends now (2026-12-10 00:04 UTC):

Tools:

  role        tool  budget           used    next call  hours   refused
  contractor  find  2 per 1h         2 of 2  01:05 UTC  -       1
  qa          walk  09:00-17:00 UTC  -       09:00 UTC  closed  0

Model pools:

  pool                      roles           calls   characters      per  refused
  product-crew/gpt-4o-mini  contractor, qa  4 of 4  3,808 of 6,000  1d   1

Roles that share a tool some role has used up:
  contractor used up find (2 of 2 calls per 1h); also granted find: product, qa.

Cypher (ledger):
  MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[u:MAY_USE_TOOL]->(t:Tool)
  WHERE c.name IN ['product-crew'] AND (u.max_calls IS NOT NULL OR u.hours IS NOT NULL)
  CALL (r, u, t) {
    OPTIONAL MATCH (x:Entry)
    WHERE x.decision = 'RESULT' AND x.tool = t.name AND x.grant IN r.tokens AND x.reason <> 'OVER_BUDGET'
      AND x.ts > 1796861097339 - u.per_ms
    WITH x ORDER BY x.ts DESC
    RETURN count(x) AS used, collect(x.ts) AS newest
  }
  WITH c, r, u, t, used, newest,
       COUNT {
         (x:Entry)
         WHERE x.decision = 'RESULT' AND x.tool = t.name AND x.grant IN r.tokens AND x.reason = 'OVER_BUDGET'
           AND x.ts > 1796861097339 - coalesce(u.per_ms, 86400000)
           AND (x.error STARTS WITH 'This role\'s budget for ' + t.name + ' is '
                OR x.error STARTS WITH 'This role may call ' + t.name + ' only between ')
       } AS refused,
       toInteger(substring(u.hours, 0, 2)) * 60 + toInteger(substring(u.hours, 3, 2)) AS opens,
       toInteger(substring(u.hours, 6, 2)) * 60 + toInteger(substring(u.hours, 9, 2)) AS closes
  RETURN c.name AS crew, r.name AS role, t.name AS tool, u.max_calls AS max_calls, u.per AS per,
         u.hours AS hours, used,
         CASE WHEN used >= u.max_calls THEN newest[u.max_calls - 1] + u.per_ms ELSE null END AS next_ms,
         CASE
           WHEN u.hours IS NULL THEN true
           WHEN opens < closes THEN 4 >= opens AND 4 < closes
           ELSE 4 >= opens OR 4 < closes
         END AS in_hours,
         refused
  ORDER BY crew, role, tool

Cypher (ledger):
  MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[m:USES_MODEL]->(model:Model)
  WHERE c.name IN ['product-crew'] AND m.pool IS NOT NULL
  WITH c, model, m.pool AS pool, m.max_calls AS max_calls, m.max_chars AS max_chars, m.per AS per,
       m.per_ms AS per_ms, r ORDER BY r.name
  WITH c, model, pool, max_calls, max_chars, per, per_ms, collect(r.name) AS roles,
       reduce(acc = [], t IN collect(r.tokens) | acc + t) AS tokens
  CALL (tokens, per_ms) {
    OPTIONAL MATCH (x:Entry)
    WHERE x.decision = 'RESULT' AND x.grant IN tokens AND x.reason <> 'OVER_BUDGET' AND x.ts > 1796861097339 - per_ms
    RETURN count(x) AS calls, coalesce(sum(x.chars), 0) AS chars
  }
  RETURN c.name AS crew, pool, model.name AS model, roles, calls, max_calls, chars, max_chars, per,
         COUNT {
           (x:Entry)
           WHERE x.decision = 'RESULT' AND x.grant IN tokens AND x.reason = 'OVER_BUDGET'
             AND x.ts > 1796861097339 - per_ms AND x.error STARTS WITH 'This role\'s budget for its model '
         } AS refused
  ORDER BY crew, pool

Cypher (ledger):
  MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[u:MAY_USE_TOOL]->(t:Tool)
  WHERE c.name IN ['product-crew'] AND u.max_calls IS NOT NULL
  WITH c, r, u, t,
       COUNT {
         (x:Entry)
         WHERE x.decision = 'RESULT' AND x.tool = t.name AND x.grant IN r.tokens AND x.reason <> 'OVER_BUDGET'
           AND x.ts > 1796861097339 - u.per_ms
       } AS used
  WHERE used >= u.max_calls
  OPTIONAL MATCH (other:Role)-[:MAY_USE_TOOL]->(t) WHERE other <> r AND other.crew IN ['product-crew']
  WITH c, r, u, t, used, other ORDER BY other.crew, other.name
  RETURN c.name AS crew, r.name AS role, t.name AS tool, used, u.max_calls AS max_calls, u.per AS per,
         collect(CASE WHEN other.crew = c.name THEN other.name ELSE other.crew + '/' + other.name END)
           AS shared_with
  ORDER BY crew, tool, role
```

The last statement is the idea's question, which agents share an over-budget tool: each role's usage is
joined to its budget on `MAY_USE_TOOL`, and the used-up tool to every other role granted it.

A call counts when its receipt is a `RESULT` under the role's token chain inside the window, which
includes a call the walker refused, since it ran. A call the gate denied never ran and does not count.
Neither does a call the budget refused, so retrying does not push the next allowed call further out.
`crew budgets` counts what the guard counts (`test_crew_budgets_reports_what_the_guard_counts`), and each
row counts only its own kind of refusal (`test_each_row_counts_only_its_own_refusals`). The characters in
the pool are the ones Edgewise's tools handed the role, read from each receipt.

## Governance is queries

The idea's point is that questions about a crew become queries instead of config reading. Each of these
is one statement on the example's ledger, as the run left it, and each joins the chart to the receipts
where it needs both.

Which roles may read tickets, and how big each one's region is:

```text
$ edgewise ledger query "MATCH (r:Role)-[:MAY_READ_DATA]->(d:Data) WHERE 'Ticket' IN d.labels
RETURN r.name AS role, d.members AS nodes ORDER BY role"
role     nodes
product  1055
qa       832
```

Whose grant runs out in the next four weeks:

```text
$ edgewise ledger query "MATCH (r:Role)-[g:MAY_READ_DATA]->() WHERE g.expires_ms < timestamp() + 28 * 86400000
RETURN r.name AS role, substring(g.expires, 0, 10) AS expires"
role        expires
contractor  2027-01-06
```

Which tools a role was granted and never called:

```text
$ edgewise ledger query "MATCH (r:Role)-[:MAY_USE_TOOL]->(t:Tool)
WHERE NOT EXISTS { MATCH (w:Walk {agent: r.agent})-[:STEP]->(:Step {tool: t.name}) WHERE w.grant IN r.tokens }
RETURN r.name AS role, collect(t.name) AS granted_never_called ORDER BY role"
role     granted_never_called
product  ['why', 'path']
qa       ['why', 'path']
```

Which supervisor's reports were refused by the gate, and for what:

```text
$ edgewise ledger query "MATCH (r:Role)<-[:SUPERVISES]-(boss:Role), (x:Entry {decision: 'DENY'})
WHERE x.agent = r.agent AND x.grant IN r.tokens
RETURN boss.name AS supervisor, r.name AS role, x.tool AS refused_tool, count(x) AS calls"
supervisor  role        refused_tool  calls
product     contractor  walk          1
```

Which roles can reach the `walk` tool, on their own or through someone they supervise: a traversal of the
supervision chain. contractor cannot; product reaches it on its own and through qa.

```text
$ edgewise ledger query "MATCH (boss:Role)-[:SUPERVISES*0..]->(r:Role)-[:MAY_USE_TOOL]->(:Tool {name: 'walk'})
RETURN boss.name AS role, collect(r.name) AS reaches_walk_through ORDER BY role"
role     reaches_walk_through
product  ['qa', 'product']
qa       ['qa']
```

## Nothing new over MCP

Every `crew` command is the owner's, on the owner's machine, and none is an MCP tool. The server a role
talks to lists the same read tools as before, a refused call reads as before, and a node outside the
role's region still looks exactly like one that does not exist (`test_nothing_new_is_reachable_over_mcp`,
`test_hidden_and_missing_look_the_same_to_a_crew_role`, and the property test
`test_hidden_and_missing_look_the_same`). The crew's record, with its grant paths, is written owner-only
(`test_record_is_private`).

A budget adds no tool either. It adds one refusal: a sentence naming the spent budget and when the next
call is allowed. That sentence and its receipt are the same whatever node the call named, inside the
region, outside it or missing, so a role over budget learns nothing about the graph from it
(`test_an_over_budget_refusal_is_no_oracle`).

## What is not covered

Said plainly, so nothing here reads as more than it is:

- **The example's walks are scripted, not model runs.** `walks.py` makes the MCP calls an agent would
  make, chosen in advance. The calls, the gate's decisions and the receipts are real; no llm chose them.
- **Budgets cover Edgewise's own tools, and a model pool counts characters, not money.** The pool's
  characters are those Edgewise's tools hand the role's model: a measured stand-in for what the model
  reads from Edgewise. Edgewise does not see the llm's own tokens, its other input or its price. A crew's
  web search, code runner or any other MCP server is outside it.
- **A `why` call counts as a call, but its text is not charged to a model pool.** Its receipt records the
  nodes and links it shows, not their characters, so a pool's character count leaves it out.
- **Servers in one pool can overshoot it by the calls in flight.** Each server reads the shared audit
  chain before it checks, so calls already written count at once. Two servers that check at the same
  moment can both pass, so a pool can go over its limit by one call per server running at that moment.
- **The budget check runs on the role's own graph, not on `ledger.rl`.** That graph is built from the
  same grant the chart is drawn from, so they agree, but an edit to the chart changes nothing the check
  sees. A crew framework that skipped `edgewise serve` would be held to none of it: the server is the
  enforcement.
- **`edgewise export` is not metered.** It is the owner's command, not a tool a role can call: it writes a
  grant's region to a file of its own. A link view refuses a grant with a budget
  (`test_a_link_view_refuses_a_budgeted_grant`).
- **Limits a framework enforces itself are not drawn.** The chart shows only what Edgewise enforces, so a
  limit set in a crew's own config, which its framework applies to its llm, is not on it.
- **`crew can` answers for the grant and the region, not for a live question.** Inside a question the
  walker also holds a role to two more rules: it may only name nodes that question has already returned,
  and the question's budget must have room. `can` says whether a role's grant can ever reach a node with
  a tool, not whether its next call in a given question will pass. Nor does it read the budget: what a
  role's tool and pool have left is `crew budgets`.
- **AutoGen is read from a saved team only.** The import reads `team.json` as AutoGen 0.4 and later dumps
  it. Teams built in code and never dumped, and AutoGen 0.2's `ConversableAgent` scripts, are not read. A
  team inside a team is refused rather than flattened.
- **REPORTS_TO, SUPERVISES and USES_MODEL come from the crew's files**, and nothing enforces them. A
  supervisor's grant does not include what its reports can read.
- **A fence added after an import stops the role until its region is refreshed.** The walker refuses to
  serve a region written before a fence that now holds back some of its items, so `crew can` and `crew
  who-can-read` report that role as not served, with the reason and the `edgewise region refresh` command.
  In that window `edgewise who-can-see` still lists the region, so the two differ until the refresh
  (`test_a_fence_after_the_import_stops_the_role_until_its_region_is_refreshed`).
- **The printed Cypher is the reads.** The import's writes (one transaction of parameterized statements)
  are not printed.

## The demo crew, and three real clients

The demo crew is three agents on world v2, each with one grant from a scope file in [`scopes/v2/`](../scopes/v2/):

| Agent | Role | May read |
|---|---|---|
| QA agent (`qa`) | QA | Tickets in Exports and Mobile, their duplicates and the commits that fix them. No people, no decisions, no ticket bodies. |
| Product agent (`product`) | Product | The decisions in Billing, Search and Accounts, the tickets they were made on and the docs they cite. No commits, no people. |
| Contractor agent (`contractor`) | Contractor | The Help center's docs, nothing else. |

A scope names the kinds of node, the links and their directions, the fields, where the region starts and what it must never enter ([scopes/v2/qa.toml](../scopes/v2/qa.toml)). `bash examples/crew-org-chart/run.sh` runs the example on world v2 with scripted calls and no model: 45.5 s to 46.6 s on a busy 16-core VM ([three runs](../bench/results/crew-example-timing-2026-12-10/README.md)). Every output here is from that run: the commands it prints, and two queries on its store and ledger.

![The demo's Who can see screen for Ticket:LDR-13, a private Leadership ticket: only the open link can see it; the scoped link and each demo agent show 'Outside its region. Why not'.](images/who-can-see.png)

Questions, search terms and answers are never stored; a receipt carries a keyed hash of its question. `edgewise audit verify` replays the chain and checks the graph against it.

A grant can also pin a budget: calls per tool in a sliding window, the UTC hours a tool is open, and a model pool's calls and characters, shared by every role on that model. Before every call, `edgewise serve` checks it with one Cypher statement on an in-memory Relate graph built from the grant, and refuses a call over budget with one sentence and a receipt. `edgewise crew budgets` shows what each role used and has left, and which roles share a tool some role has used up.

On Dec 10, three real MCP clients asked the same 2 questions of one copy of world v2, each over its own link, with its own grant on its own region. The grant used with Claude Code holds the crew's region; Codex CLI's, the tickets and commits of the Exports and Mobile projects ([examples/three-clients/exports-mobile.toml](../examples/three-clients/exports-mobile.toml)); Gemini CLI's, Billing's tickets and the tickets they block or are blocked by ([scopes/v2/billing.toml](../scopes/v2/billing.toml)). Asked which tickets block QRY-49, each named only the blockers inside its own region. Asked to walk from the private ticket LDR-13, each was refused with "Unknown node id", and the ledger shows that no client was shown a node of the owner's private project.

The model in Claude Code was `claude-haiku-5-5`. Codex CLI and Gemini CLI ran on free accounts: Codex's files do not name its model, and Gemini CLI's name `gemini-3.8-flash` and `gemini-3.5-flash-lite`. Each client answered each question once. The transcripts, the ledger queries and the scripts to run it again, which read keys only from the environment: [examples/three-clients](../examples/three-clients/README.md).


In the README's people query, each crew agent's region holds no person; only the two links' regions do: `v2-crew` (the scoped link) and `v2-open` (the open link). `edgewise who-can-see` adds the grants for one node, and `edgewise why-not` names the rule that keeps it out.

Before a tool runs, [Ratchet](https://pypi.org/project/ratchet-authz-core/) checks the agent's token: bound to its Ed25519 identity, this store and this exact scope, unexpired, unrevoked and covering this tool. Every tool then runs a template that joins the region inside Relate, and each decision goes to a hash-chained log, mirrored into a Relate graph (`edgewise ledger query`). `edgewise crew drift` sets what each role was granted against what it used, in one Cypher statement.

## How it is tested

`tests/test_crew.py` (37 tests, 70 cases with their parameters) and `tests/test_crew_props.py` (6 tests,
4 of them Hypothesis properties), on world v2 built in the test session:

- import, the plan, `--yes`, idempotency, every refusal (both CrewAI layouts), revocation only with `--yes`;
- the chart says what the grants enforce, and follows them at once when a grant is revoked, expires
  (the clock moved), or the sync withdraws an item; an edited chart is written again; it never mixes
  into the chain; node keys refuse half-made nodes;
- `who-can-read` equals `who-can-see` and the walker's members for every node and every role;
- `can` agrees with the gate on 150 random triples, hidden, fenced, missing and revoked included;
- `drift` counts what `ratchet.used` counts after random walks, and works from a ledger alone;
- every printed statement runs as printed; the printed configs run as pasted;
- nothing new over MCP, and hidden equals missing.

`tests/test_crew_autogen.py` (19 tests, 40 cases), on saved AutoGen 0.7.5 teams in
`tests/fixtures/autogen/`: the same chart as the CrewAI crew, a `UserProxyAgent` as a person with no
grant, the swarm and the MCP workbench teams, a nested team refused, every refusal one sentence, no key
kept from a model client, and the printed AutoGen block run as pasted.

`tests/test_budgets.py` (19 tests, 43 cases, 1 Hypothesis property) and `tests/test_crew_budgets.py` (15
tests, 28 cases):

- a budget is pinned in the token: edited, removed or added, the grant fails verification and is not
  served; a grant without one is unchanged;
- n calls pass and the next is refused, and the window slides; hours, including a window over midnight;
  a pool shared across grants and servers, its characters capped per call;
- every decision of the check matches a plain model of the log, over random calls and clocks;
- refusals reach the ledger and every check still passes; an over-budget refusal tells nothing about
  the data; a log that cannot be read refuses;
- the import pins each role's budget and the chart reads it from the grants; every invalid budget is one
  sentence and issues nothing; a budget change is planned and applied only with `--yes`;
- `crew budgets` counts what the guard counts, each row only its own refusals, and follows the window;
  every statement it prints runs as printed.

`tests/test_crew_org_chart_doc.py` (2 tests) reads this page: every requirement of the idea has a row
with its command, Cypher and test, every named test exists, every named command exists (its `--help`
runs), every whole statement in the table runs on a crew's ledger, and every `edgewise ledger query`
above answers with the columns shown.

```bash
PYTHONPATH=src python -m pytest tests/test_crew.py tests/test_crew_props.py tests/test_crew_autogen.py \
  tests/test_budgets.py tests/test_crew_budgets.py tests/test_crew_org_chart_doc.py
```

The live checks against the real CrewAI, LangGraph and AutoGen (`tests/live_*_check.py`) and the timing
of the budget check (`tests/bench_budget_check.py`) are scripts, not part of the suite: each says how to
run it at its top.
