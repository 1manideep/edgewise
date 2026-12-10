# Architecture: start here

Edgewise lets each AI agent that shares one Relate graph read only the part its job needs, and keeps a receipt of every call. Nine modules carry the product, and one of them, grants.py, also holds the gate. Read those first.

One flow runs through them. A **grant** names a **scope**. The **region** is the set of nodes that scope reaches in the Relate store. Every call passes the **gate**, where Ratchet (the `ratchet-authz-core` library) answers ALLOW or DENY. The **walker** and the **brief** return only items inside the region. Each call leaves a **receipt** in a hash-chained log. The **MCP server** is how an agent connects.

```
agent -> mcp_server -> Gate (grants.py) -> walker / brief -> store (.rl)
                          |                    |
                  grant -> scope -> region (SEES links in the store)
                          |
                          +-> receipt -> audit log -> ledger
```

## The core

| Module | What it does | Read first | Tests |
| --- | --- | --- | --- |
| [grants.py](../src/edgewise/grants.py) | Binds one agent to one scope on one store, with an expiry. | `Grant`, `issue_grant`, `narrow_grant` | [test_grants.py](../tests/test_grants.py) |
| The gate, in [grants.py](../src/edgewise/grants.py) | Authorizes every call through Ratchet, from the grant and never from the agent, and appends each call's receipt to the same log. | `Gate` | [test_forged_grants.py](../tests/test_forged_grants.py) |
| [scope.py](../src/edgewise/scope.py) | Says what a grant allows: labels, links and directions, properties, limits. | `Scope`, `CompiledScope`, `compile_scope` | [test_scope.py](../tests/test_scope.py) |
| [region.py](../src/edgewise/region.py) | Computes the nodes a scope reaches and writes them into the store. | `compute`, `write`, `route` | [test_region.py](../tests/test_region.py) |
| [walker.py](../src/edgewise/walker.py) | The only way an agent reaches the graph. Enforces the region twice, by two checks that share no code. | `Edgewise`, with `find`, `walk`, `path`, `answer`, `why` | [test_walker.py](../tests/test_walker.py) |
| [brief.py](../src/edgewise/brief.py) | Does the graph work for a question in one call, with no model. | `plan`, `build` | [test_brief.py](../tests/test_brief.py) |
| [store.py](../src/edgewise/store.py) | The Relate `.rl` file: graph, indexes and schema. | `Store`, `run`, `add_nodes`, `add_edges` | [test_store.py](../tests/test_store.py) |
| [audit.py](../src/edgewise/audit.py) | The hash-chained log of decisions and receipts, and its check. | `Receipt`, `SharedAuditSink`, `verify` | [test_audit.py](../tests/test_audit.py) |
| [ledger.py](../src/edgewise/ledger.py) | Mirrors that log into a graph the owner can query in Cypher. | `Ledger`, `sync`, `check` | [test_ledger.py](../tests/test_ledger.py) |
| [mcp_server.py](../src/edgewise/mcp_server.py) | Serves the walker's tools to agents over stdio and streamable HTTP. | `build_server` | [test_mcp.py](../tests/test_mcp.py) |

Around the core, three modules turn it into commands:

- [cli.py](../src/edgewise/cli.py) is the `edgewise` entry point.
- [compare.py](../src/edgewise/compare.py) runs one question through a scoped link and an open one, side by side.
- [ratchet.py](../src/edgewise/ratchet.py) proposes a narrower grant from what an agent used. It is a feature on top of the ledger, so it is not in the core. It is not the Ratchet library.

## How to check it

`bash scripts/check.sh` runs ruff, strict mypy on `src/`, the lock file check and the fast tests, `pytest -m "not slow"`. On a fresh clone it took 277 s on a 16-core VM. Plain `pytest` runs every test. [tests/slow_tests.txt](../tests/slow_tests.txt) names the slow ones, and [notes/test-tiers.md](notes/test-tiers.md) has the times.

## The rest, labelled

You can skip all of this on a first read.

- **The bench.** [src/edgewise/bench/](../src/edgewise/bench/) and [bench/](../bench/) hold the benchmark: question sets, arms, preregistrations and results.
- **Tiles and million-scale work.** [tiles.py](../src/edgewise/tiles.py) and its siblings (`tiles_build.py`, `tiles_region.py`, `tiles_serve.py`, `tiles_life.py`) serve briefs from many small stores. [region_index.py](../src/edgewise/region_index.py), [postings_store.py](../src/edgewise/postings_store.py) and [title_index.py](../src/edgewise/title_index.py) make search and title lookup fast at size. [scripts/check_1m.py](../scripts/check_1m.py) checks it.
- **The browser explorer.** [explorer/](../explorer/) is the web app. [explorer_export.py](../src/edgewise/explorer_export.py) writes the bundle it loads.
- **The status UI.** [ui/](../ui/) is the front end. [ui_api.py](../src/edgewise/ui_api.py) is its read-only API.
- **The hosted demo and model runner.** [hosted.py](../src/edgewise/hosted.py), [runner/](../src/edgewise/runner/), [race/](../src/edgewise/race/), [relay/](../src/edgewise/relay/) and [deploy/](../deploy/).
- **Importers and real data.** [importers/](../src/edgewise/importers/), [relate_world/](../src/edgewise/relate_world/) and [data/](../data/).
- **The website.** [site/](../site/).
- **Scripts.** [scripts/](../scripts/) holds timing, build and check helpers.
- **Experiments.** [docs/spike/](spike/) holds the early scripts that checked Relate's behaviour before the core was built on it. The design docs cite them. [docs/notes/](notes/) holds working notes from the build.

Terms are defined in [glossary.md](glossary.md).
