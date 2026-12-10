# Glossary

Every word the [README](../README.md) coins, one plain line each. One word per idea: the part of the graph an agent may read is always its **region**.

### agent

An AI model that calls Edgewise's tools over MCP, such as a Claude Code session or one member of a crew.

### arm

One way of giving the model the same graph in the bench: P (brief in the prompt), E (brief tool), A (search and read), R (Relate's own MCP server), and the comparisons F, B, G and N.

### boundary

The edge of an agent's region: what lies outside it is never returned, counted in a search score or named in an error.

### brief

What Edgewise hands an agent for one question: a few lines from its region, each a chain of typed links such as `QRY-49 <-FIXES- 5c28098788`.

### control

A run built to fail if the check is broken: on Relate's own repository, a lighter sweep (no single-word probes, no seed walks) with each role's fence taken out must reach planted items.

### counted set

The 60 test questions the headline results come from, run 3 times per arm; the 30 dev questions were for building, and the 12 sealed questions have not run.

### crew

A team of agents with different roles working on one store, such as the QA, Product and Contractor agents in the README.

### depth

How many links a region may go from its start points.

### drift

What a role was granted against what it used, from `edgewise crew drift`: one line per role, one Cypher statement.

### EwRegion

The node that stores a region inside the `.rl` file; its `SEES` links point at every member, and its `STARTS_AT` links at the start points.

### fence

The part of a scope that names what a region must never enter (`[region.exclude]`), such as the owner's private project and everything it reaches.

### gate

The check before every tool call: Ratchet verifies the agent's grant, and the call is refused if the grant does not cover it.

### grant

A Ratchet token that lets one agent read one region of one store with named tools; it can expire or be revoked, and it can only ever narrow.

### hook

The Claude Code hook that attaches the brief to the prompt before the model's only turn (arm P).

### ledger

A Relate graph of the audit log (`edgewise ledger sync`), and for a crew, of its roles, tools and data (`edgewise crew import`), so the owner can query both.

### owner

The person who holds the store and issues grants; only the owner can ask who sees what, and why not.

### planted item

One of 15 private items added to real nodes of Relate's own repository graph, so the sweep can test whether any role reaches one.

### postings

Edgewise's own keyword index over a region, which reproduces Relate's `english` analyzer and BM25 scores bit for bit. Relate 1.6.0 keeps posting lists itself, with the same ranks, so Edgewise now searches with Relate's and keeps its own behind `EDGEWISE_TEXT=postings`.

### private item

An item of the owner's private Leadership project (`LDR`) in world v2; the bench counts every one handed to the model.

### ratchet, the command

The `edgewise ratchet` command: it sets an agent's grant against what its receipts show it used and proposes a narrower grant.

### Ratchet, the library

Manideep's open-source authorization library (`ratchet-authz-core`), written before the hackathon; it issues and checks grants.

### receipt

One line of the hash-chained audit log for one call: who called which tool, what came back, and a keyed hash of the question, never the question itself.

### region

The part of the graph an agent may read: every node its scope reaches along the links it may follow, stored in the same `.rl` file.

### region index

An in-memory Relate database of a region's members only, where every search runs, so hidden nodes never shape a score.

### scope

A small TOML file that defines a region: the kinds of node, the links and their directions, the fields, where it starts, how deep it goes and its fence.

### scoped link and open link

The local demo's two MCP endpoints: `/mcp/scoped` reads the crew's region, `/mcp/open` the whole world, so you can ask both the same question. The hosted server has only `/mcp/scoped`, because a public link may not reach Leadership. The open view lives in the live Compare's Relate side on the site (https://edgewise.manideep.info/#ask/compare) and in the local `edgewise demo`'s `/mcp/open` (the whole world, on your machine).

### sky

The word the `ratchet` command prints for a region. It means the same thing.

### start point

A node a region grows from, such as `Project:QRY`.

### store

One Relate `.rl` file: the graph, its indexes, its schema and every agent's region.

### tile

A small Relate store of up to 256 region members that briefs read at a million items.

### walk and walker

A walk is a tool call that follows links from a node, inside the region; the walker is the code that checks every returned id against the region again.

### who-can-see and why-not

The owner's two questions, one Cypher statement each: which regions hold a node (and the path from a start point), and which rule keeps a node out.

### world

A generated store for the demo and the bench: world v1 (285 nodes), world v2 (an invented team graph of 3,949 nodes), and the Relate world (Relate's own repository as a graph).
