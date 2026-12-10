# The demo agents have role names

The org chart example's three agents are named for what they do: QA agent, Product agent and Contractor
agent. Each id is its role in lower case: `product`, `qa` and `contractor`.

| Agent | Scope file | Reports to | Region | Items |
| --- | --- | --- | --- | --- |
| Product agent | `scopes/v2/product.toml` | nobody | `product@5f7e86b2d480` | 1,055 |
| QA agent | `scopes/v2/qa.toml` | Product agent | `qa@af1dd51c2eda` | 832 |
| Contractor agent | `scopes/v2/contractor.toml` | Product agent | `contractor@69a2cf697008` | 46 |

Their roles in `config/agents.yaml`: "Product lead for Billing, Search and Accounts", "QA for Exports and
Mobile" and "Contractor for the Help center". The items are the region sizes the example prints (the org
chart table in `examples/crew-org-chart/README.md`).

## Why role names

For a short while the agents carried the names of AI products. A product name on an agent reads as a
claim about which AI did the work. The example's agents are scripted MCP calls with no model, so each
name now says what the agent does instead.

## What changed, and what did not

- Each agent has its own scope file again: the matching client scope with only the id changed. Its rule,
  its digest and every count stay the same. A region id is the scope id and the digest of its rule, and
  the digest does not cover the id, so `qa@af1dd51c2eda` keeps the digest it had.
- The four client scopes in `scopes/v2` stay. They belong to the AI clients: the many-AIs design
  (`docs/specs/one-memory-many-ais.md`), the hosted scoped link and the brief hook. So does every
  sentence about connecting a real client.
- No stored data changed: no agent region is stored in `data/demo.rl` or `data/demo-v2.rl`, and no brief
  digest covers an agent scope. `edgewise demo` stores the region of each scope file in `scopes/v2` on
  its first run, the agents' included.
- Pasted command output in the docs was sorted and padded again for the new ids, as the tools print it:
  the CLI sorts by role, and `contractor` now sorts before `product` and `qa`.

## Doing it again

`scripts/rename_agents.py` made every change, and makes it again on any later tree:

    python scripts/rename_agents.py            # dry run: every replacement, every flag
    python scripts/rename_agents.py --apply    # write them
    python scripts/rename_agents.py --check    # exit 0 only when nothing is left to rename

It decides each vendor name it finds: a demo agent (renamed), a client (never touched;
`--list-kept` prints each one with its reason) or unclear (flagged and never touched, until a person
decides with `--agent`, `--client` or a `--decisions` file).
