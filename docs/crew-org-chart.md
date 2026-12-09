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
    folder["crew folder<br/>agents.yaml or crew.jsonc<br/>+ edgewise-crew.toml"] -- "edgewise crew import" --> grants["per role: an identity<br/>and a grant (token pinned to<br/>scope, region, expiry)"]
    grants -- "drawn from the grants" --> chart
    agent["CrewAI or LangGraph agent"] -- "MCP over stdio" --> serve["edgewise serve<br/>with the role's grant"]
    grants --> serve
    serve -- "the gate, on every call" --> chain["audit.jsonl<br/>hash chain"]
    chain -- "edgewise ledger sync" --> receipts
    owner["the owner:<br/>crew who-can-read<br/>crew can, crew drift"] -- "Cypher" --> ledger
```

## Run it

```bash
bash examples/crew-org-chart/run.sh
```

The worked example ([examples/crew-org-chart](../examples/crew-org-chart/README.md)) imports a CrewAI
crew of three onto world v2 (`data/demo-v2.rl`), puts each role to work through `edgewise serve` and
asks the three questions. It works on a copy of the store, with a home of its own. From a fresh shell it
took 24 s on a fresh checkout of the branch, and 28 s and 35 s in the working tree (measured).

**The example's walks are scripted, not model runs.** Each role makes MCP calls chosen in advance, through
the same server its printed config starts. No llm runs. The receipts they leave are real, because every
call goes through the gate.

Every output on this page is real: from that run (its scratch folder shortened to `$WORK`), or from
commands run on the home it left behind. Every command prints the Cypher it ran, on the ledger or on the
store, exactly as Relate 1.5.0 ran it: its parameters are written in as literals, so a statement on the
ledger can be pasted into `edgewise ledger query` as it is. A test runs every printed statement again
(`test_every_printed_statement_runs_as_printed`).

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
    R -- "MAY_USE_TOOL<br/>{grant, expires}" --> T
    R -- "MAY_READ_DATA<br/>{grant, scope, scope_digest, expires, depth,<br/>max_items_per_session, max_chars_per_session,<br/>max_hops_per_session, max_items_per_call}" --> D
    R -.->|"USES_MODEL<br/>only when the config names an llm"| M
```

Every permission and limit on the chart is read from what is enforced, never from the crew's own config.
Only descriptions come from the crew's files: a role's `role`, `goal` and tasks, who reports to whom, and
which llm each role names. Nothing enforces those.

| On the chart | Read from | Enforced by |
|---|---|---|
| `MAY_USE_TOOL` to each `Tool` | the tool caveat of the role's signed token | the gate (Ratchet), on every call |
| `MAY_READ_DATA` to `Data` | the region the token's scope stored in the store, less what a fence or the sync holds back: what the walker serves | the walker, which serves members only |
| `max_items_per_session`, `max_chars_per_session`, `max_hops_per_session`, `max_items_per_call`, `depth` | the `[limits]` and `[region]` of the scope text the token pins by digest | the walker, per question and per call |
| `expires` on both | the token's expiry | the gate |
| `Role.status` | the grant's state: active, expired, revoked | the gate |
| `Role.tokens` | the grant's token chain: the ids its receipts carry | nothing: it is the join key for the diff |
| `REPORTS_TO`, `SUPERVISES` | `reports_to` in `edgewise-crew.toml` | nothing: it describes the crew |
| `USES_MODEL` to `Model` | the agent's `llm` in its config | nothing: Edgewise never sees the crew's llm |

The idea's "budget and constraint properties" are, here, the scope's limits and the token's expiry: the
constraints Edgewise really enforces. There is no spend, rate or time-of-day property, because nothing
here would enforce one (see [What is not covered](#what-is-not-covered)). A `Model` node is drawn only
when an agent's config names its llm; the example's agents name none, so its chart has no `Model`.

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

claude-code's data edge, with the limits the walker holds claude-code to and the region it may read:

```text
$ edgewise ledger query "MATCH (r:Role {name: 'claude-code'})-[g:MAY_READ_DATA]->(d:Data)
RETURN g.max_items_per_session AS items, g.max_chars_per_session AS chars, g.max_hops_per_session AS hops,
       g.max_items_per_call AS per_call, substring(g.expires, 0, 10) AS expires,
       d.region AS region, d.members AS members, d.start AS start, d.depth AS depth"
items  chars  hops  per_call  expires     region                    members  start                           depth
25     12000  8     10        2027-01-08  claude-code@af1dd51c2eda  832      ['Project:LNT', 'Project:QRY']  2
```

gemini's tool edges: each carries the grant it comes from and that grant's expiry, 7 days out.

```text
$ edgewise ledger query "MATCH (r:Role {name: 'gemini'})-[u:MAY_USE_TOOL]->(t:Tool)
RETURN t.name AS tool, u.grant = r.grant AS same_grant, substring(u.expires, 0, 10) AS expires ORDER BY tool"
tool    same_grant  expires
answer  True        2026-12-16
find    True        2026-12-16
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
read the ledger) fails on any link between an org node and a chain node (`Entry`, `Step`, `Walk`, `Ref`,
`Project`), and on any node that carries labels of both. A ledger with a crew imported, walked and synced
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
| an agent's key (`chatgpt`) | a participant's `config.name` | a `Role`, and an agent identity of its own (the key, unless `agent =` says otherwise; for AutoGen, `_` becomes `-`) |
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

  role         plan  why
  chatgpt      add   new
  claude-code  add   new
  gemini       add   new

Issued 3 grants, revoked 0. The crew's record: $WORK/home/crews/product-crew.json

The org chart ($WORK/home/ledger.rl):

  crew          role         agent        reports_to  grant   tools                          nodes  labels                          items  chars   hops  expires     llm
  product-crew  chatgpt      chatgpt      -           active  answer, find, path, walk, why  1,055  Decision, Doc, Project, Ticket  25     12,000  8     2027-01-08  -
  product-crew  claude-code  claude-code  chatgpt     active  answer, find, path, walk, why  832    Commit, Project, Ticket         25     12,000  8     2027-01-08  -
  product-crew  gemini       gemini       chatgpt     active  answer, find                   46     Doc, Project                    20     8,000   6     2026-12-16  -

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

**A re-import is idempotent, and shows its plan first.** With gemini given `walk` and a 3-day grant, in a
copy of the folder:

```text
$ edgewise crew import my-crew --store $WORK/demo-v2.rl --config none
product-crew: a crewai crew of 3 agents, on $WORK/demo-v2.rl

  role         plan    why
  chatgpt      keep    -
  claude-code  keep    -
  gemini       change  its tools changed to find, walk, answer; its lifetime changed to 3d

Nothing was changed. Run again with --yes to apply this plan.
--yes also revokes the grant gemini holds now and issues the new one.
```

Only `--yes` applies it, and only `--yes` revokes a grant: the one a changed role holds, or the grant of
a role that left the crew. The same import run again prints `Nothing to change`. Tests:
`test_reimport_is_idempotent`, `test_a_changed_crew_is_planned_and_applied_only_with_yes`,
`test_a_first_import_over_a_grant_it_did_not_issue_asks_for_yes`.

**Every refusal is one sentence that names the agent and the fix**, and nothing is issued before it:

```text
$ edgewise crew import no-table --store $WORK/demo-v2.rl --config none
The agent gemini in config/agents.yaml has no [agents.gemini] table in edgewise-crew.toml: add one with its scope file.

$ edgewise crew import loop --store $WORK/demo-v2.rl --config none
The agents chatgpt -> gemini -> chatgpt report to each other in a circle: break it in edgewise-crew.toml.

$ edgewise crew import other-store --store $WORK/demo-v2.rl --config none
The scope contributor of the agent claude-code does not fit this store (scope contributor names the label 'Repo', which is not in the schema): fix contributor.toml or import the crew on the store it was written for.
```

The tests hold every refusal to one sentence (`test_every_refusal_is_one_sentence_naming_the_fix`,
`test_every_json_first_refusal_is_one_sentence`).

**The same crew as an AutoGen team.** In a copy of the folder, `config/` is replaced by `team.json`: the
example's three agents in a `RoundRobinGroupChat`, dumped by autogen-agentchat 0.7.5
(`tests/fixtures/autogen/team-roundrobin.json`). `edgewise-crew.toml` says `framework = "autogen"` and
keys the second agent `claude_code`, the name AutoGen needs, since a participant's name must be a Python
identifier:

```text
$ edgewise crew import my-team --store $WORK/demo-v2.rl --config none
product-crew: an autogen crew (RoundRobinGroupChat) of 3 agents, on $WORK/demo-v2.rl

  role         plan  why
  chatgpt      add   new
  claude_code  add   new
  gemini       add   new

Issued 3 grants, revoked 0. The crew's record: $WORK/home/crews/product-crew.json

The org chart ($WORK/home/ledger.rl):

  crew          role         agent        reports_to  grant   tools                          nodes  labels                          items  chars   hops  expires     llm
  product-crew  chatgpt      chatgpt      -           active  answer, find, path, walk, why  1,055  Decision, Doc, Project, Ticket  25     12,000  8     2027-01-08  gpt-4o
  product-crew  claude_code  claude-code  chatgpt     active  answer, find, path, walk, why  832    Commit, Project, Ticket         25     12,000  8     2027-01-08  gpt-4o-mini
  product-crew  gemini       gemini       chatgpt     active  answer, find                   46     Doc, Project                    20     8,000   6     2026-12-16  gpt-4o-mini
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
block for gemini is in [the example](../examples/crew-org-chart/README.md#use-it-from-crewai-or-langgraph);
the LangGraph one for claude-code:

```text
$ edgewise crew config product-crew --role claude-code --for langgraph

LangGraph, claude-code (langchain_mcp_adapters.MultiServerMCPClient over stdio):

# claude-code: Engineer for Exports and Mobile
from langchain_mcp_adapters.client import MultiServerMCPClient

client = MultiServerMCPClient(
    {
        "edgewise-claude-code": {
            "command": "edgewise",
            "args": [
                "serve",
                "--store",
                "$WORK/demo-v2.rl",
                "--grant",
                "$WORK/home/grants/claude-code.claude-code.world-v2-seed-7-scale-1.token",
                "--home",
                "$WORK/home",
            ],
            "transport": "stdio",
        },
    }
)
claude_code_tools = await client.get_tools(server_name="edgewise-claude-code")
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

The AutoGen block for gemini, from the AutoGen team above:

```text
$ edgewise crew config product-crew --role gemini --for autogen

AutoGen, gemini (autogen_ext McpWorkbench over stdio):

# gemini: Support for the Help center
from autogen_agentchat.agents import AssistantAgent
from autogen_ext.models.openai import OpenAIChatCompletionClient
from autogen_ext.tools.mcp import McpWorkbench, StdioServerParams

gemini_edgewise = StdioServerParams(
    command="edgewise",
    args=[
        "serve",
        "--store",
        "$WORK/demo-v2.rl",
        "--grant",
        "$WORK/home/grants/gemini.gemini.world-v2-seed-7-scale-1.token",
        "--home",
        "$WORK/home",
    ],
    read_timeout_seconds=60,
)
async with McpWorkbench(server_params=gemini_edgewise) as gemini_workbench:
    gemini = AssistantAgent(
        "gemini",
        model_client=OpenAIChatCompletionClient(model="gpt-4o-mini"),
        workbench=gemini_workbench,
        description="Support for the Help center",
        system_message="Answer from the Help center's docs and nothing else.",
    )
```

AutoGen's own classes were also run once against that server, outside the suite, in a throwaway venv
with autogen-agentchat and autogen-ext 0.7.5 (and mcp 1.30.0, since autogen-ext's MCP code needs mcp
below 2). `tests/live_autogen_check.py` opens the real `McpWorkbench` with the block's command and args,
lists the tools and calls `find`:

```text
$ /tmp/autogen-probe/venv/bin/python -I tests/live_autogen_check.py edgewise serve --store $WORK/demo-v2.rl --grant $WORK/home/grants/gemini.gemini.world-v2-seed-7-scale-1.token --home $WORK/home --text "help center refunds"
tools the role sees (5): find, walk, path, answer, why
find('help center refunds') is_error=False
session 0d3b6528. Budget: 6 hops, 20 nodes, 8000 characters. Region: 46 nodes; Project, Doc; links IN_PROJECT in.
Doc:docs/help/contact-form-debugging.md | Debugging the contact form | body: How to find out why the contact form failed for one account. ...
...
```

(Five docs came back; the lines are cut here.) The server lists all five read tools to every role, as it
did before; the gate refuses a call outside the role's grant (see `crew can` below).

### 3. A policy check before dispatch

> MATCH-before-dispatch enforcement in at least one runtime

The runtime is `edgewise serve`, the MCP server each role's config starts with the role's grant. Before
every tool call is dispatched, two checks run, and both must pass:

1. **The gate** (`grants.Gate.authorize`): Ratchet checks the role's token, its signature, its expiry, the
   revocation list, its tool caveat and its pins to the store and the scope. A refusal is a receipt too.
2. **The walker's members**: a tool only ever returns, names, counts or steps on members of the role's
   region. The members are read when the server opens, with one `MATCH` on the store, and checked against
   the count and digest stored on the region node; what a fence or the sync holds back is taken out:

```cypher
MATCH (:EwRegion {id: $id})-[s:SEES]->(n) RETURN n._id AS id, s.depth AS depth
```

That is the enforcement, and it is not the org chart: the pre-dispatch check reads the grant and the
region, and the chart is drawn from the same two. `edgewise crew can` puts them side by side. It asks
the gate itself, with the role's own grant (its log line goes to a scratch file, so asking leaves no
receipt), and the walker's member set, and evaluates the chart's Cypher beside them:

```text
$ edgewise crew can chatgpt walk Decision:D-527
chatgpt may call walk on Decision:D-527.

  gate (Ratchet, chatgpt's grant):  ALLOW
  node (the walker's members):      in chatgpt's region, 2 steps from a start node
  org chart (Cypher below):         allowed

The org chart agrees with the gate and the walker.

Cypher (ledger):
  MATCH (r:Role {crew: 'product-crew', name: 'chatgpt'})-[g:MAY_READ_DATA]->(d:Data {store: 'world-v2-seed-7-scale-1'})
  RETURN r.status = 'active' AND EXISTS { MATCH (r)-[:MAY_USE_TOOL]->(:Tool {name: 'walk'}) } AS may_call,
         d.region AS region

Cypher (store):
  MATCH (:EwRegion {id: 'chatgpt@5f7e86b2d480'})-[s:SEES]->(n:Decision {_id: 'Decision:D-527'})
  RETURN s.depth AS depth

$ edgewise crew can gemini walk Project:HLP
gemini may not call walk on Project:HLP.

  gate (Ratchet, gemini's grant):  DENY (CAVEAT_NOT_SATISFIED: this grant does not cover that call)
  node (the walker's members):     in gemini's region, 0 steps from a start node
  org chart (Cypher below):        refused

The org chart agrees with the gate and the walker.

$ edgewise crew can claude-code walk Ticket:LDR-13
claude-code may not call walk on Ticket:LDR-13.

  gate (Ratchet, claude-code's grant):  ALLOW
  node (the walker's members):          outside claude-code's region
  org chart (Cypher below):             refused

The org chart agrees with the gate and the walker.
```

(The Cypher of the last two is the same pair, with gemini's and claude-code's values.) Exit 0: allowed; 1:
refused; 2: the chart disagrees with the gate, which then decides, and the command says to import the
crew again. A property test draws 150 random (role, tool, node) triples: nodes in the role's region,
fenced, in no region, missing from the store, or anywhere in world v2; the five read tools, `brief`,
`remember` and made-up tool names; and a fourth role whose grant was revoked. Each time `crew can` gives
the walker's own answer (its gate on the same call, and its member set) and the chart agrees
(`test_can_agrees_with_the_gate_on_random_triples`).

**Who can read X** is the same pair of facts, asked of a node, a label or a project:

```text
$ edgewise crew who-can-read Decision:D-527
Decision:D-527: 1 of 3 roles can read it.

  role     agent    grant   region                depth  path from a start node
  chatgpt  chatgpt  active  chatgpt@5f7e86b2d480  2      Project:TLY <-IN_PROJECT- Ticket:TLY-155 <-DECIDED_IN- Decision:D-527

Cannot read it: claude-code, gemini.

Cypher (store):
  MATCH (g:EwRegion)-[s:SEES]->(n:Decision {_id: 'Decision:D-527'}) WHERE g.id IN ['chatgpt@5f7e86b2d480', 'claude-code@af1dd51c2eda', 'gemini@69a2cf697008']
  RETURN g.id AS region, s.depth AS depth ORDER BY region

Cypher (ledger):
  MATCH (c:Crew)<-[:IN_CREW]-(r:Role)-[:MAY_READ_DATA]->(d:Data {store: 'world-v2-seed-7-scale-1'})
  WHERE c.name IN ['product-crew'] AND d.region IN ['chatgpt@5f7e86b2d480']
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

  role         questions  calls  denied  nodes seen  tools used  labels seen  links followed
  chatgpt      1          4      0       6 of 1,055  3 of 5      2 of 4       1 of 4
  claude-code  1          4      0       6 of 832    3 of 5      2 of 3       1 of 3
  gemini       1          2      1       5 of 46     2 of 2      1 of 2       0 of 1

Granted, never used:
  chatgpt: tools path, why; labels Project, Ticket; links DECIDED_IN, IN_PROJECT, SUPERSEDES
  claude-code: tools path, why; labels Project; links DUPLICATES, IN_PROJECT
  gemini: labels Project; links IN_PROJECT

Refused by the gate (calls outside the grant):
  gemini: 1 call to walk

The ratchet's narrower grant, from the same receipts (edgewise ratchet --since 30d):
  chatgpt: 347 of 1,055 nodes; stop following SUPERSEDES (in), SUPERSEDES (out); start only from Project:TLY; depth 3 to 2
  claude-code: 416 of 832 nodes; stop following DUPLICATES (in), DUPLICATES (out); start only from Project:QRY
  gemini: The grant already matches what it used. Nothing to narrow.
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

  role         questions  calls  denied  nodes seen  tools used  labels seen  links followed
  chatgpt      1          4      0       6 of 1,055  3 of 5      2 of 4       1 of 4
  claude-code  1          4      0       6 of 832    3 of 5      2 of 3       1 of 3
  gemini       1          2      1       5 of 46     2 of 2      1 of 2       0 of 1

Granted, never used:
  chatgpt: tools path, why; labels Project, Ticket; links DECIDED_IN, IN_PROJECT, SUPERSEDES
  claude-code: tools path, why; labels Project; links DUPLICATES, IN_PROJECT
  gemini: labels Project; links IN_PROJECT

Refused by the gate (calls outside the grant):
  gemini: 1 call to walk

(--ledger-only: no sync, no check against the chain, no narrower grant proposed.)
```

**Budgets.** The budget Edgewise enforces is a read budget per question: items, characters and hops, the
limits on `MAY_READ_DATA`. Each call's `Step` records what it charged and what the question had left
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
role         items_used  of_items  chars_used  of_chars  hops_used  of_hops
chatgpt      6           25        694         12000     2          8
claude-code  6           25        664         12000     2          8
gemini       5           20        1357        8000      0          6
```

There is no money in it: Edgewise does not see what a crew's llm costs (see below).

## Governance is queries

The idea's point is that questions about a crew become queries instead of config reading. Each of these
is one statement on the example's ledger, as the run left it, and each joins the chart to the receipts
where it needs both.

Which roles may read tickets, and how big each one's region is:

```text
$ edgewise ledger query "MATCH (r:Role)-[:MAY_READ_DATA]->(d:Data) WHERE 'Ticket' IN d.labels
RETURN r.name AS role, d.members AS nodes ORDER BY role"
role         nodes
chatgpt      1055
claude-code  832
```

Whose grant runs out in the next 10 days:

```text
$ edgewise ledger query "MATCH (r:Role)-[g:MAY_READ_DATA]->() WHERE g.expires_ms < timestamp() + 10 * 86400000
RETURN r.name AS role, substring(g.expires, 0, 10) AS expires"
role    expires
gemini  2026-12-16
```

Which tools a role was granted and never called:

```text
$ edgewise ledger query "MATCH (r:Role)-[:MAY_USE_TOOL]->(t:Tool)
WHERE NOT EXISTS { MATCH (w:Walk {agent: r.agent})-[:STEP]->(:Step {tool: t.name}) WHERE w.grant IN r.tokens }
RETURN r.name AS role, collect(t.name) AS granted_never_called ORDER BY role"
role         granted_never_called
chatgpt      ['why', 'path']
claude-code  ['why', 'path']
```

Which supervisor's reports were refused by the gate, and for what:

```text
$ edgewise ledger query "MATCH (r:Role)<-[:SUPERVISES]-(boss:Role), (x:Entry {decision: 'DENY'})
WHERE x.agent = r.agent AND x.grant IN r.tokens
RETURN boss.name AS supervisor, r.name AS role, x.tool AS refused_tool, count(x) AS calls"
supervisor  role    refused_tool  calls
chatgpt     gemini  walk          1
```

Which roles can reach the `walk` tool, on their own or through someone they supervise: a traversal of the
supervision chain. gemini cannot; chatgpt reaches it on its own and through claude-code.

```text
$ edgewise ledger query "MATCH (boss:Role)-[:SUPERVISES*0..]->(r:Role)-[:MAY_USE_TOOL]->(:Tool {name: 'walk'})
RETURN boss.name AS role, collect(r.name) AS reaches_walk_through ORDER BY role"
role         reaches_walk_through
chatgpt      ['claude-code', 'chatgpt']
claude-code  ['claude-code']
```

## Nothing new over MCP

Every `crew` command is the owner's, on the owner's machine, and none is an MCP tool. The server a role
talks to lists the same read tools as before, a refused call reads as before, and a node outside the
role's region still looks exactly like one that does not exist (`test_nothing_new_is_reachable_over_mcp`,
`test_hidden_and_missing_look_the_same_to_a_crew_role`, and the property test
`test_hidden_and_missing_look_the_same`). The crew's record, with its grant paths, is written owner-only
(`test_record_is_private`).

## What is not covered

Said plainly, so nothing here reads as more than it is:

- **The example's walks are scripted, not model runs.** `walks.py` makes the MCP calls an agent would
  make, chosen in advance. The calls, the gate's decisions and the receipts are real; no llm chose them.
- **Edgewise does not meter a crew's other tools, its llm or its spend.** It enforces and logs reads
  through its own tools. A crew's web search, code runner or any other MCP server is outside it, and so
  is what its llm costs. The idea's "budget accounting" is covered for Edgewise's read budget only.
- **The pre-dispatch check is the gate, not a `MATCH` on the chart.** The chart is drawn from the grants
  the gate reads, and `crew can` shows the two agree; but a crew framework that skipped `edgewise serve`
  would not be held to the chart. The chart describes; it does not decide.
- **`crew can` answers for the grant and the region, not for a live question.** Inside a question the
  walker also holds a role to two more rules: it may only name nodes that question has already returned,
  and the question's budget must have room. `can` says whether a role's grant can ever reach a node with
  a tool, not whether its next call in a given question will pass.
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

```bash
PYTHONPATH=src python -m pytest tests/test_crew.py tests/test_crew_props.py
```
