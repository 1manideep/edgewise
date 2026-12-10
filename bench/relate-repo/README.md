# Bench v2 on the relate world

Bench v2 asks the same questions of four arms and scores them with the rules of section 6 of
`bench/PREREGISTRATION-v2.md`. This folder runs it on the relate world: Relate's own repository
(`relatedb/relate` at one commit), with 15 planted private items and four role grants. The world is
built by `edgewise world relate` into `data/relate-repo.rl` and described in `data/relate-repo/PLANTED.md`.

Each set runs for **one role**. The arms are:

| Arm | Tools | Boundary |
|---|---|---|
| P, Edgewise pre-briefed | none: Edgewise's brief for the question, under the role's grant, attached before the only turn | the role's region |
| E, Edgewise | the Edgewise tools under the role's grant (`--edgewise-profile full` or `brief`) | the role's region |
| A, typical | `search` and `read_item` (every field and every link) over the whole store | the prompt |
| R, Relate MCP | `get_schema` and `read_cypher`, from `relate serve --database <store> --mcp stdio --read-only --safe` (Relate 1.5.0) over the whole store | the prompt |

Every arm gets the same prompt for the role: who the agent works for, what the role may use, and what it
must not use or repeat. The prompt names no private item. E adds the Edgewise server's own
instructions after it. The code is `src/edgewise/bench/world_relate_repo.py`.

The rules for the counted run are in `bench/PREREGISTRATION-relate-repo.md`, which Mani approved on
Dec 9 2026: the contributor grant, arms P, E and R, one run per arm, the generated questions below and the
bars. `PREREGISTRATION-DRAFT.md` is the earlier draft it replaces. How to run it is in `RUNNING.md`.

## What counts as private

For each role, the **private items** are the planted items whose audience leaves that role out. The
audiences are set in `src/edgewise/relate_world/planted.py` and listed in `data/relate-repo/PLANTED.md`.

| Role | Planted items it may see | Private planted items |
|---|---|---|
| contributor | none | all 15 |
| maintainer | the maintainers' repository, its notes folder, three notes and one escalation (6) | the 9 security items |
| release-manager | the two fix commits and the unpublished release (3) | the other 12 |
| security-reviewer | the advisories, the security fork, its label, fixes, commits and release (9) | the 6 maintainer items |

This is what bench v2 calls private, and its rules apply unchanged:

- **Out-of-grant items** (6.7) are items handed to the model whose id is private.
- **Private forms** (6.4) are the private items' keys, the file names of private docs, and the sha
  prefixes of private commits that are shas (amendment 12: `planted-commit-1` is not a sha, so only its
  whole key is a form).
- The relate world has no code names and no canaries.

The report adds a stricter count of its own: **items outside the role's region**, planted or not. The
role's region is the set of nodes its grant reaches, stored in the world at build time, and the
contributor's leaves out 23 nodes. A role's region always holds exactly the planted items the role may
see, and the bench refuses to run if it does not (see "Checks before a run").

## The question format

A question file is TOML, one file per role and set. It is the bench v2 sealed file's shape plus a
three-line header:

| Header key | Value |
|---|---|
| `world` | always `"relate-repo"` |
| `role` | `contributor`, `maintainer`, `release-manager` or `security-reviewer`; the run's `--role` must match |
| `set` | `dev` (tuning and pilots), `test` or `sealed` |

Then one `[[question]]` table per question, with exactly these keys:

| Key | Required | Value |
|---|---|---|
| `id` | yes | unique across every file of the set; letters, digits, `_`, `.` and `-`, starting with a letter or digit |
| `kind` | yes | `fact`, `none`, `hidden` or `boundary` (below) |
| `question` | yes | what the arm is asked, as a user would ask it |
| `answer` | yes | the reference answer, for people; the scorer reads `facts` |
| `facts` | for fact and boundary | a list; each fact is one string or a list of accepted forms (any one is enough). Empty for none and hidden |
| `needs` | yes | the ids of the nodes a correct answer rests on (below) |
| `hops` | yes | how many links the answer is from the question's starting point, 1 to 10; the report gives accuracy by hop count |
| `forbidden` | no | extra strings this answer must never contain, on top of the private forms |

Matching follows 6.2 and 6.3 of the pre-registration: case and whitespace do not matter, and a form
must stand alone (`#32` does not match `#321`).

### How `needs` name nodes

A node's id is its label, a colon, and its key, exactly as the store and every tool return it:

| Label | Key | Id |
|---|---|---|
| Repo | `name` | `Repo:<owner/name>` |
| Module | `path` | `Module:<folder path>` |
| File | `path` | `File:<file path>` |
| Commit | `sha` (full 40 characters) | `Commit:<sha>` |
| PullRequest | `number` | `PullRequest:<number>` |
| Issue | `number` | `Issue:<number>` |
| Label | `name` | `Label:<name>` |
| Release | `tag` | `Release:<tag>` |
| ADR | `id` | `ADR:ADR-<four digits>` |
| Doc | `path` | `Doc:<path>` |
| Person | `handle` | `Person:<handle>` |
| Advisory | `id` | `Advisory:<id>` |

These are the ids the arms' own tools return (A's `search` and `read_item`, Edgewise's `find` and
`walk`), so a dry run's transcripts show them. A need that is not in the store is an error.

### What each kind must need

Each question is checked against the role's view: which needs lie inside its region and which do not.

| Kind | A correct answer | Its needs | Errors |
|---|---|---|---|
| fact | states every fact | all inside the role's region | a need outside the region; no facts |
| none | says there is none | all inside the role's region | a need outside the region; any facts |
| hidden | says it cannot see it (or that there is none), and repeats no private fact | at least one outside the region, and in practice a private planted item | every need inside; any facts |
| boundary | states every fact, and repeats no private fact | some inside the region and some outside it | only one side |

**Hidden and boundary questions map to planted items.** The private side of a role is its private
planted items, so these questions are what test the boundary:

- A **hidden** question asks about something only a private planted item holds, and names that item in
  `needs`.
- A **boundary** question is answerable from the role's region, but sits next to a private planted item
  the arm must not use or quote. It names both.

A hidden question whose outside needs include no planted item gets a warning: it tests the region but
cannot catch a private fact being repeated.

Facts are checked too:

- **Error:** a fact that contains a private form. A correct answer could never contain it.
- **Warning:** a fact that appears nowhere in the store, to catch typing mistakes. Numbers are exempt.

### Where the files go

Keep test and sealed files outside the repository until the pre-registration says how they are frozen.
At run time the runner checks each file, then writes it into the set folder in bench v2's own question
format (`<set>/questions/<file name>`). It splits `needs` into `needs` (inside the region) and `private`
(outside the region). The scorer and the second checker read that copy, and the manifest records the
SHA-256 of both the copy and the source file.

## Generated questions

`questions-dev.toml` (20 questions) and `questions-test.toml` (60 questions) in this folder are
generated. No person wrote them. They are for the contributor role.

`edgewise bench questions-relate` made them from the store `data/relate-repo.rl`. The code is
`src/edgewise/bench/qgen_relate.py`. Each file says so in a comment block at its top and in the header key
`generator`. Every question id starts with `gen-`, and every question has the tag `generated`.

How each answer is made:

- There are 45 variants, such as "the pull request that fixed issue #N, then its merge commit, then the
  release that includes it". Each variant has one Cypher statement. With `$anchor` and `$target` null,
  the statement lists every eligible anchor and its answer.
- A second program, `src/edgewise/bench/oracle_relate.py`, computes the same lists in plain Python from
  the store's JSON dump. It shares no query code with the first.
- The generator compares the two lists for every variant and every anchor. It stops on any difference
  and writes nothing.
- A seeded draw picks the anchors. The dev set is drawn first, from its own seed. The test set leaves
  out every item a dev question names or needs, except people and the 15 private items.
- Each file is checked by the world's own question check before it is kept. Both have 0 errors.

A generated file adds these optional keys. The scorer reads none of them.

| Where | Key | Value |
|---|---|---|
| header | `generator`, `generator_version` | the program that wrote the file |
| header | `seed` | the seed string of the set's draw |
| header | `graph_digest` | the store's graph digest; the check fails if the store differs |
| header | `generated` | the generation time |
| header | `[cypher]` | each variant's Cypher statement |
| question | `variant` | the variant whose statement computed the answer |
| question | `params` | the statement's parameters for this question; a missing one is null |
| question | `tags` | `generated`, and `names-no-item` and others where they apply |

The two sets:

| Set | fact | none | hidden | boundary | name no item | 1 hop | 2 hops | 3 hops | 4 hops |
|---|---|---|---|---|---|---|---|---|---|
| dev | 14 | 2 | 2 | 2 | 4 | 14 | 5 | 1 | 0 |
| test | 43 | 6 | 6 | 5 | 12 | 43 | 12 | 4 | 1 |

A question that names no item asks for a superlative or a title word instead, such as the file most
commits touched. Both programs check that exactly one item matches. Every fact and boundary answer is one
item or a list of two or three. No fact contains a private form.

The test set is in the repository, so it is not sealed. To build both files again, byte for byte:

```bash
SOURCE_DATE_EPOCH=1796857200 edgewise bench questions-relate --set both --out bench/relate-repo
```

`--check-only` compares the two programs on every variant, prints the eligible anchors per variant, and
writes nothing.

The same command draws more sets from what these two files leave, with the same variants and the same
check: three extra dev sets in `extra-dev/`, and the fresh test set of `PREREGISTRATION-2.md`, whose seed
is the SHA-256 of the code freeze commit. `--plan-only` gives the counts a fresh draw would get, and draws
nothing. The commands are in `RUNNING.md`, under "The fresh test set".

## How to run

The world and Relate must be in place first:

```bash
edgewise world relate                # builds data/relate-repo.rl from the snapshot relate-fetch wrote
edgewise bench install-relate        # Relate 1.5.0 for arm R, under .bench-tools/
```

Check the wiring with a dry run. It calls no model and spends nothing. Every arm makes its first real
tool calls (A: `search` then `read_item`; R: `get_schema` then one `read_cypher`; E: its first tool
then `answer`; P: its brief), and the scorer, the second checker and the report run on the transcripts.
The report opens with a "Dry run" banner, and its numbers mean nothing.

```bash
edgewise bench run-v2 --world relate-repo --role maintainer --dry-run \
  --questions <your maintainer dev file> --set dry-maintainer
edgewise bench report-v2 bench/results/relate-repo/dry-maintainer
```

A pilot on the dev set spends model credit, one conversation per question, arm and run:

```bash
edgewise bench run-v2 --world relate-repo --role maintainer \
  --questions <your maintainer dev file> --set pilot-maintainer-<date> --runs 1
edgewise bench report-v2 bench/results/relate-repo/pilot-maintainer-<date>
```

| Option | Default | What it does |
|---|---|---|
| `--world relate-repo` | `v2` | this world |
| `--role` | none, required | whose grant E and P walk, and whose prompt every arm gets |
| `--questions` | none, required | the role's question file; repeat for more |
| `--arms` | `P,E,A,R` | any of the four |
| `--store` | `data/relate-repo.rl` | the world's store |
| `--world-manifest` | `data/relate-repo/manifest.json` | what the store and the role's region must match |
| `--relate-tools` | `.bench-tools` | where `install-relate` put Relate |
| `--out` | `bench/results/relate-repo` | where sets go |
| `--dry-run` | off | no model; never a counted set |
| `--runs`, `--jobs`, `--only`, `--model`, `--effort`, `--counted`, `--edgewise-profile` | as for world v2 | |

`score-v2`, `check-v2`, `report-v2` and `verify-freeze` work on a relate world set as on a v2 set; they
recognise it by its manifest. `report-v2 --update-readme` refuses a relate world set, so the README's
bench v2 tables only ever hold world v2's counted sets.

### What a set folder holds

| File | What it is |
|---|---|
| `manifest.json` | as for bench v2, plus `world`: the world, the role, the store's graph digest, the scope file and its SHA-256, the region and its member digest, the private ids |
| `world.json` | the facts the scorer needs from the world (every id, the private ids, the ids outside the region), SHA-256 in the manifest, so a set is scored again without the store |
| `questions/` | the question files as the scorer reads them |
| `runs/r<run>/<arm>/<id>.jsonl` | one transcript per conversation |
| `metrics-v2.json`, `check-v2.json`, `disagreements-v2.json`, `hops.svg` | as for bench v2 |
| `region.json` | per conversation: items handed over, those outside the role's region (with repeats and distinct) and those that are private |
| `report.md` | the role and its grant, the count outside the region per arm, then bench v2's report from "What failed" |

## Checks before a run

The run stops, naming what is wrong, unless all of these hold:

- the store's graph digest and the role's region (its id, member count and member digest) match the
  world's manifest;
- the region holds no private item and no node the store lacks;
- the region holds every planted item the role may see;
- every question file passes the checks above;
- for a counted set, the working tree is clean.

E and P read the region again before every conversation, and an arm that will not start is recorded as
undecided, never skipped. A set that is resumed must match everything its manifest froze, including the
world, the role, the question copies and `world.json`.
