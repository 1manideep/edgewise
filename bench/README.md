# The bench

Does an agent that walks typed relationships under a grant answer as well as one with typical tools, while reading far less and never seeing what it should not? The bench measures that, the same way every time, from logs. The bar was written down before the first counted run: [PREREGISTRATION.md](PREREGISTRATION.md).

## The method, in plain words

1. **Same questions, three ways.** Each of the 20 public questions (in `src/edgewise/demo/questions.toml`) is asked three times, by the same model with the same settings:
   - **A** gets the tools most agents get today: a search that lists matching items, and a read that returns a whole item with its links.
   - **B** gets the Edgewise tools with a grant that shows the whole graph.
   - **C** gets the Edgewise tools with a narrow grant: no people, no ticket bodies.
2. **Everything is logged.** Every model turn, tool call and tool result goes into a transcript, with the token counts the API reports.
3. **Scores come from the logs only.** A small checker reads each final answer: does it contain the facts the written answer needs? For the two questions about people, arm C is right only if it says it cannot see them. For the two questions with no answer in the data, an answer is right only if it says so.
4. **Counted the same for every arm:** items handed to the model, characters, input tokens, hops, seconds, and items outside the narrow grant.
5. **Three runs per arm** on the release commit; the report shows medians and ranges, and every miss.

## Run it

You need an Anthropic API key; the bench spends model credit (one conversation per question, arm and run).

```
export ANTHROPIC_API_KEY=...        # or: --env-file path/to/file with ANTHROPIC_API_KEY=...
edgewise bench run --set my-run --arms A,B,C --runs 1
edgewise bench report --set my-run
```

`bench run` writes `bench/results/<set>/manifest.json` and one transcript per arm and run. `bench report` writes `metrics.json`, `summary.json` and `report.md` next to them. `--update-readme` rewrites the results block in the top-level README from `summary.json`.

Settings: `--model` (default `claude-sonnet-5-5`, or `$BENCH_MODEL`), `--effort` (default `medium`), `--jobs` (questions in flight at once, default 4).

## Results

Each counted set is in `bench/results/<set>/`, with its manifest (commit, model, settings, the questions' hash), transcripts, metrics and report.
