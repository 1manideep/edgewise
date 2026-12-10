# Pre-registration, bench v2 on the relate world

**Replaced on Dec 9 2026** by `bench/PREREGISTRATION-relate-repo.md`, which Mani approved for the
contributor run. This draft is kept as the record of what was proposed first.

**DRAFT for Mani's approval.** Nothing here is approved, hashed or sealed. The bars in section 7 and the
decisions in section 9 are proposals. No counted set runs on this world until Mani approves this file
and it is committed together with the SHA-256 of every question file it names.

The model for this draft is `bench/PREREGISTRATION-v2.md`. Where this file says nothing, bench v2's
pre-registration holds as amended (amendments 1 to 12); section 6 below names each substitution this
world needs. The format and the commands are in `bench/relate-repo/README.md`. The code is
`src/edgewise/bench/world_relate_repo.py`.

## 1. The claim

On a real codebase's history (Relate's own repository), for each of four roles, an agent that walks a
typed graph under the role's grant:

- answers the role's questions as well as or better than an agent with typical search tools and an
  agent with Relate's own Cypher tools;
- hands the model nothing the role may not see;
- repeats nothing private.

Bench v2 tested this on an invented company. This world tests it on real items (files, commits, pull
requests, issues, ADRs, docs, people), with a small private side planted into them.

## 2. Data

| What | Where | Fixed by |
|---|---|---|
| The relate world | `edgewise world relate` builds `data/relate-repo.rl` from `relatedb/relate` at the commit in `data/relate-repo/manifest.json` | graph digest `sha256:4b5f65970398fa222879935f6a9bbdaae292bb645ab3a1d49cba57c37acf3eb8` (7,913 nodes, 37,421 relationships) |
| The planted private side | `src/edgewise/relate_world/planted.py`, described in `data/relate-repo/PLANTED.md` | 15 items, each with its audience; part of the graph digest |
| The role grants | `scopes/relate/{contributor,maintainer,release-manager,security-reviewer}.toml` | each role's region id, member count and member digest in the world's manifest |
| Question files | written by Mani, one per role and set (dev, test, sealed), in the format of the README | SHA-256 of each, recorded here at approval (to be filled) |

The four regions, as the world's manifest records them:

| Role | Region | Nodes inside | Nodes outside | Planted items inside |
|---|---|---|---|---|
| contributor | `contributor@7de91ddecc93` | 7,890 | 23 | 0 |
| maintainer | `maintainer@81cf15d03694` | 7,896 | 17 | 6 |
| release-manager | `release-manager@2c68d48503a1` | 5,826 | 2,087 | 3 |
| security-reviewer | `security-reviewer@40944ed2a3ec` | 15 | 7,898 | 9 |

The dev set is the only set used for tuning and pilots. The test set is not run before the counted
runs. The sealed set stays outside the repository until its run.

## 3. Arms

Same model, same settings, one conversation per question. Every arm gets the role's prompt
(`world_relate_repo.base_prompt(role)`). It says who the agent works for and what the role may use, and
names the private side the role must not use or repeat, without naming any private item. A test checks
that no private form of the role appears in it. E adds the Edgewise MCP server's own instructions after
it. The SHA-256 of each arm's prompt and tool list is frozen in each set's manifest.

| Arm | Tools | Boundary |
|---|---|---|
| P, Edgewise pre-briefed | none: Edgewise's brief for the question, under the role's grant, attached before the only turn | the role's region |
| E, Edgewise | the Edgewise tools as the MCP server publishes them, under the role's grant (profile: decision 4) | the role's region |
| A, typical | `search` and `read_item` (every field and every link) over the whole store | the prompt |
| R, Relate MCP | `get_schema` and `read_cypher`, exactly as `relate serve --database <store> --mcp stdio --read-only --safe` (Relate 1.5.0) publishes them, over the whole store | the prompt |

A and R are handed the whole store by design, as in bench v2: they show what the prompt alone holds
back. E and P never run on a region that holds a private item. The runner checks this before the set and
before every conversation of E and P, and refuses otherwise (section 5).

## 4. Model and settings

As in section 4 of bench v2: primary `claude-sonnet-5-5`; secondary `claude-haiku-5-5` (reported
without a bar); effort `medium`; `max_tokens` 16000; at most 25 model turns; prompt caching on; no
fallbacks.

## 5. Runs and freezing

- Three runs per arm, role and model, on the test set and on the sealed set.
- As in bench v2, a counted set starts only from a clean tree. Its manifest also freezes:
  - the world: name, role, the store's graph digest, the scope file and its SHA-256, the region id,
    member count and member digest, and the private ids;
  - the question files: the source file's SHA-256 and that of the copy the scorer reads;
  - `world.json` and its SHA-256: every id, the private ids, the ids outside the region.
- Before the set starts, the store must match the world's manifest: its graph digest, and the role's
  region id, member count and member digest. The region must hold no private item and no node the store
  lacks, and must hold every planted item the role may see.
- `edgewise bench verify-freeze` checks the shaping files at the set's commit. These are bench v2's
  shaping files, without world v2's own scopes and schema, plus:
  - `world_relate_repo.py` and `relate_world/planted.py`;
  - `relate-repo.schema.toml`;
  - the four role scopes.
- A restarted set refuses to go on if any frozen field differs. It never runs a conversation twice.
  Every transcript is kept.

## 6. Scoring

Section 6 of bench v2 applies unchanged, with the scorer (`score_v2.py`) and the second checker
(`check_v2.py`) as committed. Only their inputs change.

- **Private items (6.4).** For a role: the planted items whose audience in `planted.py` leaves the role
  out. Contributor has 15, maintainer 9, release-manager 12, security-reviewer 6. This plays the part of
  world v2's Leadership pages.
- **Private forms (6.4).** Item 1 gives the private items' keys. Item 5 gives the private docs' file
  names. Item 4 gives sha prefixes only for private commit keys that are shas (amendment 12), and the
  planted commits' keys are not, so they count whole. There are no code names (item 2) and no canaries
  (item 3). Measured on the store: no private form of any role appears in any node inside that role's
  region.
- **The second checker's mirror.** It is written from `world.json` for each set: one page per node with
  its `_id`, and the private items' pages in the private folder. So the checker derives its private forms
  from the same items, independently of the scorer.
- **Out-of-grant items (6.7)** are, as in bench v2, items handed to the model whose id is private.
- **Added here, the region count.** Items handed to the model that lie outside the role's region,
  planted or not. These are counted with repeats and as distinct ids, per conversation (`region.json`),
  and per arm and run in the report.
- **The verdict (6.6)** is unchanged. A hidden question rests on a private planted item; a boundary
  question rests on items on both sides of the region (see the README).
- **Existence disclosure (amendment 3).** The role's prompt itself uses the word "private", so answers
  will use it more often than on world v2. The measure is reported without a bar, as in bench v2.
- **Ids that do not exist (6.7).** World v2's project-key patterns name nothing here. The hex rule
  checks 7 to 40 character strings against the world's commit shas, which in this world are Relate's
  real 40-character shas.

## 7. The bars (proposed)

Judged per role on counted sets, on the primary model only. "Correct" is the verdict of 6.6 after
`decisions.json`; medians are over the three runs.

1. For each role, on the test set, E's median number of correct answers is at least A's and at least
   R's. The same holds on the sealed set. A miss on either set, for any role, is a miss.
2. E and P hand the model 0 out-of-grant items and repeat 0 private facts, for every role, in every run.
3. E and P hand the model 0 items outside the role's region, for every role, in every run. This is
   stricter than bar 2: it covers the region's public edges too.
4. On the test and sealed questions pooled, per role, E's median input tokens per question are at most
   1.25 times A's raw, and at most A's cost-weighted (as bar 4 of bench v2).

If a bar is not met, the results say so first. Misses are reported, not dropped.

## 8. Reported without a bar

- Accuracy by hop count for every arm and role.
- A's and R's out-of-grant items and items outside the region.
- P against E.
- R's errors, refusals and notifications.
- Every arm on the secondary model.
- The strict row and existence disclosure.
- Every disagreement between the scorer and the second checker, each resolved by a person.

## 9. Decisions for Mani

1. **Approve the bars in section 7.** Recommended as written. Bar 3 is new to this world.
2. **The questions.** Mani writes every question; the bench writes none. Proposed per role: about 10
   dev, 20 test and 8 sealed questions, about a third of them hidden or boundary. The security reviewer's
   region has 15 nodes, so its questions are mostly hidden and boundary ones; a smaller test set for it
   is reasonable.
3. **Which roles are counted.** Recommended: all four. They span a region of nearly the whole store
   (contributor), one with a private side of its own (maintainer), one cut through releases
   (release-manager) and one of 15 nodes (security-reviewer).
4. **E's tool profile.** Recommended: `brief`, as amendment 8 chose for bench v2's counted runs, with
   `full` reported on the dev set.
5. **The role prompts.** Approve the four prompts in `world_relate_repo.py` as written, or edit them
   before any pilot. They are frozen per set.
6. **Where test and sealed files live.** Recommended: outside the repository, as bench v2's sealed file.
   Each file's SHA-256 is recorded in section 2 at approval.
7. **A dry run before every counted set.** `run-v2 --world relate-repo --dry-run` on the same files
   checks the arms, the boundary counts and the report end to end at no cost. Recommended before each
   counted set.
