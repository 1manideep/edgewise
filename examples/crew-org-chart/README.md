# The crew org chart, worked example

A CrewAI crew of three AI agents on world v2, imported with `edgewise crew import`, put to work, and then asked the three questions an owner asks of a crew: who can read this, is this call allowed, and what did each role use of what it was granted. No llm runs and nothing is paid for. How it works, item by item: [docs/crew-org-chart.md](../../docs/crew-org-chart.md).

| Role | CrewAI `role` | Reports to | Scope file | Grant |
|---|---|---|---|---|
| product | Product lead for Billing, Search and Accounts | | `scopes/v2/product.toml` | the five read tools, 30 days |
| qa | QA for Exports and Mobile | product | `scopes/v2/qa.toml` | the five read tools, 30 days |
| contractor | Contractor for the Help center | product | `scopes/v2/contractor.toml` | `find` and `answer` only, 28 days |

Each agent is named for its role: Product agent leads product, QA agent checks the engineering fixes and Contractor agent answers from the help docs. QA agent and Contractor agent report to Product agent. Each holds its own grant, and each grant is the one the site's Agents view and org chart show.

Each goal in `config/agents.yaml` is written from its scope's description, so what the agent is told to do and what its grant lets it read say the same thing.

## The files

- `config/agents.yaml` and `config/tasks.yaml`: the crew as CrewAI's classic layout keeps it. A crew in CrewAI's current layout (`crew.jsonc` and `agents/<name>.jsonc`, what `crewai create crew` writes) is read the same way.
- `edgewise-crew.toml`: the one file Edgewise adds. Per agent: its scope file, who it reports to, how long its grant lives and, when narrower than the read tools, which tools it may call. What an agent may read comes from here and from the scope, never from `agents.yaml`.
- `walks.py`: each role at work. It starts the exact server the role's printed config starts (`edgewise serve --store --grant --home`, over stdio, with the MCP Python SDK that CrewAI's and LangGraph's adapters use) and calls Edgewise's tools in a fixed order. **The walks are scripted, not model runs**: the calls are the ones an agent would make, chosen in advance. What they leave is real: every call goes through the gate and leaves a receipt in the home's audit chain.
- `run.sh`: all of it, end to end.

## Run it

After the main README's setup (the environment active, and `edgewise demo` run once so that `data/demo-v2.rl` exists), from the repository folder:

```bash
bash examples/crew-org-chart/run.sh
```

It works on a copy of `data/demo-v2.rl` in a scratch folder (`$WORK` below), with a home of its own: your store, your `.edgewise` folder and your audit log are not touched. Three runs in a row on Dec 10 took 45.5 s to 46.6 s each on a 16-core VM shared with other jobs, copying the store and starting three `edgewise serve` processes included ([the three runs](../../bench/results/crew-example-timing-2026-12-10/README.md)).

What follows is the output of an earlier run, on Dec 9; `tests/test_readme_transcripts.py` reruns the script and compares each output block line for line, with only times and dates normalised. Only the scratch folder's path is shortened to `$WORK`. Every command also prints the Cypher it ran (on the ledger or on the store), exactly as it ran on Relate 1.5.0; those blocks are left out here and shown in full in [the docs](../../docs/crew-org-chart.md).

### The import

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
```

Every column is read back from what is enforced: the tools from each signed token, `nodes` and `labels` from the region stored in the store, `items`, `chars` and `hops` (per session) from the `[limits]` of the scope the token pins, `expires` from the token. `llm` is empty because no agent names one: nothing is invented. Without `--config none` it also prints each role's CrewAI and LangGraph config (below).

### Each role at work

```text
$ python examples/crew-org-chart/walks.py # each role at work: scripted MCP calls, no llm
  contractor find    ok: Doc:docs/help/contact-form-debugging.md, Doc:docs/help/help-article-debugging.md, Doc:docs/help/support-inbox-debugging.md
  contractor walk    refused: Error executing tool walk: Not allowed (CAVEAT_NOT_SATISFIED): this grant does not cover that call.
  contractor answer  ok: Doc:docs/help/contact-form-debugging.md
  product    find    ok: Decision:D-531, Decision:D-527, Decision:D-376
  product    walk    ok: Decision:D-531, Doc:docs/billing/invoice-pdf-faq.md
  product    walk    ok: Decision:D-531
  product    answer  ok: Decision:D-531, Decision:D-527
  qa         find    ok: Ticket:QRY-90, Ticket:QRY-197, Ticket:QRY-12
  qa         walk    ok: Ticket:QRY-90
  qa         walk    ok: Ticket:QRY-90, Commit:16620c6db7
  qa         answer  ok: Ticket:QRY-90
```

Contractor agent's grant has no `walk`, so the gate refuses it, as it would refuse Contractor agent itself.

### 1. Who can read X?

```text
$ edgewise crew who-can-read Decision:D-527
Decision:D-527: 1 of 3 roles can read it.

  role     agent    grant   region                depth  path from a start node
  product  product  active  product@5f7e86b2d480  2      Project:TLY <-IN_PROJECT- Ticket:TLY-155 <-DECIDED_IN- Decision:D-527

Cannot read it: contractor, qa.

$ edgewise crew who-can-read LDR
Project:LDR (project, 240 nodes): no role reads any of them.

Read none of them: contractor, product, qa.
```

The target can be a node id, a label (`Doc`) or a project key (`LDR`, the Leadership project). For a node, the answer is `edgewise who-can-see`'s, named by role; the tests compare the two on every node of world v2, for every role.

### 2. Is this call allowed?

```text
$ edgewise crew can product walk Decision:D-527
product may call walk on Decision:D-527.

  gate (Ratchet, product's grant):  ALLOW
  node (the walker's members):      in product's region, 2 steps from a start node
  org chart (Cypher below):         allowed

The org chart agrees with the gate and the walker.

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

`can` asks the gate itself (Ratchet, with the role's own grant; its log line goes to a scratch file, so asking leaves no receipt) and the walker's member set, and evaluates the org chart's Cypher beside them. Exit 0: allowed; 1: refused; 2: the org chart disagrees, and the gate wins.

### 3. Granted against exercised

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
```

The table is one Cypher statement over the org chart and the receipts in the same file. The last block is `edgewise ratchet`'s own proposal, from the same receipts; drift does not narrow anything itself.

### Any other question is one Cypher statement

```text
$ edgewise ledger query "MATCH (boss:Role)-[:SUPERVISES*0..]->(r:Role)-[:MAY_USE_TOOL]->(:Tool {name: 'walk'})
RETURN boss.name AS role, collect(r.name) AS reaches_walk_through ORDER BY role"
role     reaches_walk_through
product  ['qa', 'product']
qa       ['qa']
```

Which roles can reach the `walk` tool, themselves or through someone they supervise: contractor cannot, and product reaches it through qa as well as on its own.

## Change the crew

A re-import is idempotent, and shows its plan before it changes anything. With contractor given `walk` and a 60-day grant in a copy of the folder (`my-crew`):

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

With `--yes` it issues contractor's new grant and revokes the old one (`Issued 1 grant, revoked 1.`). Running the same import again prints `Nothing to change: the grants match ...`. An agent with no `[agents.<name>]` table, a scope file that is missing or written for another store, a `reports_to` loop: each is refused with one sentence that names the agent and the fix, before anything is issued.

## Use it from CrewAI or LangGraph

`edgewise crew config product-crew --role contractor` prints the config to paste, for both frameworks (`--for crewai` or `--for langgraph` for one). Config text only: Edgewise installs neither framework.

```text
$ edgewise crew config product-crew --role contractor --for crewai

CrewAI, contractor (crewai_tools.MCPServerAdapter over stdio):

# contractor: Contractor for the Help center
from pathlib import Path

import yaml
from crewai import Agent
from crewai_tools import MCPServerAdapter
from mcp import StdioServerParameters

# In a @CrewBase class this is self.agents_config.
agents_config = yaml.safe_load(Path("config/agents.yaml").read_text())
contractor_edgewise = StdioServerParameters(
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
)
with MCPServerAdapter(contractor_edgewise) as contractor_tools:
    contractor = Agent(config=agents_config["contractor"], tools=contractor_tools)
```

The LangGraph block is a `MultiServerMCPClient` connection (`"transport": "stdio"`) to the same server. `walks.py` starts exactly this server for each role.
