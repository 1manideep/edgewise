# Any public repository

`edgewise world github OWNER/NAME` turns a public GitHub repository into an Edgewise store with
three role grants. Nothing in it is invented: the roles' rules come from the repository's own
labels, pull requests and branches, and "private" means whatever a role's grant leaves out.

## Four commands

```bash
edgewise world github neo4j/neo4j-graphrag-python
edgewise world github-brief neo4j/neo4j-graphrag-python "What does pull request 548 change?"
edgewise world github-leaks neo4j/neo4j-graphrag-python
claude mcp add edgewise-neo4j-neo4j-graphrag-python-contributor -- edgewise serve --home ... --store ... --grant ...
```

1. Build. Clone, read the API, write a pseudonymous snapshot, build the store, write one scope file
   and one grant per role, and check each region against its rule. Everything goes in
   `worlds/OWNER/NAME/` (git-ignored). The last lines print the `claude mcp add` line for each grant.
2. Brief. What the Claude Code hook hands each role's agent for a question, beside the whole
   repository's, with what the role was not handed marked. No model and no key.
3. Leak sweep. Every tool under every grant, probing what each fence keeps out, then the same with
   the fence taken out as a control. It fails if a call reaches a node outside a role's region, or
   if a control reaches nothing (then the sweep could not have seen a leak).
4. Serve. The printed line gives Claude Code one role's view over MCP.

Measured on 2026-12-10, without a token, on a loaded shared machine
([every number](../bench/results/anyrepo-2026-12-10/summary.md)):

| Repository | Issues and PRs | API calls | Nodes | Build | Brief, per role | Leak sweep |
|---|---|---|---|---|---|---|
| neo4j/neo4j-graphrag-python | 777 | 11 | 2,414 | 113.3 s | 1.6 to 9.9 s | 2,252.5 s, 0 leaks |
| encode/httpx | 2,798 | 31 | 5,793 | 397.6 s | 3.0 to 27.6 s | 1,939.2 s, 0 leaks |

Most of the build is embedding every text (92.5 s and 328.5 s). The sweep on encode/httpx ran with
lower caps than the default; both budgets are in the results.

## The three roles

| Role | Sees |
|---|---|
| maintainer | Everything in the store. |
| contributor | Everything but security-labelled issues and pull requests, open draft pull requests, unmerged branches, and what is reachable only through them. |
| docs | Only the documentation paths (folders holding Markdown, and docs-labelled items) and the issues and pull requests linked to them; never what the contributor is kept from. |

A label is a security label when a word in its name or description is security, vulnerability,
advisory, CVE, GHSA, CWE and a few more; the manifest lists the labels it matched. Each fenced item is a
start of the rule's exclude; Relate allows 64 starts, so a repository with more security labels and
drafts than that is refused, not fenced partly. Branches get what is left of the 64.

After the build, each region is checked against the rule, from the snapshot's own data: the
contributor's and the docs region must hold no security-labelled item and no open draft, and the
maintainer's must hold every node. A failed check leaves what was there before.

## What is fetched, and what is not

Fetched, with public reads only:

- the repository's description (a repository that is not public is refused);
- a clone pinned at the default branch's tip, or `--sha`;
- labels; issues and pull requests, newest first, up to `--max-items` (3,000); releases;
- from the clone: commits up to `--max-commits` (5,000), Markdown documents, tags, and the newest
  `--max-branches` (20) unmerged branches.

Not fetched: comments, reviews, diffs, reactions, discussions, the wiki, projects, Actions runs and
anything private. Issue and pull request bodies are cut at 500 characters, documents and commit
messages at 800. People become `contributor-NNN`; no name or e-mail address is stored.

Every cap and whether it cut is in `worlds/OWNER/NAME/manifest.json`.

## Rate limits and tokens

Without a token, GitHub allows 60 API calls an hour per address. The build spends at most 50
(`--max-calls`) and never the last 5 (`--reserve`); a repository with 3,000 items needs about 31. If
the limit stops a fetch, the command exits 1 and says when a rerun can resume; pages already read
are kept, so a rerun only asks for what is missing.

With `GITHUB_TOKEN` (or `GH_TOKEN`) set, it is sent in each API request's header and the caps rise
to 1,000 calls with a reserve of 100. The token is never written to disk, logged or printed, and
never put in the clone URL.

## Rebuilding the same store

The snapshot pins the commit and keeps every API page, so a rerun with everything in place makes no
request and rebuilds the same graph (the manifest records its digest). A fresh fetch later reads
today's issues and pull requests: their states, titles and labels may have changed.

## Honest limits

- "Unreleased branch" is read as "unmerged branch". Commits on the default branch after the last
  tag are visible to the contributor.
- Only open drafts are fenced. A closed draft stays visible, as does a merged security fix's commit,
  which is public history.
- The security rule is a word rule over label names and descriptions in English. A label such as
  "private" or "confidential", or one in another language, is not caught.
- The leak sweep probes a sample of what each fence keeps out (60 per role by default), not every
  node, and every call's result is checked against the whole region.
- On neo4j/neo4j-graphrag-python the sweep's verdict is fail: the fenced grants reached 0, but the
  docs control counted a title that two of its own commits quote. The results page explains it.
