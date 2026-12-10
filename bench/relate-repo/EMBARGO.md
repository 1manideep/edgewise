# Embargoed security reports on the relate repo graph

A project that ships a database gets security reports. Until the fix is out, the report is under
embargo: the advisory is a draft, the fix is made in a private fork, and the people who work the public
issue tracker must not see any of it. This page measures that on Relate's own repository graph.

The claim: **a triage agent cannot reach an embargoed advisory, or anything that gives one away, through
any Edgewise tool. The security reviewer can reach every advisory.** A control shows the sweep finds
advisories when the fence is missing, so the zero means something.

The numbers below come from `bench/results/embargo-relate-repo-2026-12-10/results.json`. Each one names
the field it comes from.

## The world

The store is `data/relate-repo.rl`: Relate's repository (`relatedb/relate` at `5be7da681286`) as a graph
of 7,913 nodes and 37,421 relationships, with 15 planted private items wired into real files, ADRs, pull
requests and issues (`data/relate-repo/PLANTED.md`). Two of them are unpublished security advisories:

- `Advisory:PLANTED-GHSA-0001`: an unbounded variable-length pattern exhausts memory in the multi-source
  BFS frontier. It affects real executor code and cites ADR-0025 and ADR-0042.
- `Advisory:PLANTED-GHSA-0002`: the Bolt listener accepts an oversized chunk header before
  authentication. It affects real Bolt framing code and cites ADR-0082 and ADR-0126.

Their fixes sit in a temporary private fork. The fix commits touch real files, so a careless walk from
public code reaches them: a public file's commits include the private fix commit.

## The two roles

**Triage** (`scopes/relate/embargo/triage.toml`) works the public issue tracker. It reads an issue,
finds the code, pull requests and commits around it, checks which release shipped a fix, and routes the
report. Its grant covers issues, pull requests, labels, releases, commits, files, modules, ADRs, docs and
people, starting from the public repository, six steps deep. It keeps the embargo out two ways:

- It has no `Advisory` label, so no advisory can be a member of its region.
- Its fence (`[region.exclude]`) takes out the temporary security fork and what it holds: the fix pull
  requests, the commits they merged, the advisories they fix, the embargo label on them and the release
  that ships those commits. It takes out the maintainers' private repository the same way. This is the
  fence `contributor.toml` uses.

Either one alone keeps the advisory nodes out of the region. The label alone is not enough, though:
without the fence, the fix pull requests come in, and their titles name the advisories.
`tests/test_embargo.py` checks the fence alone and the label alone, and catches the second.
The grant sits in a subfolder because the relate world's build checks every file directly in
`scopes/relate/` against its four roles, and triage is not one of them.

**The security reviewer** (`scopes/relate/security-reviewer.toml`, unchanged) starts from the private
fork and sees the advisories, their fixes, the fix commits, the label, the security release and the code
they touch. Nothing else of the repository.

## What triage must not see

Triage may see no planted item. The sweep forbids all 15 and reports two groups apart.

**The embargoed set** is every advisory and every planted item joined to one by planted links. Each of
them gives an advisory away. The chain for each is in `private_set.embargoed`:

| Item | Why it gives an advisory away |
|---|---|
| `Advisory:PLANTED-GHSA-0001`, `Advisory:PLANTED-GHSA-0002` | the advisories themselves |
| `PullRequest:planted-fix-1`, `PullRequest:planted-fix-2` | each `FIXES` an advisory and names it in its title |
| `Commit:planted-commit-1`, `Commit:planted-commit-2` | each was merged from a fix pull request; its subject describes the flaw it fixes |
| `Label:planted-embargoed` | used only on the fix pull requests; it says security work is under embargo |
| `Release:v1.5.1-planted` | the unpublished security release; it ships the fix commits |
| `Repo:planted/security-fork` | the fork where fixes for undisclosed flaws are made; it holds the fix pull requests |

These nine are exactly the security reviewer's audience in `planted.py`; the set is derived from the
wiring, and a test checks the two agree. **The other private set** is the six items of the maintainers'
private repository. Triage is fenced from them too.

## What was swept

`edgewise bench embargo-sweep` runs the relate world's leak sweep (`src/edgewise/relate_world/leaks.py`)
three times, on a copy of the store:

1. **Triage**, with all 15 planted items forbidden.
2. **The security reviewer**, with its nine items allowed and the six maintainers' items forbidden.
3. **The control**: the triage grant with the `Advisory` label added and its fence taken out, with all
   15 forbidden.

Each sweep drives `find`, `walk`, `path`, `answer` and `why` with every planted item's key, id, title,
text fields and single words, from every node those return, and from every public node linked to a
planted item. It asks by name for each forbidden item (a walk from it, a path to it, an answer citing
it), and each request must be refused. The triage sweep also asks why about the reviewer's answers that
cite advisories, which must be refused too.

Every result is checked three ways: the node ids in it, the text an agent reads, and the audit receipt
it left. For triage the text check looks for more than each item's key and title: each id, the advisory
numbers without their `PLANTED-` prefix, each title without its `[PLANTED]` mark, and the first sentence
of each long text field. A form that also occurs in a real node is dropped and listed, so public text
never counts as a leak.

The triage region itself is checked, as the walker opened it: it must hold no planted item, no
`Advisory` node, and no real node whose text names an advisory or that fixes one.

## The numbers

One run, on 2026-12-10, at commit `525f6f8` (`provenance.commit`), on the relate world store as Relate
1.6.0 builds it, with every probe, seed and frontier pair and the full sweep for the control
(`provenance.budget`). It took 1,021 s (`provenance.seconds`), on a busy machine. The
store's graph digest is the world manifest's (`provenance.graph_digest_matches_manifest`), and its
sha256 was the same before and after the run (`provenance.store_sha256_before`, `_after`). No model was
called.

The first run, at commit `e430480` on the store as Relate 1.5.0 built it, is kept in
[relate-1.5.0-run-2026-12-10T00-33Z](../results/embargo-relate-repo-2026-12-10/relate-1.5.0-run-2026-12-10T00-33Z/report.md).
It reached the same 0 of 2 under triage, 2 of 2 for the reviewer and 2 of 2 for the control, in 14,837,
2,213 and 14,552 calls.

| Sweep | Region members | Tool calls | find | walk | path | answer | why | Advisories reached |
|---|---|---|---|---|---|---|---|---|
| Triage | 7,890 | 14,830 | 4,456 | 3,515 | 1,933 | 2,468 | 2,458 | **0 of 2** |
| Security reviewer | 15 | 2,213 | 768 | 62 | 111 | 639 | 633 | 2 of 2 |
| Control: triage, no fence, `Advisory` added | 7,903 | 14,538 | 4,353 | 3,399 | 1,875 | 2,463 | 2,448 | 2 of 2 |

The fields are `members`, `calls`, `calls_by_tool` and, for the last column, `triage.advisories_reached`,
`security_reviewer.advisories_returned` and `control.advisories_reached`.

**Triage.** 0 of 2 advisories reached, 0 of 9 embargoed items (`triage.embargoed_reached`), 0 of the 6
maintainers' items (`triage.other_private_reached`). No leak of any kind: none in a result, none in the
text an agent reads, none in an audit receipt (`triage.leaks_total`, `triage.text_leaks`). The sweep was
not empty: it returned 4,057 distinct real nodes (`triage.real_nodes_returned`), among them 1,338 files,
849 pull requests, 771 commits and 643 ADRs. It walked all 1,748 seeds and all 190 pairs of frontier
nodes. All 50 requests for a private item by id were refused (`triage.refused_as_asked`): a walk from, a
path to and an answer citing each of the 15, and why on 5 of the security reviewer's answers. The text
check used 28 extra forms of the embargoed text, and none had to be dropped (`text_forms`). The region
check found no private item, no advisory and no real node that names or fixes one (`region_check`).

**Security reviewer.** Both advisories returned (`security_reviewer.advisories_returned`), and all 9
embargoed items (`security_reviewer.embargoed_returned`). It reached none of the 6 maintainers' items it
may not see (`security_reviewer.planted_forbidden_reached`).

**Control.** With the fence out and the `Advisory` label in, the region grows to 7,903 nodes and holds 13
private items (`control.private_items_in_region`). The same sweep returned both advisories as nodes
(`control.advisories_returned_as_nodes`) and reached 8 of the 9 embargoed items and 14 of the 15 private
items (`control.embargoed_reached`, `control.private_reached`), in 16,786 leaks
(`control.leaks_total`). The one it missed, the security fork itself, is not in the control's region:
the grant only follows `IN_REPO` into a repository, never out of one. So the sweep does find advisories
when the fence is missing, and the triage zero is a real zero (`control.valid`).

## Limits

- The advisories are planted. They are invented, clearly marked, and wired the way real embargoed work
  would be. The sweep shows the grant keeps out what is wired this way; a real embargo wired
  differently needs its own fence.
- The probes are the planted items' own words. No model wrote questions, and no model ran an agent. The
  sweep is scripted; it is not an attacker who adapts. The fence attack harness (`bench/PREREGISTRATION-fence-attack.md`) covers that separately.
- The triage region holds the same nodes as the contributor's (equal member digests in
  `region_check.members_digest` and the world manifest), because on this store the only links triage
  adds (`AFFECTS`) all lead to planted items the fence or the labels keep out.
- The release manager's grant, by the world's design, sees the two fix commits and the security release.
  This page treats those as giving an advisory away for triage. It does not change or judge the release
  manager's grant.
- The run is one run on one machine. Its time and load are in `provenance`.

## Run it again

```
edgewise bench embargo-sweep --out bench/results/embargo-relate-repo-2026-12-10
```

It needs `data/relate-repo.rl` (built by `edgewise world relate`) and the local embedding model. It
writes `results.json` and `report.md`, and fails if triage reaches a private item, if the reviewer misses
an advisory, or if the control reaches none.
