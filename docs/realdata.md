# Real-data worlds

Two converters turn public datasets into Edgewise worlds of about a million items. Both read the source in
streaming passes (about 100 to 200 MB of memory for 100k to 250k items; the id sets are the only thing that
grows), are deterministic, and write the canonical JSON graph that `edgewise import json` reads, together
with the schema it needs and a manifest of source, license, selection and SHA-256 digests.

| | OpenAlex (the pick) | Stack Exchange (the fallback) |
|---|---|---|
| Source | https://openalex.org (works API, or the snapshot's `part_*.gz`) | https://archive.org/details/stackexchange (one 7z per site) |
| License | CC0 1.0, no conditions | CC BY-SA 2.5, 3.0 or 4.0 per post; attribution required, derived data stays CC BY-SA |
| Item | `Paper`: title + abstract | `Question`, `Answer`: title + body text |
| People (hubs) | `Person`: authors with 3 or more works | `Person`: authors with 3 or more posts, one node across sites |
| Region | `Project`: a subfield (11 in Computer Science) | `Project`: a site |
| Typed links | `CITES`, `AUTHORED_BY`, `PUBLISHED_IN`, `IN_TOPIC`, `IN_PROJECT`, `PART_OF`, `MEMBER_OF` | `ANSWERS`, `ACCEPTED_ANSWER`, `AUTHORED_BY`, `TAGGED`, `DUPLICATE_OF`, `LINKS_TO`, `IN_PROJECT`, `PART_OF`, `MEMBER_OF` |
| Converter | `src/edgewise/importers/realdata_openalex.py` | `src/edgewise/importers/realdata_stackexchange.py` |
| Fetch | `scripts/realdata/openalex_fetch.py` | `scripts/realdata/stackexchange_fetch.py` |
| Schema | `scripts/realdata/openalex.schema.toml` | `scripts/realdata/stackexchange.schema.toml` |

Shared code (writer, streaming reader, statistics): `src/edgewise/importers/realdata_common.py`. Why these two,
and the datasets that were turned down: the research note that came with this lane.

## Run it

Run everything from the repository root with `PYTHONPATH=src` and the project's Python.

### OpenAlex

```
# 1. Fetch. Without a key everyone on one network shares USD 0.10 a day (about 190,000 works).
#    With a free key from https://openalex.org/settings/api (USD 1 a day) a million works take about
#    5,300 requests (USD 0.53) and 30 to 90 minutes.
export OPENALEX_API_KEY=...          # optional for up to ~150k works
python scripts/realdata/openalex_fetch.py --out RAW --years 2018-2024 --max-works 1000000

# 2. Convert (RSS stays under 2 GB at a million works).
python -m edgewise.importers.realdata_openalex convert RAW --out OUT --years 2018-2024

# 3. Statistics read back from the file, and an optional store (up to about 100k papers).
python -m edgewise.importers.realdata_openalex stats OUT/graph.json
python scripts/realdata/build_store.py OUT/graph.json OUT/world.rl
```

The fetch script is resumable: run it again with the same `--out` after a budget stop and it carries on.
It keeps one gzip file per month window (halved when a month holds more than 10,000 works, the limit of plain
paging) and shares `--max-works` evenly across the windows, most cited first within each. Each work is cut
down to the fields the world uses before it is written, about 1 KB per work compressed.

The converter also reads the full OpenAlex snapshot files (`works/updated_date=.../part_*.gz`) if you have
them: the selection (`--field 17 --years 2018-2024 --language en --types article`) is applied on read.

### Stack Exchange

```
python scripts/realdata/stackexchange_fetch.py --list                        # every site and its size
python scripts/realdata/stackexchange_fetch.py --out RAW dba security workplace academia travel gamedev
python -m edgewise.importers.realdata_stackexchange convert RAW/*.7z --out OUT --max-questions-per-site 50000
python -m edgewise.importers.realdata_stackexchange stats OUT/graph.json
```

Reading a `.7z` needs `bsdtar` (on macOS and most Linux distributions) or `7zz`/`7z`; nothing is extracted to
disk. `--delete-archives` removes each archive as soon as its site is written. Comments, votes, badges and
edit history are not read.

## What the output folder holds

- `graph.json`: the canonical form, one row or pair per line (valid JSON; `iter_graph` streams it in batches).
  Node ids are `<Label>:<key>`, for example `Paper:W2891503716`, `Question:dba/12345`, `Person:a98765`.
- `schema.toml`: the schema the graph is written for (also checked in under `scripts/realdata/`).
- `manifest.json`: source, license, selection, one SHA-256 per input and output, counts. Only `converted_at`
  and `run` differ between two conversions of the same input; the graph file is byte-identical.

## Choices a reader should know about

- **People are a threshold, not everyone.** A million papers have about 2.5 million distinct authors. Authors
  with fewer than `--min-author-works` (3) become a name in `Paper.authors` (still found by keyword search),
  not a node. The links that remain are the ones that make hubs.
- **Citations only inside the slice.** `CITES` is kept when both ends are in the world, so degree
  distributions describe the slice, not all of science.
- **Embedding.** `Paper.embed` and `Question.embed` list title and text, which is three vectors per item under
  the current store layout (the same as v2 tickets). A single `["abstract"]` or `["body"]` halves the vector
  RAM at a million items; that is the tile builder's call.
- **Attribution.** Stack Exchange questions and answers carry `author`, `url` and `license`, because the
  license asks for them. A page that shows this data should show them.
- **No private text.** Both sources are public catalogues or public posts. Only display names, reputation and
  join dates are kept for Stack Exchange users; no locations, about-me text or e-mail.

## Measured on this laptop (M2, 16 GB)

| World | Items | People | Typed links | Largest hubs | Convert | Peak RSS | `graph.json` |
|---|---|---|---|---|---|---|---|
| OpenAlex, 10k | 10,028 papers | 2,529 | 37,963 `CITES` | one paper cited 217 times | 2 s | 55 MB | 22 MB |
| OpenAlex, 100k | 99,789 papers | 33,967 | 499,020 `CITES`, 198,405 `AUTHORED_BY` | paper cited 615 times; author on 211 papers; venue with 2,821 papers | 17 s | 101 MB | 227 MB |
| Stack Exchange, 9 sites | 416,923 questions + 846,766 answers = 1,263,689 | 47,161 | 846,766 `ANSWERS`, 1,143,712 `TAGGED`, 96,128 `LINKS_TO`, 19,503 `DUPLICATE_OF`, 208,262 `ACCEPTED_ANSWER` | person with 6,332 posts; person in 8 sites; tag with 16,710 questions; question with 327 answers | 470 s | 108 MB | 1.86 GB |

The Stack Exchange run used `unix dba softwareengineering security workplace academia gamedev travel diy`
with `--max-questions-per-site 50000` (the first 50,000 questions of each site, with their answers). The
`stats` command reads a graph back from the file; at 1.26M items it needs about 710 MB.

Text length (estimated tokens, 1.3 per word): OpenAlex abstracts have a mean of 202 words (median 197, p90
274); Stack Exchange question bodies a mean of 158 words (median 116) and answers 169 (median 124).
Embedding all Stack Exchange text once is about 277M tokens; 1M OpenAlex abstracts about 265M.

## Scale test and known limits

- **Memory at a million works.** A scale test with 1,000,000 invented works (not real data: random text,
  heavy-tailed citations, 2.56M authorships, 24.2M `CITES` links, a 2.5 GB graph) converted in 254 s with a
  peak of 562 MB. The real worlds are smaller in links; the memory is set by the id sets, not the text.
- **Store builds.** The 10k OpenAlex graph builds a store with the 64-dimension hashing embedder in 30 s
  (`scripts/realdata/build_store.py --hash`). With the real 384-dimension embedder a 10,028-paper store fails
  on Relate's 256 MB per-commit limit, because `Store.add_nodes` then wrote one label in one transaction (known
  from the million-node plan; it now commits in pieces under `COMMIT_BUDGET`, 64 MiB, in `store.py`). A million-item store needs the chunked commits of the tiles build, not this
  script.
- **OpenAlex needs a key for a million works.** Plain paging stops at 10,000 works per query, which the
  fetch script works around with month windows; the daily budget without a key is about 190,000 works.
- **Snapshot files.** The converter reads the snapshot's work records, but if a snapshot omits
  `referenced_works` (OpenAlex now publishes references as their own entity), the world has no `CITES`
  links until they are supplied; the API fetch carries them.
