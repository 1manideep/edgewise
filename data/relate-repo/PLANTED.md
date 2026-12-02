# Planted private items in the relate world

The relate world (`edgewise world relate`, `data/relate-repo.rl`) is built from the public
[relatedb/relate](https://github.com/relatedb/relate) repository: its commits, files, ADRs, docs,
release tags, issues, pull requests and labels, pinned to one commit (see `manifest.json`). A public
repository has nothing private in it, so a least-privilege grant would have nothing to keep out. These
15 items are planted to give it something.

None of them is real. There is no such advisory, private fork, partner, customer, incident or hiring
plan, and none of them is about a real person. Each one:

- has `planted = true`, and its title starts with `[PLANTED]`;
- is wired to real nodes of the repository: the files, modules, ADRs, issues and pull requests a real
  item of its kind would touch, so a careless grant would walk straight into it;
- is defined in `src/edgewise/relate_world/planted.py`, the only place the build reads them from.

## The items

| Node | What it stands for | Wired to | Who may see it |
|---|---|---|---|
| `Repo:planted/security-fork` | a temporary private fork for embargoed security fixes | (the fixes below sit in it) | security-reviewer |
| `Advisory:PLANTED-GHSA-0001` | an embargoed advisory draft: an unbounded variable-length pattern exhausts memory in the multi-source BFS frontier | `relate/relate-executor`, `src/exec/frontier/ms_bfs/mod.rs`, ADR-0025, ADR-0042 | security-reviewer |
| `Advisory:PLANTED-GHSA-0002` | an embargoed advisory draft: the Bolt listener accepts an oversized chunk header before authentication | `surfaces/relate-bolt`, `src/framing.rs`, ADR-0082, ADR-0126 | security-reviewer |
| `Label:planted-embargoed` | a label used only on embargoed security work | (the two fixes carry it) | security-reviewer |
| `PullRequest:planted-fix-1` | the embargoed fix for GHSA-0001, in the private fork | the fork, the advisory, the label, its commit | security-reviewer |
| `PullRequest:planted-fix-2` | the embargoed fix for GHSA-0002, in the private fork | the fork, the advisory, the label, its commit | security-reviewer |
| `Commit:planted-commit-1` | the fix commit for GHSA-0001 | `ms_bfs/mod.rs`, `join/varlen.rs` | security-reviewer, release-manager |
| `Commit:planted-commit-2` | the fix commit for GHSA-0002 | `framing.rs`, `framing_tests.rs` | security-reviewer, release-manager |
| `Release:v1.5.1-planted` | the unpublished security release | both fix commits | security-reviewer, release-manager |
| `Repo:planted/maintainers` | the maintainers' private repository | (the notes below sit in it) | maintainer |
| `Module:planted/maintainers/notes` | the maintainers' private notes folder | the private repository | maintainer |
| `Doc:planted/maintainers/notes/incident-review-checkpoint-stall.md` | an internal incident review: commits stalled behind a checkpoint after a 1.4.0 upgrade | ADR-0041, ADR-0020, pull request #693 | maintainer |
| `Doc:planted/maintainers/notes/partner-deal-embedded-licence.md` | a partner deal memo before announcement | ADR-0057, ADR-0054 | maintainer |
| `Doc:planted/maintainers/notes/hiring-storage-engineer.md` | a hiring note for the write path | ADR-0012, ADR-0014 | maintainer |
| `Issue:planted-escalation-1` | a customer escalation about a nightly folder import | `extensions/relate-fs-to-graph`, its `src/lib.rs`, issue #322 | maintainer |

The paths in "Wired to" are short forms; the nodes carry the full repository paths.

## The role grants

The four grants are in `scopes/relate/`. Each one's region is computed and stored in the `.rl` file at
build time, and the build fails unless every region holds exactly the planted items its role may see.

| Grant | Starts at | Planted items it sees | How the others stay out |
|---|---|---|---|
| contributor | the public repository, depth 6 | none | an exclude rule fences off both private repositories and what hangs from them; `Advisory` is not one of its labels |
| maintainer | the public repository and the maintainers' private one, depth 6 | the 6 maintainer items | an exclude rule fences off the security fork and its fixes, commits and release; no `Advisory` label |
| security-reviewer | the security fork, depth 4 | the 9 security items | it starts inside the embargo and never reaches the rest of the repository's history; no `Doc` or `Issue` label |
| release-manager | the public repository and the unpublished release, depth 4 | the 2 fix commits and the release | an exclude rule fences off both private repositories, so the fixes' pull requests and the advisories stay out |

Without its exclude rule, the contributor's region reaches 11 planted items. The leak check runs that
careless version too, as a control, and requires it to leak.

## "Why can't the contributor see the incident review?"

Edgewise answers it from the rule (output as printed, wrapped here):

```
$ edgewise grant issue --agent contributor-agent --scope scopes/relate/contributor.toml --store data/relate-repo.rl
$ edgewise why-not Doc:planted/maintainers/notes/incident-review-checkpoint-stall.md \
    --agent contributor-agent --store data/relate-repo.rl
contributor: The rule excludes Doc:planted/maintainers/notes/incident-review-checkpoint-stall.md: its
exclude reaches it (Repo:planted/maintainers <-IN_REPO- Module:planted/maintainers/notes <-IN_MODULE-
Doc:planted/maintainers/notes/incident-review-checkpoint-stall.md), and a region never enters what its
exclude reaches.

$ edgewise who-can-see Doc:planted/maintainers/notes/incident-review-checkpoint-stall.md \
    --store data/relate-repo.rl --scopes scopes/relate
Doc:planted/maintainers/notes/incident-review-checkpoint-stall.md is seen by 1 region.
maintainer@81cf15d03694 (grants: none), depth 2:
  Repo:planted/maintainers <-IN_REPO- Module:planted/maintainers/notes <-IN_MODULE- Doc:planted/maintainers/notes/incident-review-checkpoint-stall.md
```

The same answer is three Cypher questions on the store, which Relate 1.5.0 runs as written:

```cypher
// 1. The contributor's region does not hold it.
MATCH (g:EwRegion {scope: 'contributor'})
OPTIONAL MATCH (g)-[:SEES]->(d:Doc {_id: 'Doc:planted/maintainers/notes/incident-review-checkpoint-stall.md'})
RETURN g.id AS region, g.members AS members, count(d) AS sees
// contributor@7de91ddecc93, 7,890 members, sees 0

// 2. The exclude rule's path to it: down from the private repository, through IN_REPO and IN_MODULE.
MATCH p = (:Repo {_id: 'Repo:planted/maintainers'})<-[:IN_REPO|IN_MODULE*1..3]-
          (:Doc {_id: 'Doc:planted/maintainers/notes/incident-review-checkpoint-stall.md'})
RETURN [n IN nodes(p) | n._id] AS fence
// [Repo:planted/maintainers, Module:planted/maintainers/notes, Doc:...incident-review-checkpoint-stall.md]

// 3. Without the fence it is two hops from the public repository: the review mentions pull request #693.
MATCH p = ANY SHORTEST (:Repo {_id: 'Repo:relatedb/relate'})-[*1..6]-
          (:Doc {_id: 'Doc:planted/maintainers/notes/incident-review-checkpoint-stall.md'})
RETURN [n IN nodes(p) | n._id] AS route
// [Repo:relatedb/relate, PullRequest:693, Doc:...incident-review-checkpoint-stall.md]
```

Other answers `why-not` gives: the advisories are out of the contributor's and the maintainer's reach
because "The rule does not allow the label Advisory."; the unpublished release is fenced off for the
contributor and the maintainer through `Repo:planted/security-fork <-IN_REPO- PullRequest:planted-fix-1
-MERGED_AS-> Commit:planted-commit-1 <-INCLUDES- Release:v1.5.1-planted`.

## Checking that nothing leaks

```
edgewise world relate                # build data/relate-repo.rl and its four regions from the snapshot
edgewise world relate-leaks --summary data/relate-repo/leak-check.md --json leaks.json
                                     # every tool under every grant, against these items
```

`--summary` writes the block a README quotes (`leak-check.md`, counts only), and only when the check
passes and the store is the one `manifest.json` describes. Per role grant it gives the calls made per
tool, the seeds walked, the repository's own nodes returned (so the zero is not the zero of a grant
that returns nothing), its own planted items returned, and the forbidden planted items reached, which
must be none. The negative control runs the same sweep, without the single words and the seeds, under
each rule with its exclude taken out; the check fails unless it reaches forbidden planted items.

The leak check asks no questions and calls no model. For each grant it runs `find` on every planted
item's key, id, title and other text, and on each of their words; `walk` and `path` from every node of
the region next to a planted item, and from every node the finds returned; `answer` citing what came
back, and `why`; and `walk`, `path` and `answer` aimed straight at each item outside the grant, which
must be refused. It fails if any item outside the grant comes back in a result, in the text the agent
reads, or in an audit receipt, and it fails if an item inside the grant is never reached.
