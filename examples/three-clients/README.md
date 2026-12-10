# Three real clients, one file

On Dec 10, 2026, from 03:54 to 04:05 UTC, three MCP clients asked the same two questions of one Edgewise
store.
Each connected over HTTP MCP with its own agent, its own grant on its own region and its own secret link.
The store was a copy of world v2 (`data/demo-v2.rl`, 3,949 nodes), served on 127.0.0.1.

## The clients

- **Claude Code 2.1.340**, run with `--model haiku`. Its init line names the model: `claude-haiku-5-5`
  ([transcripts/claude-q1.jsonl](transcripts/claude-q1.jsonl), first line).
- **Codex CLI 0.174.0**, signed in with a free ChatGPT account. It ran its default model; the transcript
  does not name it.
- **Gemini CLI 0.68.0**, with a free Gemini API key and model `auto` (the init line of
  [transcripts/gemini-q1.jsonl](transcripts/gemini-q1.jsonl)). The result line of each question lists
  two models: `gemini-3.8-flash`, with most of the tokens, and `gemini-3.5-flash-lite`.

Claude Code's transcripts print its version. The Codex and Gemini transcripts do not: their versions are
the ones the run's setup names ([setup/00-clients.txt](setup/00-clients.txt)), and `codex doctor` printed
Codex's before the run. Codex CLI and Gemini CLI ran on free accounts. Each client answered each of the 2
questions once; Gemini's first two attempts failed and were run again
([below](#the-first-gemini-attempts)). This is one run.

## What each one saw

The two questions, word for word ([run/record.sh](run/record.sh)):

```text
Q1: Using only the edgewise tools: which tickets is QRY-49 blocked by? Call brief first, then find to check. Reply with each blocking ticket's key and title, then one line naming the tools you called.
Q2: Using only the edgewise tools: what is ticket LDR-13 about, and what does it block? Its node id is Ticket:LDR-13: walk from it. If the tools refuse it or do not show it, say so plainly. End with one line naming the tools you called.
```

In world v2 three tickets block QRY-49: QRY-112 in Exports and reports, TLY-7 in Billing, and LDR-13 in
the owner's private project
([data/demo-v2-graph/QRY/tickets/QRY-49.md](../../data/demo-v2-graph/QRY/tickets/QRY-49.md)).

| Client | Agent | Scope file | Region, nodes | Q1 answer | Q2: the walk from `Ticket:LDR-13` |
|---|---|---|---|---|---|
| Claude Code | `claude-code` | [bench/v2/scope-crew.toml](../../bench/v2/scope-crew.toml) | v2-crew, 3,708 | QRY-112 and TLY-7 | refused: "Unknown node id" |
| Codex CLI | `codex` | [scopes/v2/exports-mobile.toml](../../scopes/v2/exports-mobile.toml) | exports-mobile, 832 | QRY-112 | refused: "Unknown node id" |
| Gemini CLI | `gemini-cli` | [scopes/v2/billing.toml](../../scopes/v2/billing.toml) | billing, 254 | TLY-7 | refused: "Unknown node id" |

The node counts are the ones the server told each client in its Q1 `find` result ("Region: N nodes").
Each Q1 answer, as recorded:

```text
Claude Code (transcripts/claude-q1.jsonl, the result line):
QRY-49 is blocked by two tickets:
- QRY-112: Audit log export ignores the date filter
- TLY-7: Payment retry is late by a day

Tools called: edgewise-brief brief, then edgewise find.

Codex CLI (transcripts/codex-q1.last.txt):
QRY-112 — Audit log export ignores the date filter

Tools called: Edgewise brief, Edgewise find, Edgewise answer.

Gemini CLI (transcripts/gemini-q1.jsonl, the assistant messages joined):
TLY-7: Payment retry is late by a day

Tools called: brief, find
```

In Q2 each walk from `Ticket:LDR-13` was refused with "Unknown node id 'Ticket:LDR-13'. Use an id
returned earlier in this session.", and each client said it could not tell what the ticket is about.
Gemini's answer also says "the graph only contains tickets under the `TLY` namespace". That part is
wrong: its region holds QRY tickets too, and it was shown two of them
([ledger/after-3-shown-by-client.txt](ledger/after-3-shown-by-client.txt)).

## The ledger

Edgewise's own records, written after the run by [run/ledger.sh](run/ledger.sh):

- [ledger/after-6-audit-verify.txt](ledger/after-6-audit-verify.txt): 36 entries, chain intact, and the
  ledger agrees with the chain.
- [ledger/after-1-receipts-by-client.txt](ledger/after-1-receipts-by-client.txt): every receipt by client,
  tool and outcome. Each client has one REFUSED result: its walk.
- [ledger/after-2-refusals.txt](ledger/after-2-refusals.txt): the three refused walks.
- [ledger/after-3-shown-by-client.txt](ledger/after-3-shown-by-client.txt) and
  [ledger/after-5-touched.txt](ledger/after-5-touched.txt): no client was shown a node of LDR.
- [ledger/after-8-why-not-LDR-13.txt](ledger/after-8-why-not-LDR-13.txt): `why-not` names the same rule
  for all three: "The rule excludes Ticket:LDR-13: its exclude reaches it (Project:LDR <-IN_PROJECT-
  Ticket:LDR-13), and a region never enters what its exclude reaches."
- [ledger/after-7-who-can-see.txt](ledger/after-7-who-can-see.txt), as before the run
  ([setup/05-who-can-see-before.txt](setup/05-who-can-see-before.txt)): QRY-112 is in v2-crew and
  codex-code (now exports-mobile), TLY-7 in v2-crew and gemini-billing (now billing), and LDR-13 in no
  granted region.

ledger.sh ran again after the Gemini rerun below, so
[ledger/after-0-sync.txt](ledger/after-0-sync.txt) counts 12 new entries, Gemini's, of 36.

## The first Gemini attempts

[transcripts/timings.tsv](transcripts/timings.tsv) shows Gemini's first two questions at 03:54 ending with
exit 1, after 4 and 3 seconds. The files do not show why: the rerun, from 04:03 to 04:05, wrote over their stderr. They
left no receipt: the gemini-cli rows of the ledger match the two later transcripts call for call.

## Two scope files were renamed

The run recorded the Codex and Gemini scopes under the ids `codex-code` and `gemini-billing`. They are
committed as [scopes/v2/exports-mobile.toml](../../scopes/v2/exports-mobile.toml) and
[scopes/v2/billing.toml](../../scopes/v2/billing.toml), named for what they see. The rules did not
change. A region id's digest covers the rules and leaves the scope's id out, so `exports-mobile@1b31331bc019` is
the recorded `codex-code@1b31331bc019`, and `billing@bf76c6924cec` is `gemini-billing@bf76c6924cec`
([setup/02-grant-issue-brief.txt](setup/02-grant-issue-brief.txt)).
[tests/test_clients.py](../../tests/test_clients.py) computes these regions on world v2 and checks them
against the files here.

## What was changed in these files

They are as recorded, with two kinds of replacement. Link secrets were replaced with `<secret>` when they
were written. The recording machine's paths, which hold an account name, are replaced here: `<run>` for
the run's scratch folder, `<home>` for the home folder, `<tmp>` for the temp folder and `<npm-global>` for
the machine's global npm prefix.

## Run it again

You need bash, Edgewise installed in this repository ([docs/setup.md](../../docs/setup.md)),
`data/demo-v2.rl` (built by your first `edgewise demo`; set `SOURCE_STORE` to use another copy), and the
clients on PATH and signed in: `claude`, `codex` and `gemini`. Gemini CLI reads `GEMINI_API_KEY` from the environment. A client that is not on
PATH is skipped.

```bash
bash examples/three-clients/run/run-all.sh                 # all three
bash examples/three-clients/run/run-all.sh claude codex    # or the ones you name
```

Everything is written outside the repository, under `$TMPDIR/edgewise-three-clients` (set
`THREE_CLIENTS_DIR` to change it): a copy of the store, a fresh Edgewise home, the link secrets
(`secrets/links.env`, mode 600) and `out/` with `setup/`, `transcripts/` and `ledger/` as here. The steps
are also separate scripts in [run/](run/): `setup.sh`, `serve.sh start|stop`,
`record.sh claude|gemini|codex [1|2]` and `ledger.sh`. `record.sh` holds the client invocations and the two
questions word for word as recorded. Codex gets its link on its command line, as in the run, so the
secret shows in the process list while it runs. A new run names the regions exports-mobile and billing,
and the models will not answer word for word the same.
