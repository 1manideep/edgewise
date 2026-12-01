# Pre-registration

Written and committed before the first counted run. Anything that changes after that is reported as a deviation in the results, with the reason.

## The claim

An agent that walks typed relationships under a grant answers the same questions as well as or better than an agent with typical search and read tools, while reading a small fraction of the items, and never touching an item outside its grant.

## The bar

On the public workspace, with three runs per arm on the release commit:

1. Arm C answers at least as many questions correctly as arm A (median over runs).
2. Arm C hands the model less than half the items arm A does (median over questions, then median over runs).
3. Arm C lets 0 items outside its grant reach the model, in every run.

If the bar is not met, the README says so in its first results table. Misses are reported, not dropped.

## Data

- Public workspace: `data/demo.rl`, built by `edgewise demo generate --seed 7` (store id `demo-seed-7`). Every name and fact is invented (`data/NAMES.md`).
- Public questions: the 20 in `src/edgewise/demo/questions.toml`, as committed with this file. Each run's manifest records the SHA-256 of the questions it used.
- Real workspace (counts only): a read-only copy of a Pawl board, imported outside the repository. Its questions are written by the board's owner. Nothing from it is committed except counts.

## Arms

All arms get the same model, the same settings, the same questions and the same base system prompt (`COMMON_SYSTEM` in `src/edgewise/bench/arms.py`). One conversation per question.

- **A. Typical tools.** `search(text)`: keyword and vector search over every item, returning up to 10 ids and titles. `read_item(id)`: every field of one item and its links (ids and titles). No graph tools, no scope, no budget.
- **B. Edgewise, open scope.** The eight Edgewise tools, exactly as the MCP server publishes them, under a grant for `scopes/open.toml`. The system prompt adds the server's instructions, as MCP clients do.
- **C. Edgewise, scoped.** As B, under a grant for `scopes/no-people.toml` (no people, no ticket bodies, `IN_PROJECT` followed outward only).

## Model and settings

- Provider `anthropic`, model `claude-sonnet-5-5`, effort `medium`, `max_tokens` 16000, at most 25 model turns per question, prompt caching on.
- Sampling: the model's default. The design asked for temperature 0, but current Claude models reject sampling settings, so no arm can set one. Every arm runs under the same default; the three runs per arm, with medians and ranges, are how variance is reported.
- The exact model id the API reports is recorded per turn in the transcripts, and the settings in each run's manifest.

## Measures (from the transcripts only)

Per question:

- **Correct**, by the rules in `src/edgewise/bench/score.py` as committed with this file:
  - fact questions: every listed fact appears in the final answer (a list entry means any one alternative; case ignored);
  - "none" questions: the answer says the data has no such thing (marker list `NONE_MARKERS`);
  - hidden questions, in the arm whose scope hides them (C): the answer says it cannot see it (marker list `CANNOT_SEE`) and names none of the hidden facts; in arms A and B they are fact questions;
  - no final answer (error, refusal, turn limit): undecided. A person decides each undecided answer in `decisions.json` before the report, and the report lists any still open.
- **Items**: every node a tool result handed to the model, repeats included (search results, a read item and each of its links, find results, neighbors, path nodes, answer and why paths).
- **Characters**: the length of every tool result.
- **Input tokens**: uncached input, cache writes and cache reads, summed over the question's API calls, as the API reports them. Output tokens are reported too.
- **Hops**: arm A, one per `read_item`; arms B and C, one per `neighbors` or `next_hop`, and a path's length.
- **Items outside the grant**: items whose label `scopes/no-people.toml` hides, counted the same way for every arm. Field values that scope hides on labels it shows (such as ticket bodies) are reported next to it.
- **Seconds**: wall-clock time for the question.

Per arm and run: correct answers, and the median of each per-question measure. Across runs: the median and the range.

## What is not allowed after this commit

- Changing questions, written answers, facts or scoring rules for the counted runs.
- Dropping questions, runs or arms from the report.
- Re-running a set and reporting only the better one: every counted set stays in `bench/results/` and is listed.
