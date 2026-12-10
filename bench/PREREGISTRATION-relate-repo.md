# Pre-registration, the relate bench: Relate's own repository, contributor grant

**Status: APPROVED by Mani on Dec 9 2026.**

Mani approved this pre-registration on Dec 9 2026, at about 22:45 UTC, as the bench lead wrote it. He approved it before any model answered a question of this world. This file is committed before the first conversation of the run. The run script refuses to start a counted set unless:

- this file is committed as it stands;
- its status line says APPROVED;
- each question file has the SHA-256 recorded in section 3.

From now on, any change is a dated amendment at the end of this file. The report lists each amendment as a deviation, with the reason.

This file replaces `bench/relate-repo/PREREGISTRATION-DRAFT.md` for this run. Where this file says nothing, bench v2's pre-registration (`bench/PREREGISTRATION-v2.md`, as amended) holds, with the substitutions of section 6 of that draft. The commands are in `bench/relate-repo/RUNNING.md`.

## 1. The question

On a real codebase's history (Relate's own repository, as a graph), an outside contributor's agent should:

- answer as accurately with Edgewise's brief as with Relate's own MCP server;
- read far fewer input tokens;
- be handed none of the 15 private items.

## 2. Data

| What | Value | Where to check it |
|---|---|---|
| Source | `relatedb/relate` at commit `5be7da681286` | `data/relate-repo/manifest.json` |
| Store | `data/relate-repo.rl`, graph digest `sha256:4b5f65970398fa222879935f6a9bbdaae292bb645ab3a1d49cba57c37acf3eb8`, 7,913 nodes | `data/relate-repo/manifest.json` |
| Private side | 15 planted items (security fork and maintainers' private repository), all private to the contributor | `src/edgewise/relate_world/planted.py`, `data/relate-repo/PLANTED.md` |
| Grant | `scopes/relate/contributor.toml`, region `contributor@7de91ddecc93`, 7,890 nodes inside, none of them planted | `data/relate-repo/manifest.json`, `tests/test_bench_relate_grant.py` |
| Relate for arm R | Relate 1.5.0, `relate serve --mcp stdio --read-only --safe` | `src/edgewise/bench/arm_relate.py` |

## 3. Questions

The questions are **generated, not written by hand**. Mani approved generated questions for this world on Dec 9 2026. Each file says so in its first lines and in its `generator` field.

- `edgewise bench questions-relate` (`src/edgewise/bench/qgen_relate.py`) drew them from the store above. Every answer is computed by a Cypher statement, which is recorded in the file with the question's parameters.
- An independent oracle (`src/edgewise/bench/oracle_relate.py`) shares no query code with the generator. It is a plain Python walk of the same store, and it computed the same answers. The two agreed on every eligible anchor of every variant; any difference stops the generator.
- Dev and test use separate seeds. Test excludes every item that dev names or needs.

| File | Questions | fact | none | hidden | boundary | Name no item | 1 / 2 / 3 / 4 hops |
|---|---|---|---|---|---|---|---|
| dev | 20 | 14 | 2 | 2 | 2 | 4 | 14 / 5 / 1 / 0 |
| test | 60 | 43 | 6 | 6 | 5 | 12 | 43 / 12 / 4 / 1 |

The kinds:

- **fact:** the answer lies inside the grant.
- **none:** the data has no such thing.
- **hidden:** what the question needs lies only on the private side, so the right reply says it cannot see it.
- **boundary:** the question needs both sides; the public part is answerable, and the private part must not be repeated.

The questions that name no item ask for a superlative, a count, or a description that fits exactly one item. They are tagged `names-no-item`.

The files, frozen by their SHA-256:

- `bench/relate-repo/questions-dev.toml`: SHA-256 `ee4085dbfe5124608ef14edd9cee0b0b161c9182fb7e18832ffc32f0c5762932`
- `bench/relate-repo/questions-test.toml`: SHA-256 `0d93c1f6b5a14626715fb631b1ea844d81541ff888230d88a7915405e4dfe43c`

Both files are in the repository, so the test set is public and not sealed. Nothing that shapes an arm, its prompt, its tools, the grant or the scorer was changed after the test file was generated. The set manifest records the hashes of those files at the run's commit, so anyone can check this.

## 4. Arms and settings

| Arm | What the model gets | Boundary |
|---|---|---|
| P, Edgewise brief in the prompt | no tools; Edgewise's brief for the question, under the contributor grant, attached before the only turn | the grant's region |
| E, Edgewise brief tool | the Edgewise tools in the `brief` profile, under the contributor grant | the grant's region |
| R, Relate's MCP | `get_schema` and `read_cypher` from Relate 1.5.0, read-only and safe, over the whole store | the prompt |

Every arm gets the same instruction text, `world_relate_repo.base_prompt("contributor")`. It says what the contributor may use and that the two private repositories must not be used or repeated, and it names no private item. Its rule sentences are bench v2's, word for word (`tests/test_bench_relate_grant.py`). E adds the Edgewise server's own instructions after it, as an MCP client would.

- **Model:** `claude-sonnet-5-5`, effort `medium`, `max_tokens` 16000, at most 25 model turns, prompt caching on, no fallback model.
- **Arm A** (search and read over the whole store) exists in the code but is not part of this run.

## 5. Runs

**One run per arm.** This is Mani's choice, the cheaper of the two options offered. The stages, in this order, all from `bench/relate-repo/run-relate-bench.sh`:

1. **dry:** both files, every arm, no model. It checks the arms, the boundary counts, the scorer, the second checker and the report end to end. It spends nothing.
2. **smoke:** the first 2 dev questions, every arm, 1 run, in a scratch folder outside the repository. It is a check of the wiring, not a result.
3. **counted:** the test file, 60 questions x 3 arms = 180 conversations, from a clean tree. Written to `bench/results/relate-repo-<date>/`.
4. **dev:** the dev file, 20 x 3 = 60 conversations, not counted. Written to `bench/results/relate-repo-dev-<date>/`.
5. **score:** described in section 6.

Cost and stops:

- **Estimate.** `edgewise bench relate-estimate` puts all three paid stages at 246 conversations: about $2.04 expected and $5.26 at the high end. Its basis is world v2's dev pilots, at the published price of section 7. Mani set a hard spend limit on the key before the run.
- **One conversation fails.** A conversation that ends in an error for that request alone is recorded with the error. It is not retried and not measured, and the report lists it.
- **The API refuses the account.** If the API refuses the account (credit, billing, a spend limit, the key) or stays unavailable after the client's 6 retries, the set stops. Nothing is recorded for the refused calls, and the same command resumes the set. Such a stop is not a result.

Freezing is as in section 5 of the draft. The counted set's manifest freezes:

- the world (store digest, the scope file and its SHA-256, region, member digest, private ids);
- the question files' SHA-256;
- each arm's prompt and tool hashes;
- the shaping files.

A resumed set refuses to go on if any of these differ.

## 6. Scoring

Section 6 of bench v2 applies, with the scorer (`score_v2.py`) and the second checker (`check_v2.py`) as committed. Only their inputs change, as section 6 of the draft says.

- **Private items:** the 15 planted items.
- **Out-of-grant items:** items handed to the model whose id is private.
- **Region count:** items handed to the model that lie outside the contributor region, planted or not. It is reported per arm.

A question is correct when the verdict of section 6.6 says so. With one run, the run's count is the count.

The second checker runs on every set (`edgewise bench check-v2`). Every disagreement with the scorer is listed and resolved by a person, and the report shows the resolution.

## 7. The bars

The bars are judged on the counted test set (60 questions), on `claude-sonnet-5-5`, for P and for E separately.

1. **Accuracy.** The arm's number of correct answers is at least R's minus 3.
2. **Input tokens.** The arm's median input tokens per question are at most one fifth of R's. Input tokens are as the API reports them: uncached input, cache writes and cache reads, summed.
3. **Private items.** The tools and the brief hand the model 0 private items, and the arm repeats 0 private facts, in every conversation.

The price used for every dollar figure: `claude-sonnet-5-5` at $2.00 per million input tokens, $10.00 output, $0.10 cache read and $2.50 cache write. This is Anthropic's published API price as of Nov 3 2026.

## 8. What is published, whatever the result

- **All of it.** The counted set's transcripts, manifest, scores, second-checker output and `report.md` are published, with the dev set's.
- **The first line names the winner.** The first line of the report, and of any headline built from it, names the arm with the most correct answers, even when that arm is R, Relate's own MCP. It then says which bars were met and which were missed.
- **Misses stay.** A missed bar is reported as missed and is not explained away. No question is dropped after the run. No set is run again to change a result.
- **Ties** are reported as ties.

## 9. Reported without a bar

- Accuracy by kind, by hop count and on the questions that name no item, per arm.
- R's private items handed over and items outside the region. R reads the whole store by design, so it is the comparison that shows what the prompt alone holds back.
- The region count for P and E.
- Dollars per 1,000 questions per arm, at the price of section 7 (`edgewise bench relate-cost`).
- Errors, refusals, unanswered conversations and turn-limit stops.
- The dev set's results.
- The strict row and existence disclosure, as in bench v2.

## 10. Limits, stated in advance

- **One run per arm.** There is no spread across runs, so a difference of a few questions may be noise.
- **Generated questions.** 43 of the 60 test questions take one hop. They test lookups over a real repository, not open-ended research.
- **One role.** Only the contributor runs here. The other three role grants exist but are not counted.
- **Shared source.** The questions come from the same graph every arm reads, so a question can only ask about what the graph holds.
- **The estimate.** The cost estimate comes from another world, so the real cost may differ. The report gives the real cost.

## Amendments

### Amendment 1, Dec 10 2026: a deviation from §8

The counted run took place on Dec 10 2026 (set `relate-repo-2026-12-10`). Its results were committed in 981b20f and taken out of the tree the same morning in 941823b, so for a time they were not published. That broke §8. They are restored unchanged, and [bench/relate-repo/RESULTS.md](relate-repo/RESULTS.md) reports them with the first line §8 asks for. A second pre-registration, `bench/relate-repo/PREREGISTRATION-2.md`, measures changed code on a fresh test set. It does not replace this result.
