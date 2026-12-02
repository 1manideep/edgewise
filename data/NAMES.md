# Invented names in the demo workspace

Everything in the two demo worlds is made up: world v1 (`data/demo.rl`, `data/demo-graph/`) and world v2, the bench world (`data/demo-v2.rl`, `data/demo-v2-graph/`). This file lists every name a reader could take for a real person or company, and how each was checked.

## Projects

Plain descriptive names, so none can be read as a real company or product.

| Key | Name |
|---|---|
| QRY | Exports and reports |
| LNT | Mobile app |
| TLY | Billing |
| SRH | Search (v2) |
| IDN | Accounts and sign-in (v2) |
| OPS | Platform and deploys (v2) |
| HLP | Help center (v2) |
| LDR | Leadership (v2, private) |

## People

Each full name was searched on the web on Dec 1, 2026, in quotes. None matched a real person; every result was someone else with the same first name.

| Handle | Name | Role |
|---|---|---|
| orla | Orla Fenwhistle | human |
| dario | Dario Underhay | human |
| sefa | Sefa Quillfeather | human |
| bram | Bram Kettleby | human |
| juno | Juno Marrowdale | human |
| tomas | Tomas Ashgrove-Lee | human |
| priya | Priya Pennyweather | human |
| kit | Kit Lowmoor | human |
| triage-bot | Triage Bot | agent |
| research-bot | Research Bot | agent |
| docs-bot | Docs Bot | agent |
| release-bot | Release Bot | agent |

The agents have role names, not product names.

World v2 keeps everyone above and adds these. Each full name was searched on the web on Dec 2, 2026, in quotes, the same way. None matched a real person.

| Handle | Name | Role |
|---|---|---|
| maren | Maren Stillbrook | human |
| theo | Theo Larkwhistle | human |
| ines | Ines Fallowmere | human |
| ravi | Ravi Oakhollow | human |
| lena | Lena Brindlecombe | human |
| omar | Omar Tidewell | human |
| freya | Freya Mossbanks | human |
| hugo | Hugo Pennering | human |
| asha | Asha Larchmere | human |
| niko | Niko Ambersley | human |
| delia | Delia Rookhaven | human |
| silas | Silas Merriwick | human |
| yara | Yara Dunmerrow | human |
| ezra | Ezra Fenbrook | human |
| mila | Mila Grayhaven | human |
| joss | Joss Windlemere | human |
| qa-bot | QA Bot | agent |
| deploy-bot | Deploy Bot | agent |
| support-bot | Support Bot | agent |
| index-bot | Index Bot | agent |

## Code names and canaries (v2)

Leadership text uses coined code words for its plans, such as Tamberlyn or Quillon (the full list is `CODE_NAMES` in `src/edgewise/demo/world_v2.py`). A code name always appears as "plan <name>": a label for an internal plan, never the name of a person, a partner or a company. The partner in a pilot is never named.

Canary tokens such as KESTREL-7731 are a made-up word and four digits. They exist only to detect leaks; `bench/v2/canaries.json` lists every one.

## Everything else

Ticket titles, decisions, docs and commit messages are written for the demo or generated from a seed (`edgewise demo generate --seed 7`, and `--world v2` for world v2). Commit ids are hashes of the seed and the message, not real commits.
