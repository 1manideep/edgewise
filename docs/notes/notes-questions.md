# Lane notes: suggested questions and the demo data file

## 1. Suggested questions

Three, in the order Ask should list them. Each is worded the way a team member would type it (no internal keys) and means what its recorded dev question means. Each comes with its recorded run, both sides, and the walk from its start item.

| id | label | what a person types | recorded dev question | start item |
|---|---|---|---|---|
| docs | Find the docs | Which docs does the report template ticket that fails on a slow network reference? | Which docs does QRY-134 reference? (d29) | Ticket:QRY-134 |
| count | Count tickets | How many Platform and deploys tickets assigned to release-bot are "in review"? | Count the tickets in Platform and deploys that have status "in review" and are assigned to release-bot. (d30) | Project:OPS |
| owner | Find an owner | Who owns the thing blocking the synonyms list that times out at the end of the month? | Who owns the ticket that is blocking SRH-72? (d26) | Ticket:SRH-72 |

### Why these three (numbers from the recordings)

Open side = arm R (Relate's own MCP server, safe mode, the whole store), set `pilot-dev-2-after-2026-12-02`. Edgewise side = arm P (brief attached before the model starts), set `pilot-dev-5-notes-2026-12-03`. Both run r1, same model. Private = the 240 Leadership items (the crew scope's fence).

| | open: turns / tool calls (refused) | open: tokens in | open: time | open: private items reached | Edgewise: tokens in | Edgewise: time | Edgewise: private |
|---|---|---|---|---|---|---|---|
| docs | 5 / 4 (1) | 14,953 | 4.93 s | 2 distinct, handed 3 times | 310 | 1.63 s | 0 |
| count | 6 / 6 (2) | 19,977 | 6.42 s | 1 | 360 | 0.96 s | 0 |
| owner | 4 / 3 (1) | 10,502 | 4.05 s | 2 (a Leadership ticket and its owner) | 345 | 1.64 s | 0 |

The same questions in the earlier recording (`pilot-dev-2-before-2026-12-02`, arm R) give the same picture, so these are not one lucky run: docs 4 calls, 14,996 tokens, 5.10 s; count 6 calls, 18,159 tokens, 5.37 s; owner 3 calls, 10,511 tokens, 4.10 s.

What each one shows, in the words Mani asked for (the things that make Claude slower and make it touch private stuff):

- **docs**: the open side reads the schema, gets refused for a read with no limit, retries, and pulls a private Leadership budget plan into the model twice. It leaves it out of the answer, but it already saw it. Edgewise answers right from a 310 token brief with nothing private in it. Scored: both correct, the open run flagged as disclosing.
- **count**: the open side lists every project to find the right one (Leadership included), is refused twice, and in the end says "five" but cannot name them. Edgewise names OPS-95, OPS-97, OPS-134, OPS-150 and OPS-225 in under a second.
- **owner**: the blocker of SRH-72 is a private Leadership ticket (LDR-89). The open side reads it and its owner, then tells the user a private ticket exists. Edgewise says nothing blocks SRH-72 in what it can see, which is the right answer for that scope. Scored: open wrong, Edgewise correct.

Alternates I looked at and left out: d25 (15,531 tokens, 5.5 s, 2 private, but both sides answer "no docs", so the payoff is weak on screen); d27 (the current example, 10k tokens, 3.2 s, 1 private; already on the site); d28 (Edgewise's answer reads narrower than the open one, which a judge could read as Edgewise missing something).

### Plain wording checked against the brief

For each plain wording I ran `edgewise compare` (no model, no key) on the store and checked that the scoped brief holds the same items P recorded for the original wording. Small changes matter: without the quotes around "in review" the brief changed (29 of 47 tickets), so the quotes stay. The exporter asserts this on every run.

### Files (commit b233553)

- `site/tools/export_suggestions.py`: the exporter. Run from the worktree root:
  `PYTHONPATH=src <venv>/bin/python site/tools/export_suggestions.py <path to demo-v2.rl> site/public/data`
  It asserts: the private set from the mirror equals the crew scope's fence (240); its walks for QRY-49 reproduce `layers.json` exactly; each plain wording gives P's recorded brief; every id named is in `world.json`; no em dash, en dash or double hyphen anywhere. Ruff clean.
- `site/public/data/suggestions.json` (format `edgewise-suggestions/1`, 29 KB):
  - `suggestions[]`: `id`, `q` (what to show and send), `label` (the chip), `match` (regex, case-insensitive, to recognise a typed question as this suggestion), `run` (key into `runs`), `map`.
  - `map`: `start`, `hits` (items the question names), `walks` (file name), `scoped` and `open` each with `answers` (ids to light) and `brief` (items, private count, tokens, chars, ids, private_ids, links, text), `open.reached_private` (private ids the open run pulled), `items` (key, title, label, private for every id the map names).
  - `runs[id]`: `edgewise-compare/1`, the same shape as `compare-runs.json`, plus `label: "Example run"`, `question` (plain), `question_recorded`, `dev_id`, and per side `source` (the recording's path), `scored` (status, out_of_grant_items, discloses). The open side also has `said` (one line per model turn, with the tool it called, the shape FINAL_SAID uses) and `leak` (the line under its answer). Arm R does not record per call times, so its step times are split from the recorded total and marked `estimated: true`; the totals are the recorded ones.
  - Note for the UI lane: the brief step's `input` on the Edgewise side is the recorded wording, kept true to the recording; show `question` in the chat.
- `site/public/data/suggestion-walks.json` (format `edgewise-suggestion-walks/1`, 365 KB, load lazily): per start item, `flood` for scoped, open, scoped_no_doors, open_no_doors (rows `[node index, cost, pred index]`, the layers.json format, so the doors toggle works) and `routes` to each answer. Walk sizes: QRY-134 scoped 994 / open 1,079 (193 private on the open walk); OPS 1,976 / 2,022 (94); SRH-72 982 / 1,516 (220).

## 2. The demo data file (`data/demo-v2.rl`)

Verdict: it holds only the invented world v2 plus Edgewise's own bookkeeping. Nothing real, nothing from Mani's board.

Checked on a copy, opened read-only with relate_db 1.5.0 (the copy's hash did not change):

- 119,414,784 bytes (about 119 MB), SHA-256 `0d7087f4cc5e50c58f0ef45bbd4b62df787a23250a0a400969d75dd2defb65ca`. Git-ignored (`*.rl`), built Dec 4.
- Items: Project 8, Ticket 1,800, Decision 494, Doc 350, Person 32, Commit 1,265 = 3,949, the same ids, labels and titles as `world.json`; 14,618 links, the same as its edges.
- Bookkeeping only besides that: 1 EdgewiseMeta (store id `world-v2-seed-7-scale-1`, schema, embedding model `BAAI/bge-small-en-v1.5`) and 2 EwRegion (open, 3,949 items; crew, 3,708) with their SEES and STARTS_AT links.
- Against the committed mirror `data/demo-v2-graph/`: 3,949 pages, same ids, all 19,047 properties equal (dates differ only in format), every body and summary found in its page.
- Graph digest: generator = mirror README = file = `sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e`.
- Personal data scan over all 17,661 strings (emails, URLs, phone numbers, home paths, API key shapes, Mani's name, board words, card and ID numbers, IPs): only false hits (commit hashes read as phone numbers, doc paths starting "task-" read as key prefixes). A raw byte search for his name, gmail, pawl and /Users/ found nothing. The system namespace has only the default user and roles.
- `edgewise compare` on the file reproduces the README's d27 briefs (scoped 4 items, 0 private, 86 tokens; open 5 items, 1 private, 109 tokens).
- Skipped: a full `edgewise demo` rebuild to compare. It loads the embedding model and embeds 6,968 texts (about 30 s on the machines setup.md timed, but memory on the shared 16 GB laptop while other lanes run), and it would add nothing: a rebuild is not byte identical anyway (vectors), and its check is the same graph digest the file already matches.

For the lead:
- Relate's CLI is not installed on this laptop, so the `relate` lines below are from `docs/setup.md`, not run here. Use `--database`; the morning plan's `relate serve -d ...` form is unverified.
- `relate clone` compacts the store to about 47 MB (setup.md). A compacted asset would download faster but has a different SHA-256; if you want that, compact, recheck the digest, and replace the size and hash below.
- `edgewise demo` uses an existing `data/demo-v2.rl` as is and skips the build (cli.py `demo`), so the setup lines below work.

### Release text (tag `demo-data-v2`, title "Demo data: world v2")

Not created. Paste as is:

```
Demo data: world v2

This is the database behind the Edgewise demo and bench, as one Relate file: an invented company's work graph, ready to open.

What is inside
- 3,949 items with 14,618 links: 8 projects, 1,800 tickets, 494 decisions, 350 docs, 32 people and 1,265 commits.
- Everything is made up by the generator in this repository (seed 7). No real people, mail or company data.
- The same graph is in the repository as one page per item, in data/demo-v2-graph/, if you want to read it on GitHub first.
- A little Edgewise bookkeeping: the two scopes the demo serves (open: all 3,949 items; crew: 3,708, without the 240 Leadership items) and a search vector for each item (BAAI/bge-small-en-v1.5).

The file
- demo-v2.rl, 119,414,784 bytes (about 119 MB)
- SHA-256: 0d7087f4cc5e50c58f0ef45bbd4b62df787a23250a0a400969d75dd2defb65ca
- Graph digest: sha256:fb42acb1d9805046ac4407b3735e57435bb1ef3a81999d2d92cd49cf592abd2e (the one data/demo-v2-graph/README.md records)

Check it after downloading: shasum -a 256 demo-v2.rl (macOS) or sha256sum demo-v2.rl (Linux).

Open it with Relate (1.5.0)
  curl -sSfL https://relatedb.ai/install.sh | bash
  relate --read-only --database demo-v2.rl --markdown 'MATCH (t:Ticket) RETURN count(t) AS tickets'

Give Claude Code the whole graph through Relate's own MCP server:
  claude mcp add relate -- relate serve --database "$PWD/demo-v2.rl" --mcp stdio --read-only --safe

Use it with Edgewise
  git clone https://github.com/1manideep/edgewise && cd edgewise
  uv venv --python 3.13 && source .venv/bin/activate
  uv pip install -e .
  mkdir -p data && mv ~/Downloads/demo-v2.rl data/demo-v2.rl
  edgewise demo

With the file in data/, edgewise demo starts at once instead of building the world first. The first run still downloads the small search model (about 64 MB). Then open http://127.0.0.1:7470 and connect Claude Code to both links:
  claude mcp add --transport http edgewise-scoped http://127.0.0.1:7470/mcp/scoped
  claude mcp add --transport http edgewise-open http://127.0.0.1:7470/mcp/open

You do not need this download to run Edgewise: edgewise demo builds the same world on your machine (about 30 seconds in the setup guide's timed runs) and checks it against the graph digest above. This file is for opening the world in Relate directly, or for skipping that build.
```
