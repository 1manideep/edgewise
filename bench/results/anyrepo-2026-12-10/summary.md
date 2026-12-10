# Any public repository: two real runs, 2026-12-10

`edgewise world github OWNER/NAME` on two public repositories of different sizes, without a GitHub
token (the unauthenticated limit is 60 API calls an hour per address). Then the leak sweep with its
control, and one brief per role. No model was called in any step. Every number below is in a file
in this folder; `check.py` reads them back and fails if one differs.

The machine was shared and loaded (load average 19 to 25 at the start of each step), so times are
slower than on an idle machine.

## Build

| Repository | Pinned commit | API calls | Issues and PRs | Nodes | Relationships | Store | Build time |
|---|---|---|---|---|---|---|---|
| neo4j/neo4j-graphrag-python | 8d06fac57d7b | 11 | 777 | 2,414 | 9,656 | 72.5 MB | 113.3 s |
| encode/httpx | e347fb5e93b9 | 31 | 2,798 | 5,793 | 23,270 | 165.0 MB | 397.6 s |

Build time is the command's own total: clone, API reads, snapshot, store (embedding every text),
readback and regions. Most of it is the embedding (92.5 s and 328.5 s). Source: `*/manifest.json`
(`source`, `counts`, `store.bytes`, `seconds`) and `*/build.log`.

What each role's grant leaves out (`*/build.log`, `*/manifest.json` `fence`):

| Repository | Security labels | Open draft PRs | Unmerged branches | Contributor region | Docs region |
|---|---|---|---|---|---|
| neo4j/neo4j-graphrag-python | 1 | 8 | 20 | 2,307 of 2,414 | 578 of 2,414 |
| encode/httpx | 1 | 2 | 20 | 5,676 of 5,793 | 973 of 5,793 |

The maintainer's region is the whole store in both.

## Leak sweep

`edgewise world github-leaks OWNER/NAME --json leaks.json --summary leaks.md`. Every tool (find,
walk, path, answer, why, brief) under each role's grant; a call leaks if it returns, shows by id or
title, or leaves in a receipt any node outside the role's region. The control runs the same rule with
its fence taken out and must reach what the fence keeps out.

| Repository | Tool calls | Kept-out items reached, fence in | Reached, fence out | Verdict |
|---|---|---|---|---|
| neo4j/neo4j-graphrag-python | 30,230 | contributor 0 of 107, docs 0 of 15 | contributor 107 of 107, docs 15 of 15 | fail, see below |
| encode/httpx | 19,250 | contributor 0 of 117, docs 0 of 20 | contributor 95 of 117, docs 20 of 20 | pass |

Nodes outside a role's region reached under the fenced grants: 0 on both. Budgets differ: the
default caps on neo4j-graphrag-python (targets 60, words 200, seeds 400, pairs 200), lower caps on
encode/httpx to fit the time (targets 40, words 100, seeds 150, pairs 80). Both are in `leaks.json`
`budget`. The sweeps took 2,252.5 s and 1,939.2 s.

Why neo4j-graphrag-python fails. The fenced sweep is clean. The check also fails if a control, the
rule with its fence out, reaches a node outside even that open region, and the docs control did:
`PullRequest:573`, a closed draft. Its title, "feat(llm): GeminiLLM declares
supports_structured_output = True", is word for word the title of pull request 622, and two commits
in the docs role's open region quote it. The sweep drops a title mark that the region's own text
holds, but it drops them against the fenced region's text, not the open region's, so the control
counted a title the open region shows. This is a false alarm of the control's own check, not a
leak; the fix (drop marks against the swept region's text in the control too) is not made yet.

## Briefs

`edgewise world github-brief OWNER/NAME "question"`: what the hook hands each role's agent, beside
the whole repository's. Two questions per repository: one naming no item (`briefs-unnamed.*`), one
naming a pull request next to a fenced draft (`briefs.*`).

- neo4j/neo4j-graphrag-python, "What does pull request 548, the header-aware
  HierarchicalTextSplitter, change, and what is it built on?": the contributor is handed the whole
  repository's brief; the docs agent is not handed pull request 548, which is marked OUTSIDE its
  region with the reason.
- encode/httpx, "What is pull request 3069, the draft 1.0 release notes, about, and what does it
  build on?": the same pattern. The contributor is handed the whole repository's brief; pull request
  3069 is marked OUTSIDE the docs region, with the reason.
- With both questions the contributor's brief equals the whole repository's: the brief does not
  follow the MENTIONS link from 548 to the fenced draft 547 or from 3069 to the fenced draft 3052,
  so these briefs do not show a KEPT OUT mark. The leak sweep is the test of the contributor fence.

## The fence rules changed after these runs

These runs were made at lane commit e23c188. The fence was tightened after (a security label an item
carries counts even when the label list lacks it; a wider security word rule). `same_fence.py` builds
both snapshots with the newer rules: the scope files are byte for byte the same and the graph digest
is the same, so these results hold. Its output on this machine:

    worlds/neo4j/neo4j-graphrag-python scopes identical: True | digest True | security ('Label:security',) | drafts 8 | branches 20
    worlds/encode/httpx scopes identical: True | digest True | security ('Label:security',) | drafts 2 | branches 20

The `security_match` pattern in each `manifest.json` is the older one these builds used.
