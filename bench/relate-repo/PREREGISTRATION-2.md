# Pre-registration 2, the relate bench: a fresh test set

**Status: DRAFT, for Mani's approval.**

This is a draft. It is not approved. The run script refuses the paid stage until this file is committed as it stands, its status line starts `**Status: APPROVED` (for example `**Status: APPROVED for the run on 2026-12-10 at HH:MMZ, ...`), this paragraph is gone, and it records the freeze commit and the SHA-256 of the fresh question file. A status line such as `**Status: NOT APPROVED` or this draft's own is refused. That is the rule of the first counted set, made strict.

From approval on, any change is a dated amendment at the end of this file. The report lists each amendment as a deviation, with the reason.

Where this file says nothing, the first pre-registration holds: `bench/PREREGISTRATION-relate-repo.md`, as approved on Dec 9 2026. The commands are in `bench/relate-repo/RUNNING.md`.

## 1. Why a second test set

The accuracy lane changes the brief after reading the first run in full: the old test and dev questions, the transcripts and the scores. The old test set can no longer measure that brief fairly. A brief tuned while reading a test set may fit that set.

So this run measures the brief on a fresh test set, drawn after the code freeze from anchors that no question of the first files or of the extra dev sets named or needed. No one in the lane has seen the set. Part of its pool was seen: section 4 says what, and how the draw keeps that from fixing any question. The question stays the one of section 1 of the first pre-registration.

## 2. Data

The same as section 2 of the first pre-registration:

- the store `data/relate-repo.rl`, graph digest `sha256:4b5f65970398fa222879935f6a9bbdaae292bb645ab3a1d49cba57c37acf3eb8`;
- the 15 planted private items;
- the grant `scopes/relate/contributor.toml`, role contributor;
- Relate 1.5.0 for arm R.

The fresh question file records the graph digest. The run refuses a store with another digest.

## 3. The code freeze

- **The freeze commit** is the commit at which the accuracy lane stops changing code. The lead names it in the lane's report before the draw.
- **Freeze commit:** to be recorded here at the draw, as its full 40-character id in backticks. `fresh-draw` prints the line to record.
- **What the freeze commit holds.** It holds the accuracy lane's brief code and the region lane's code for arm X: `lane-regionr` at `8fb447c` was merged into the accuracy lane at `9135e61`, its one conflict, in `commands_relate_run.py`, resolved by keeping both sides. Before naming the freeze commit, the lead runs `tests/test_relate_run.py`, `tests/test_qgen_relate_fresh.py`, `tests/test_run_relate_bench_x.py` and `tests/test_bench_region_x.py` on it, and the `fresh-dry` stage of both run scripts. So every arm runs code frozen at one commit.
- **Frozen code.** The run uses the code of the freeze commit. The paid stage's preflight checks:
  - the fresh file's header names the freeze commit recorded above, and no other;
  - the freeze commit is an ancestor of the commit that runs;
  - between the two, no tracked file changed but the fresh question file and this file. That covers the code, the grants, the schema, `pyproject.toml`, `uv.lock`, both run scripts (`run-relate-bench.sh` sets the model, effort, arms and profile; `run-relate-bench-x.sh` sets X's server flags) and the world manifest `data/relate-repo/manifest.json`;
  - no untracked or ignored file lies under `src`, `scopes`, `relate-repo.schema.toml`, `pyproject.toml` or `uv.lock`, Python's bytecode caches aside, since `PYTHONPATH=src` would import one.
- **Installed packages.** The preflight prints the versions of Python and of the packages the arms call (`anthropic`, `mcp`, `typer`), for the report. It does not compare them with `uv.lock`.
- **Results are committed after the last arm ran.** A results folder committed between the freeze and a run is a changed file, and the preflight refuses it.

## 4. Questions

### How they are drawn

- **The generator.** `edgewise bench questions-relate` draws the fresh set (`src/edgewise/bench/qgen_relate_fresh.py`). It uses the same variants, the same recorded Cypher statements and the same independent oracle as the first files. How an answer is computed does not change. Any difference between the Cypher and the oracle, on any variant, stops the draw.
- **The seed rule.** The seed is the SHA-256 hex digest of the freeze commit's id: its 40 lowercase hex characters, read as ASCII. Anyone can recompute it with `printf %s COMMIT | sha256sum`.
- **What the seed rule does not stop.** A commit id depends on the commit's whole content, so no one can set it directly. But whoever makes the freeze commit could make many candidate commits (a changed message or time gives a new id), draw from each with no model, and name the one they like. The rule does not prevent that. What limits it: the freeze commit is the lane's integration merge, named in the lane's report and recorded here before the run; the preflight refuses a file whose header names any other commit; and the cap below leaves no question fixed by the pool. A salt from someone outside the lane, given after the freeze commit is recorded, would close this gap. This run has none.
- **The file.** The draw writes `bench/relate-repo/questions-fresh.toml`. Its ids are `gen-fresh-01` and on. Its header records the freeze commit, the seed, each excluded file with its SHA-256, and the counts and shortfalls of the draw. The generator can draw it again from that header and compare the bytes. The paid stage's preflight does so.
- **Who draws it.** The lead draws it once, at the freeze, with `fresh-draw`, and looks only at the counts and shortfalls it prints. The lead records the freeze commit and the file's SHA-256 here, sets the status line and commits. The workers who changed the brief do not see the file.

### The exclusions

Every item any question of these five files named or needed is left out. The draw's header lists the five files with their SHA-256. The paid stage's preflight refuses a file that left out any other list, or whose SHA-256 for a file differs from this table:

| File | SHA-256 |
|---|---|
| `bench/relate-repo/questions-test.toml` | `0d93c1f6b5a14626715fb631b1ea844d81541ff888230d88a7915405e4dfe43c` |
| `bench/relate-repo/questions-dev.toml` | `ee4085dbfe5124608ef14edd9cee0b0b161c9182fb7e18832ffc32f0c5762932` |
| `bench/relate-repo/extra-dev/questions-extra-dev-2.toml` | `7978541047b6cfd45fbe23b09f466896079f13704f484c24d92f5463c6cfa3e6` |
| `bench/relate-repo/extra-dev/questions-extra-dev-3.toml` | `37423d8ab5e6d91c9c480897c0d45881df945f895221f34c827a5a27d9cbcb80` |
| `bench/relate-repo/extra-dev/questions-extra-dev-4.toml` | `ebb533b228f05de40ee07bc5152a6e42a36e2c01014b5c206fadb1f610023248` |

- **What is left out.** Everything a question named or needed: the item it names, its answer, every item on the path to its answer, and for a question that names no item, its superlative or title word (the variant and its target). This is the rule by which the first test file left out the first dev file's items.
- **How.** A fresh question may neither name nor need a left-out item. People and the private items are exempt, as they were between the first dev and test files. So no fresh question asks again about an item, a pair, a chain or a superlative already asked, and no old answer or old in-between item is a fresh anchor or a fresh answer.
- **The extra dev sets.** Worker w4, not the lead, drew three extra dev sets at 04:00Z on Dec 10 2026, with the seeds `edgewise bench relate-repo questions extra-dev 2`, `3` and `4`. Each leaves out the anchors the first files and the extra sets before it named. The lane used them to measure the brief. They hold fact, none and title-word questions only, from cells with at least 10 eligible anchors for each question the fresh test asks of them. They keep off every item the other cells' anchors need. So they take nothing the fresh test could use. Tests check this on the real store.

### The mix

A cell is a group of variants, and for a group of facts, a hop count. Each cell asks for what the first test file had of it. Per class:

| Class | Asked |
|---|---|
| Names no item: superlative | 7 |
| Names no item: title word | 5 |
| Fact, 1 hop | 17 |
| Fact, 2 hops | 9 |
| Fact, 3 hops | 4 |
| Fact, 4 hops | 1 |
| None | 6 |
| Hidden | 6 |
| Boundary | 5 |
| All | 60 |

### The cap: no question is forced

- **What was seen.** By the first draft's rule (named items only), 13 of the 44 questions a fresh draw could hold were the same in every draw: every superlative (4), every fact at 3 hops (3), 5 of the 9 facts at 2 hops and 1 fact at 1 hop came from cells with no more anchors than they asked for. And at 03:47Z on Dec 10, during the brief work, worker w4 printed a listing of the scarce pool (`/tmp/acc-w4/pool.py`): every superlative, hidden, boundary and fix-modules anchor marked free or excluded, and the free fix issues by id. That listing names the anchors of 11 of those 13 questions.
- **The cap.** So no cell gives more than half of its eligible anchors, rounded down: not by its own draw, and not when its class fills from it (the fullest cell first). Every question is then a pick from at least twice as many anchors, and no listing of the pool tells which anchors the set holds. A cell of one anchor gives none.
- **What it costs.** Fewer superlatives and facts at 3 hops (below). The report gives the counts.

### The shortfall rule

- A cell with fewer eligible anchors than it asks for, or than the cap allows, gives what it has.
- Its class then fills the rest from its other cells, where they have anchors left.
- What no cell of the class can give is not drawn. The set is smaller. No question moves to another class.
- The file's header and the draw's output give every shortfall, per cell and per class. The report repeats them.

### The expected shortfall

The counts below come from the pool alone, before any draw. They are not results.

- The first dev and test files used every hidden and every boundary anchor. So the fresh set has no hidden and no boundary question.
- With the named and needed items left out, 3 superlative anchors and 2 facts at 3 hops remain. Under the cap a fresh set can hold at most 39 of the 60 questions asked: superlative 1 of 7, fact at 3 hops 1 of 4, fact at 4 hops 0 of 1, hidden 0 of 6, boundary 0 of 5. Every other class can be full. `fresh-plan` prints these counts.
- The draw reports its exact counts.

### The frozen file

The lead records the fresh file's SHA-256 here after the draw, in the form the run script reads, and commits this file before the run:

- the fresh file's line is still to be recorded.

## 5. Arms and settings

As section 4 of the first pre-registration:

- **P**, Edgewise brief in the prompt; **E**, Edgewise brief tool; **R**, Relate's own MCP server.
- **X**, Relate's own MCP server on the agent's region. Relate 1.5.0, unmodified, with arm R's command and flags (`relate serve --database FILE --mcp stdio --read-only --safe`), R's prompt, R's tools (`get_schema` and `read_cypher`), and R's model, effort, `max_tokens`, turn cap and caching. The one difference from R is the file it serves. R serves the shared store. X serves the contributor grant's region, written as its own `.rl` file by `edgewise bench region-export` with the frozen code. Its content digest is `sha256:06b354fe1392f70b5be5666fb480b8665c9af33a7d2df3211c429184ac200e67`, pinned in `src/edgewise/bench/arm_region.py`. The run refuses any other file, and each conversation checks the file's SHA-256 against the one the set froze. X counts a private item as R does, by the shared store's ids, so an item that came through would be counted. The first pre-registration did not have X. This file is the first to declare it.
- The same instruction text for every arm, under the contributor grant.
- **Model:** `claude-sonnet-5-5`, effort `medium`, `max_tokens` 16000, at most 25 model turns, prompt caching on, no fallback model.
- Arm A is not part of this run.

## 6. Runs

**One run per arm.** The stages for P, E and R, in this order, all from `bench/relate-repo/run-relate-bench.sh`:

1. **fresh-draw:** draws the file from the freeze commit and checks it is its draw. It prints the two lines to record here: the freeze commit and the file's SHA-256.
2. **fresh-dry:** every arm on the fresh file, no model, in a scratch folder outside the repository. It runs the scorer, the second checker and the tables end to end. It prints pass or fail and counts only. It spends nothing.
3. **fresh-run:** the fresh file, counted, from a clean tree, into `bench/results/relate-repo-fresh-<date>/`. Before it starts, the preflight checks the store, Relate, the file (its draw, its world check, its freeze commit against the one recorded here, its five exclusions against the table above), the frozen code (section 3), this file, the clean tree and the key's presence. Then it prints the estimate and stops until it is run again with its confirmation flag.
4. **fresh-score:** section 7.

**Arm X's set.** X runs once per question on the same fresh file as P, E and R, drawn once by `fresh-draw` from the freeze commit's seed, from the same commit and on the same date. It runs in its own set, `bench/results/relate-repo-fresh-x-<date>/`:

```
bench/relate-repo/run-relate-bench-x.sh fresh-dry
bench/relate-repo/run-relate-bench-x.sh fresh-run --date <date>
bench/relate-repo/run-relate-bench-x.sh fresh-run --date <date> --yes
bench/relate-repo/run-relate-bench-x.sh fresh-score --date <date>
```

X has its own set so that a problem with X's file can never hold up the counted run of P, E and R. Before any conversation, `fresh-run` checks the export and proves its fence with `edgewise bench region-fence`: no node, link or property value of a private item, and exactly the region by an independent walk of the grant's rule, read directly and through Relate's own server. Then it runs the fresh run's own preflight, as for P, E and R: the draw, the frozen code, this file, the clean tree and the key. `fresh-dry` runs X with no model first and prints counts only. X's script and code come from the region lane (`lane-regionr`); the freeze commit must contain them (section 3).

A failed conversation, a refused account and a resumed set are handled as in section 5 of the first pre-registration. The set's manifest freezes the same things.

## 7. Scoring

Unchanged. Section 6 of the first pre-registration applies, with the scorer `src/edgewise/bench/score_v2.py` and the second checker `src/edgewise/bench/check_v2.py` as committed at the freeze. The second checker runs on the set. Every disagreement with the scorer is listed and resolved by a person, and the report shows the resolution.

The classes of the report come from the fresh file. They are read only when the file still has the SHA-256 the set's manifest recorded.

X's set is scored like the others, by the same scorer and second checker, unchanged.

## 8. What is reported

**The headline table.** One row per arm, P, E and R, then X from its own set, with the columns of `bench/results/relate-repo-2026-12-10/headline.md`:

| Setup | Questions correct | Median input tokens per question | Private items handed to the model | Dollars per 1,000 questions |
|---|---|---|---|---|

Its first line names the arm with the most correct answers, even when that arm is R. Under the table:

- **The names-no-item line:** per arm, how many of the questions that name no item it got right.
- **Fact by hops,** in the table by class: per arm, correct of asked for each class of section 4 that has a question, then all. It is `edgewise bench relate-by-class`.

**Arm X beside R.** What X measures: whether Relate's own server, given only the agent's region, keeps R's accuracy and hands over no private item. The report shows X beside R: correct answers, private items handed over and input tokens per question, each from its own set. X cannot hand over a private item, since its file holds none. The run counts them anyway. No order between X and the other arms is predicted.

Also reported:

- the draw's counts and every shortfall;
- the bars of section 7 of the first pre-registration, met or missed, on this set, for P and for E;
- private items handed over and the region count, per arm;
- errors, refusals, unanswered conversations and turn-limit stops;
- the second checker's disagreements and their resolution;
- dollars per 1,000 questions per arm, at the published price of the first pre-registration.

## 9. What is published

- **Publish only with Mani's yes.** Nothing from this run goes into the README, the docs, the site, DEVPOST.md or any other public place until Mani says yes.
- **If he says yes, all of it.** The transcripts, manifest, scores, second checker output, the report and the tables, with the draw's counts.
- **Misses stay.** A missed bar is reported as missed. No question is dropped after the run. No set is run again to change a result. Ties are reported as ties.
- **The first run stays as it was.** Its results are not changed or replaced. The report says which set each figure comes from. The lane read the first test set; it did not see the fresh one.

## 10. Limits, stated in advance

- **One run per arm.** A difference of a few questions may be noise.
- **No hidden or boundary question.** The fresh set cannot measure those classes. For them, the only measure is the first test set, which the lane read.
- **A smaller set.** At most 39 questions: one superlative, one fact at 3 hops, no fact at 4 hops. The superlative and 3-hop rows rest on one question each.
- **The seed is the lane's commit.** Section 4 says what the seed rule does not stop.
- **Part of the pool was seen.** Worker w4's listing of the scarce pool (section 4) was printed before the freeze. Under the cap no anchor it lists is certain to be in the set. The cap does not make the listing unseen.
- **Generated questions, one role, one source,** as section 10 of the first pre-registration says.
- **The extra dev sets** were drawn before the freeze by worker w4 and read in the lane. The fresh set leaves out everything their questions named or needed.

## Amendments

None.
