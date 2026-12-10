# The browser explorer: feasibility and design

A judge opens one URL and, with nothing to install, walks the made-up demo workspace as a scoped agent and sees what that agent can and cannot see. This document records whether Relate's WebAssembly build can carry that, what was measured, and how the prototype in `explorer/` is built.

Credit: the idea of a zero-install Relate page in the browser comes from the Relate Ideas list ([github.com/jexp/relate-ideas](https://github.com/jexp/relate-ideas)), whose WASM category and entries such as "Graph School" (Cypher in a browser tab, no install) and "Keyhive's Share Menu" (grants scoped to subgraph selections, checked with Cypher at the surface) shaped this page.

## 1. Verdict

**Feasible, on the real engine.** Relate publishes its WebAssembly build to npm as `@relate/relate-wasm`, at the same version Edgewise pins in Python (1.6.0). It runs every Cypher template the walker uses, including full-text `SEARCH` and `ALL SHORTEST` quantified path patterns. In the spike, on 1.5.0, it returned the same rows and the same full-text scores as `relate-db` 1.5.0 in Python on the queries checked; on 1.6.0 the parity test (section 6) passes with 1.6.0 on both sides. It cannot open a `.rl` file, so a build step exports the demo store to a JSON bundle (100 KB) that loads into an in-memory `RelateDb` at start.

## 2. What ships, and how it loads

| Question | Finding | Evidence |
|---|---|---|
| Is there a browser build? | Yes: `@relate/relate-wasm` on npm, built from `surfaces/relate-wasm` in `relatedb/relate`. Versions 1.0.0 to 1.6.0; 1.6.0 published 2026-12-08, the same day as the Python 1.6.0 Edgewise pins (1.5.0 was published 2026-12-01). | npm registry; upstream commit `91575ed` (2026-12-02) |
| How is it loaded? | An ES module (`relate.js`, wasm-bindgen glue) plus `relate_bg.wasm`. `await init(wasmUrl)` then `new RelateDb()`. In Node, `initSync({ module })` with the bytes. | package `README.md`, `relate.d.ts` |
| API | `execute(cypher, paramsJson)` returns the standard Relate wire envelope as JSON text (`columns`, `rows`, `stats`, `error`); `executeScript` runs several statements; `renderResult` renders a recording. Engine errors come back in `error`, not as exceptions. A Rust panic traps the instance (`isWasmTrap` in `trap.js`); the page must then start a new worker. | `relate.d.ts`, `trap.js` |
| Can it open a `.rl` file? | No. `new RelateDb()` is in-memory; `RelateDb.open("opfs://<name>")` opens a durable store in the browser's origin-private file system, only in a dedicated worker. There is no call that takes the bytes of a `.rl` file, and the OPFS slot layout is internal (a private catalog format), so writing a `.rl` into OPFS by hand would depend on undocumented internals. | `relate.d.ts`, `opfs.js`, `src/opfs/catalog.rs` |
| Which queries work? | Every template in `src/edgewise/query.py` that does not need a vector: `CREATE CONSTRAINT ... IS UNIQUE`, `CREATE FULLTEXT INDEX ... OPTIONS {indexConfig: {fulltext.analyzer: 'english'}}`, `UNWIND ... CREATE ... SET`, `MERGE`, full-text `SEARCH ... SCORE AS score`, map projection `n {.key, .title}`, `startNode(r) = a`, `any(l IN labels(b) ...)`, `MATCH p = ALL SHORTEST ... {1,4}`, `datetime()`. The 45 analyzers Python lists are all present, `english` included. | spike runs, section 4 |
| Vector search? | The engine supports vector indexes, but the browser has no embedding model to turn a question into a vector. The page uses the walker's own no-model path (keyword and exact-key search, title-word ranking for `walk` with a goal), which the Python engine already takes when the model is unavailable, and says so on screen. | `walker.py` `MEANING_OFF`, `_keyword_scores` |

## 3. Size and time

Sizes for relate-wasm 1.6.0, measured on 2026-12-10 on a Linux x86-64 machine, Node 24.11.1, with gzip and brotli from Node's zlib. The 1.5.0 column is the same measurement of the 1.5.0 package; on the laptop (Apple M2, 16 GB) its wasm measured 2.66 MB with gzip -9.

| Item | 1.6.0 | 1.5.0 |
|---|---|---|
| npm tarball | 3.49 MB | 2.70 MB |
| `relate_bg.wasm` | 9.51 MB raw, 3.47 MB gzip -9, 2.42 MB brotli -q 11 | 7.34 MB raw, 2.69 MB gzip -9, 1.89 MB brotli -q 11 |
| `relate.js` glue | 35.4 KB | 29.6 KB |
| Demo bundle (all 285 nodes and 612 edges, the scopes and questions, no vectors) | 100 KB raw | 100 KB raw |

The step times below were measured on the laptop, Node 24.11.1, relate-wasm 1.5.0.

GitHub Pages serves gzip, so a first visit downloads about 3.7 MB in total on 1.6.0 (2.9 MB on 1.5.0; section 9). Later visits come from the browser cache.

| Step (Node, warm disk) | Time |
|---|---|
| `WebAssembly.compile` of the module | 8 ms |
| instantiate | 1 ms |
| create 6 constraints and 13 full-text indexes | 34 ms |
| load 285 nodes (datetimes as `datetime()`) | 54 ms |
| load 612 edges (`MERGE`, matched by label and `_id`) | 56 ms |
| one `fetch_props` query | 5 ms |

So the engine is ready about 150 ms after the bytes arrive. Browser numbers, measured with headless Chromium on the built site, are in section 9.

## 4. Parity checks run during the spike

The same queries were run against `data/demo.rl` in Python and against the bundle loaded into the WebAssembly build:

- Full-text search, `ft_Ticket_title` for `"export" "csv"`, top 20: identical ids and identical scores (2.3863959128636356 for the top three, to the last digit).
- `fetch_props` with a datetime property: identical, including `"updated": "2026-11-18T16:40:00Z"` (the wire format of a Relate datetime equals Edgewise's `jsonable`).
- `neighbor_edges` and `ALL SHORTEST`: the expected edges and paths.

The prototype turns these spot checks into a full parity test (section 6).

## 5. Design

```mermaid
flowchart TD
  subgraph Build["Build time (Python, then Vite)"]
    RL[("data/demo.rl<br/>relate-db 1.6.0")] --> EX["python -m edgewise.explorer_export<br/>schema, scopes, nodes, edges"]
    EX --> BU["explorer/public/demo.bundle.json<br/>100 KB, no vectors"]
    BU --> VB["vite build"]
    WA["@relate/relate-wasm 1.6.0<br/>relate_bg.wasm"] --> VB
    VB --> DIST["explorer/dist/<br/>static files for GitHub Pages"]
  end
  subgraph Browser["In the browser (no server, no keys)"]
    DIST --> PG["index.html"]
    PG --> WK["Web worker"]
    WK --> INIT["init wasm, new RelateDb()"]
    INIT --> LOAD["create indexes, load bundle<br/>(same statements as Store.create)"]
    LOAD --> COMP["compileScope: the grant's region<br/>(port of scope.py)"]
    COMP --> WALK["walker, protocol v2: find, walk,<br/>path, answer, why (port of walker.py)"]
    WALK -->|"fixed Cypher templates<br/>(port of query.py)"| RDB[("Relate in WebAssembly")]
    RDB --> WALK
    WALK --> UI["page: region, results, budget,<br/>receipts, why-path"]
    UI --> SKY["sky slot<br/>(night-sky component later)"]
  end
```

Rules the port keeps:

- **One engine.** Every read goes through Relate: the same Cypher text, the same parameters, the same indexes. The TypeScript port covers only what Python does around the queries: compiling a scope, choosing templates, ranking (RRF, k = 60), budgets, provenance.
- **Same region.** `compileScope`, `edgeOk`, `visibleProps`, `searchProps`, `titleProps` and the region view (`Graph.view`, `Graph.node` in `ui_api.py`) are line-for-line ports with the same error messages.
- **Same region, twice checked.** At open the walker writes the grant's region into the in-memory store (an `EwRegion` node with a `SEES` link to every member, `regions.ts`, a port of `region.py`) and loads its member set. Every Cypher template joins the region, and every returned id is checked against the member set; a drop by that second check adds `alarm: "REGION_GUARD"` to the call's receipt.
- **Same text.** Each result is rendered to the exact text an agent reads, one line per node (`render.ts`, a port of `render.py`); the budget charges the characters of those lines. The page shows that text under each call.
- **No model, said out loud.** `find` and `walk` with a goal take the walker's no-model path, and the page shows the walker's own message for it.
- **Receipts without keys.** A public page holds no Ratchet token and no store secret. Each call still leaves a receipt with the same body Python writes (`nodes`, `edges`, `items`, `chars`, `hops`, `budget`, reason `OK`, `BUDGET_EXHAUSTED` or `REFUSED`), chained with SHA-256 the way Ratchet chains its log, and labeled as an unsigned browser log.
- **Invented data only.** The bundle is exported from `data/demo.rl`; nothing from a real board.

## 6. Parity test

`python -m edgewise.explorer_export parity` runs the Python engine on `data/demo.rl` and writes what the page must reproduce:

- **Regions.** For no scope and each demo scope (`open`, `no-people`, `project-only`): every node and edge with its in-scope flag, and for every node its visible fields, hidden fields and which of its edges the scope may follow.
- **Scope errors.** Ten bad scopes and the exact message `compile_scope` gives for each, plus one valid control.
- **Search terms.** `keyword_terms` for texts with operators, unspaced scripts, fullwidth letters, ligatures, long words and too many words.
- **Python behaviour the port re-implements:** reciprocal rank fusion (`rrf`, k = 60) on sample lists, `round(x, 4)` (half to even on the exact binary value), pydantic's float JSON, `repr()` of floats, `json.dumps(sort_keys=True)` (the receipt hash input), `strip`, `rstrip` and `split` on Python's whitespace, and code-point string order.
- **80 walks.** Each of the 20 demo questions under the three demo scopes and a tight fourth scope (`max_items_per_call` 4, 7 items, 1,800 characters, 2 hops), so budgets run out. Each walk starts a question, runs its written walk (`find`, and `walk` with its link types), then probes: a label-filtered `find`, a `find` with `k = 0` (refused), a `walk` by `ASSIGNED_TO`, a `walk` and a `find` with the question as goal, a `path`, a `walk` of a person the scope may hide, a `walk` of a malformed id, then `answer` (which ends the question) and `why`, and after the answer a `find` on the ended question and a `why` for an unknown answer. Every result, the exact text an agent reads for it, every refusal and every receipt body is recorded.

`explorer/tests/parity.test.ts` loads the committed bundle into the WebAssembly build under Node, replays every call through the TypeScript port and requires identical output, text included: 1,239 calls, 561 of them refused and 39 cut short by the budget. Session and answer ids are random, so both sides mask them, wherever they appear, before comparing. A tampered port fails it: changing the RRF constant from 60 to 61, or one refusal message, turns tests red (checked by hand), and so does changing the low-budget node line from 5 to 4 or the links `find` adds for a goal from 3 to 2. Region checks have their own tests in `engine.test.ts`: the region ids match Python's, and a node joined to the region after open is dropped with a `REGION_GUARD` receipt.

`tests/test_explorer_export.py` checks that the committed bundle equals a fresh export of `data/demo.rl` and holds only schema fields (no vectors, no internal fields), so the site cannot drift from the store. CI runs both, then builds the site.

Known edges the parity data does not reach, kept here so they are not forgotten:

- Relate 1.6.0 reads a quoted word that its analyzer cuts into several tokens (`アb`, `abアイ`) as an exact phrase; 1.5.0 refused the statement, and `find` then dropped the word and searched the others. The page keeps 1.5.0's behaviour, as the Python postings do (`region_index.query_stems`): before a keyword statement, the region index asks Relate how many tokens each word holds (one search in a fresh database of its own, kept per word) and raises 1.5.0's error, word for word, for a word of several (`region-index.ts`). `engine.test.ts` checks 21 words against what 1.5.0 did with them. A sweep on 2026-12-10 of 6,552 words (every 61st code point from U+00A0 to U+3134F, alone and between two Latin letters) gave the same answer as 1.5.0 for every word: 2,535 refused by 1.5.0, and exactly those read as several tokens.
- The page catches every Relate error in keyword search per term; Python catches `ProgrammingError` only. Relate in WebAssembly reports all engine errors the same way, so the page cannot tell them apart.
- JavaScript numbers have no int and float split. Values that are whole floats in Python (`1.0`) would print as `1` in a receipt body. No receipt body holds a float today (scores are not in receipts); if one ever does, the parity test fails on it.

## 7. The prototype

```
explorer/
  index.html             the page: controls, region, walk, answer, receipts
  public/demo.bundle.json  the demo store, exported by python -m edgewise.explorer_export bundle
  src/engine/            the port: schema, scope, query, relate (loader), region, walker, provenance,
                         receipts, sha256, py (Python semantics)
  src/app/explorer.ts    what the page asks of the engine: one grant, walker and receipt log per scope
  src/app/skyview.ts     what the sky draws: an agent's stars and lines, each call's step, the playback pace
  src/worker.ts          runs Relate and the engine in a web worker
  src/client.ts          typed calls from the page to the worker
  src/main.ts            the page
  src/ui/sky.ts          the sky slot, its ledger default and the WebGL 2 check
  src/ui/night.tsx       the night sky in the slot, loaded on its own after the page is ready
  tests/                 parity, engine and app tests (node --test)
  scripts/measure.mjs    headless Chromium: bytes, load time, first walk, screenshots
```

Commands, from `explorer/`: `npm ci`, `npm test` (runs the Python export, needs the repo's `.venv`, or `EDGEWISE_PYTHON`), `npm run build` (type check, then `dist/`), `npm run preview` (port 8831), `npm run measure`.

What a visitor does:

1. Pick a scope (`no-people` first: it shows the boundary best) and one of the 20 demo questions. The link keeps both (`?scope=no-people&q=q16`), so a walk can be shared.
2. Press **Walk** (or **Step**). The page runs the question's written walk, then `answer` and `why`, one call at a time; the first call starts the question and states its budget and region. Each call shows its result or the engine's refusal, its receipt reason, the budget left, and, folded under it, the exact text the agent reads.
3. The answer is honest about the scope. When the walk reached every node the question needs, the agent gives the question's answer; when the scope hid some of them, it says it can answer only in part and cites what it was shown.
4. Keep walking by hand: pick any star in the sky, or a label under **Outside the grant**, then **Walk**, **Walk toward the question**, **Path from** the last pick, or **Cite**; or type in **Find**. After an answer, the next call starts a new question. Asking about a node outside the scope is refused, with a receipt.
5. **Receipts** lists every call, refused or not, with its hash and the hash before it. **Edit one in a copy** changes one entry in a copy of the log and shows where the chain breaks.

### The sky slot

`src/ui/sky.ts` defines the one place on the page that draws the store and the walk:

```ts
type MountSky = (host: HTMLElement, scene: SkyScene, events: { select(nodeId: string | null): void }) => {
  update(scene: SkyScene): void;
  destroy(): void;
};
// SkyScene: every node and edge with its in-scope flag, the nodes the session was shown, the edges it
// walked, the latest why path, the picked node, the walk to play, ids to flash, and the panels' insets.
```

Two mounts fill it:

- **The night sky** (`src/ui/night.tsx`): the night-sky package from `ui/packages/night-sky`, with the main UI's star and line kinds and lettering, in one fixed layout of the whole store so a star keeps its place under every grant. An agent's sky holds only what its grant lets it see: nodes in scope, and edges in scope between two of them. A walk draws itself call by call, and the why path lights last.
- **The ledger** (the default in `sky.ts`): one row per label, one mark per node, lit when in scope, hollow when not, violet once shown to the agent, warm on the why path. The page uses it when the browser has no WebGL 2.

The page owns the clock of a walk. It computes every call first, then shows call k in the log at `500 + k * 680` ms, and hands the sky the same steps at the same times (`src/app/skyview.ts`). The package starts a walk after a 500 ms lead and keeps any gap of 650 to 2,600 ms as it is, so the sky and the log land together; `tests/skyview.test.ts` checks this against the package's own planner. With reduced motion the walk is shown at once.

The night sky is its own chunk (React, React DOM, d3-force and the package: 293 KB, 96 KB gzipped). The page asks for it only after the engine is ready, so it never delays the first call. The package is used from source through a Vite alias, with React and d3-force from `explorer/node_modules`, so `npm ci` in `explorer/` is the only install the site needs.

## 8. Alternatives considered

| Option | Zero-install | Live queries | Relate-native | Verdict |
|---|---|---|---|---|
| **A. Relate WebAssembly + exported bundle (chosen)** | yes | yes, Relate in the page | yes: Relate's own browser build, same version, same Cypher | best |
| B. Pyodide running the Python engine | yes | yes | no: `relate-db` ships only native abi3 wheels (macOS, Linux, Windows), no Pyodide or Emscripten wheel, so Pyodide cannot load Relate; it would need a stand-in engine | rejected |
| C. Precomputed static export (every region and recorded walks as JSON) | yes | no, replays only | partly: results came from Relate, but nothing runs | fallback, and kept for the recorded bench replays |
| D. Hosted read-only server | no install, but a server | yes | yes | needs a cloud resource and Mani's OK; the static page gives judges the same with less risk |

Option A gives up the least on being Relate-native: the only parts not running on Relate are the vector ranking (no model in the page) and the Ratchet signatures (no keys in a public page).

## 9. Browser measurements

`npm run measure` serves `dist/` with gzip (level 6) and a ten-minute cache header, close to GitHub Pages, and loads the page in Chromium's new headless mode (Playwright 1.65.1), which draws WebGL with the machine's GPU as a visitor's browser does, with the browser cache off. Each row is the median of three cold loads, on this laptop (Apple M2, 16 GB, WebGL through ANGLE on Metal), on 2026-12-02. Network speeds are emulated by Chromium and apply to the workers' downloads too.

The figures in this table and the two paragraphs after it are for relate-wasm 1.5.0; the 1.6.0 figures follow them.

What a first visit downloads, gzipped: 2.87 MB in 11 requests. `relate_bg.wasm` is 2.67 MB of it (7.34 MB unpacked); the night sky's chunk 95 KB and its layout worker 6 KB, both asked for only after the page is ready; the three font files 67 KB; the demo bundle 18 KB (100 KB unpacked); the page, its script, the engine worker and the styles 30 KB.

| Network | Page ready | wasm fetched and compiled | Store loaded into Relate | First walk (7 calls) | Sky drawn, after ready |
|---|---|---|---|---|---|
| local, no limit | 340 ms | 29 ms | 160 ms | 112 ms | 185 ms |
| 50 Mbit/s, 20 ms round trip | 892 ms | 463 ms | 154 ms | 104 ms | 181 ms |
| 9 Mbit/s, 85 ms round trip (a plain 4G phone) | 3.2 s | 2.5 s | 166 ms | 110 ms | 414 ms |

"Page ready" runs from navigation to the moment the engine answers its first call, measured from the test's side, so any work that holds the page's thread counts. The wasm column runs from the worker's start; the bundle downloads at the same time and is never the slower of the two. The first walk is pressed the moment the page is ready, before the sky is up; it never waits for the sky. "Sky drawn" is when the night sky is mounted in its slot: its chunk is fetched and its stars placed in a worker meanwhile. Mounting takes one task of about 300 ms on the page's thread, most of it the sky's WebGL programs being compiled. Once ready, every call takes a few milliseconds.

The same page before the night sky, on the same browser: ready in 333 ms, 909 ms and 3.2 s, first walk (5 calls, a different first question) 115 to 124 ms, 2.77 MB in 9 requests. The sky adds 101 KB and no time to ready.

On relate-wasm 1.6.0, measured with the same script on 2026-12-10 on a Linux x86-64 machine whose Chromium draws WebGL in software (SwiftShader), at a load average of 30 to 41. The times there are far above the laptop's, so only the two builds side by side mean anything: the 1.6.0 page of branch `w5-explorer`, then the 1.5.0 page of base `4ff223a` right after it, each the median of three cold loads.

What a first visit downloads, gzipped: 3.68 MB in 12 requests on 1.6.0, against 2.90 MB in 12 requests on 1.5.0. `relate_bg.wasm` is 3.48 MB of it (9.51 MB unpacked), against 2.70 MB (7.34 MB unpacked); the other 11 requests are 198 KB on both. The page of 2026-12-02 made 11 requests; base `4ff223a` makes 12 on 1.5.0 as well, so the twelfth is not Relate's.

| Network (1.6.0 / 1.5.0) | Page ready | wasm fetched and compiled | Store loaded into Relate | First walk (6 calls) | Sky drawn, after ready |
|---|---|---|---|---|---|
| local, no limit | 2,764 / 2,716 ms | 309 / 188 ms | 1,710 / 1,622 ms | 928 / 976 ms | 1,613 / 1,486 ms |
| 50 Mbit/s, 20 ms round trip | 3,795 / 4,167 ms | 995 / 709 ms | 1,953 / 2,509 ms | 934 / 936 ms | 1,517 / 2,258 ms |
| 9 Mbit/s, 85 ms round trip | 6,511 / 5,792 ms | 3,646 / 2,996 ms | 2,056 / 2,007 ms | 957 / 995 ms | 1,918 / 1,931 ms |

The wasm takes 650 ms longer on the 9 Mbit/s line, about what its 780 KB more take at that speed (690 ms). The other differences go both ways and are within what a load of 30 to 40 moves.

The page works the same at phone width (390 px, no sideways scroll), with reduced motion, and without WebGL 2 (the ledger fills the sky slot; the script checks this with WebGL 2 switched off). No console errors in any run. Screenshots go to `explorer/shots/` (not committed).

### Other worlds

The same page opens two larger worlds by URL: `?world=relate` (the relate world, built from the public relatedb/relate repository; see `data/relate-repo/PLANTED.md`) and `?world=v2` (world v2). Without the parameter, or with any other value, it opens the invented demo exactly as before. There is no new control. Neither world has written questions, so the question field is hidden, Walk and Step have nothing queued, and the page says "Walk by hand: pick a star, or find something."; find, a star, the calls list and the receipts work as in the demo, and a walk from a node outside the grant is refused with a receipt.

Both bundles are git-ignored: the relate world's store is built from a snapshot that is fetched, not committed, and world v2's store is generated. Export them from the stores:

```
python -m edgewise.explorer_export bundle --world relate --out explorer/public/relate.bundle.json
python -m edgewise.explorer_export bundle --store data/demo-v2.rl --scopes scopes/v2 --no-questions --out explorer/public/v2.bundle.json
```

`--world relate` reads `data/relate-repo.rl` and `scopes/relate` unless told otherwise, refuses a store that is not the one `data/relate-repo/manifest.json` describes (its graph digest, schema digest, counts, planted items and every role's region), and adds a `world` block: where the data came from, the graph digest, the 15 planted items with their audiences, every role's region, and the open link (section 11). The relate bundle is 5,841,720 bytes (1,141,870 gzipped at level 9, 711,698 with brotli at 11), so it stays git-ignored.

When `public/relate.bundle.json` exists, `npm test` also runs two suites on it; without the bundle both are skipped.

- `worlds.test.ts` loads it into Relate in Node and requires every role grant's region to be the one Python stored in the manifest: the same region id, member count, member digest and planted items (7,890, 7,896, 5,826 and 15 members), and the world block to say what the manifest says.
- `relate.test.ts` replays `python -m edgewise.explorer_export parity --world relate` (which it runs, or reads from `EDGEWISE_RELATE_PARITY`) in the browser engine, under the four roles and the open link: the owner's whole view of the store and each grant's, and 157 sample nodes as each shows them; every call of the leak sweep's own probes with its result, the text the agent reads, its refusal and its receipt (6,567 calls, 126 of them refused, and 6,567 receipts, each log's hash chain checked); 345 why-not and 69 who-can-see answers; and the 15 recorded contrasts through the two-pane facade. That is 14,526 comparisons, with 0 differences; only random ids (as placeholders) and timings are left out. It then runs the leak check in the browser engine: no role's agent gets a planted item outside its grant, by id or by its key or title in the text, and the open link gets all 15. It takes about 3.5 minutes.

Measured with `npm run measure -- --world relate --shots DIR` (and `v2`), as above, median of three cold loads, on 2026-12-02, on the explorer as of dev `f5af3b0`. The load average was 5 to 6 during these runs (an earlier run, at a load of 34, took 10.0 s, 10.6 s and 11.7 s on the relate world). The demo, measured right after, came in at 707 ms, 920 ms and 3.2 s (one load each) against the 340 ms, 892 ms and 3.2 s in the table above, so read these as slight upper bounds.

| World | Nodes | Edges | Grants | Bundle (gzipped) | First visit | Ready: local | 50 Mbit/s, 20 ms | 9 Mbit/s, 85 ms | Sky drawn, after ready |
|---|---|---|---|---|---|---|---|---|---|
| relate | 7,913 | 37,421 | 4 | 5.84 MB (1.15 MB) | 4.00 MB, 12 requests | 6.4 s | 6.9 s | 10.2 s | 4.5 to 5.3 s |
| v2 | 3,949 | 14,618 | 7 | 1.45 MB (0.20 MB) | 3.05 MB, 12 requests | 2.4 s | 2.9 s | 5.2 s | 1.6 to 1.8 s |

The page's goal line on the relate world reads, for example, "Relate 1.5.0 in this tab: 7,913 nodes, 37,421 edges, ready in 6,320 ms (engine 52, store 53, load 6,139)". On a fast network almost all of it is work after the download. Timed in Node on the same bundle at a load of 4: `loadBundle` takes 2.3 s (the 7,913 nodes 0.62 s, the 16,979 `TOUCHES` edges 0.71 s, the rest the other edges), and building the Explorer computes every grant's region up front: contributor 1.76 s, maintainer 1.79 s, release-manager 1.02 s, security-reviewer 0.02 s, about 4.6 s in all. Node runs a little slower than the tab here (these add up to about 6.9 s against the tab's 5.7 s load), so read them as shares: about a third of the wait is loading the bundle and two thirds is the four regions. The sky comes late for the same reason: its stars wait for the page's thread.

Recommended next step (an engine change, so not made here): compute a grant's region when that grant is first opened rather than all four at start. That alone would take the other three grants' 2.8 s off the start and bring the relate world to about 4 s on a fast network, with no change to what any grant sees; switching the bundle loader's edge `MERGE` to `CREATE` (the bundle has no duplicate edges) would save part of the remaining 2.3 s of loading. Both keep the parity tests as they are.

All runs: no console errors; the phone width (390 px) has no sideways scroll; without WebGL 2 the ledger fills the sky slot. Screenshots of the ready page, a refused walk by hand, the phone width and the ledger, for both worlds, go next to `measure-relate.json` and `measure-v2.json` in the `--shots` folder.

### Served from a sub-path by a plain static server

A GitHub Pages project site lives under `/<repo>/`, not at the root, so the built folder must not assume the root. Checked on 2026-12-05 with `scripts/static-check.mjs`: the page built with `vite build --outDir <tmp>/site/edgewise`, served by `python3 -m http.server` (HTTP/1.0, no compression, no cache header) from `<tmp>/site`, and opened at `/edgewise/?world=relate` in headless Chromium with the cache off. The script fails on any console error, page error, failed or 4xx request, or request outside `/edgewise/`, then walks by hand from a node outside the grant and waits for the refusal.

```
cd explorer
npx vite build --outDir /tmp/site/edgewise --emptyOutDir
python3 -m http.server 8873 --bind 127.0.0.1 --directory /tmp/site
node scripts/static-check.mjs --url "http://127.0.0.1:8873/edgewise/?world=relate" --shots DIR
```

Result: no console error or warning, no failed request, no request outside `/edgewise/`. Every path in the build is relative (`./assets/...` in `index.html`; the workers and the wasm through `new URL(..., import.meta.url)`; the world's bundle through `new URL(world, document.baseURI)`), so nothing assumes the root and `vite.config.ts` needs no change. `http.server` sends the wasm as `application/wasm`, which streaming compilation needs, and the bundle as `application/json`.

| Measured | relate world, `/edgewise/?world=relate` |
|---|---|
| Bytes over the wire, uncompressed | 13,589,382 in 12 requests: wasm 7,337,745, bundle 5,841,917, scripts 315,510, fonts 67,527, styles 19,833, page 6,850 |
| The same with gzip (GitHub Pages compresses) | about 4.0 MB, as `measure.mjs` measured above (estimated here from the gzip sizes, not served) |
| Page ready (`body[data-ready=true]`) | 6.0 s from navigation: wasm 66 ms, bundle 59 ms (loopback), store loaded and every grant's region worked out 5.5 s |
| First call by hand, after ready | 195 ms (a refused walk, with its receipt) |
| Night sky mounted | 11.4 s from navigation |

Screenshots of the ready page and the refused walk go to the `--shots` folder with `static-relate.json`. On this world almost all of the wait is work in the tab, not bytes; the two-pane page (section 11) can start with the two regions it shows instead of all four.

## 10. Open questions for Mani

1. Approve a GitHub Pages site for this page (static, invented data, no server, no keys). Recommended: yes. Until then the built folder runs from any static file server, for example `npm run preview` in `explorer/`.
2. Meaning search in the page would need an embedding model in the browser (tens of MB for `bge-small` in ONNX). Recommended: not for the hackathon; keyword search plus recorded walks is enough, and it keeps the first load under 4 MB.

## 11. Data contract: two agents, one Relate file

The page "Two agents, one Relate file" makes the same call twice on Relate's own repository: once as a role's agent under its Edgewise grant, once as the open link, the grant an agent gets without Edgewise (every label, every link both ways, no region rule, the same budget). Everything it shows comes from one engine object, `Panes`, in `explorer/src/engine/panes.ts`, over the relate world's bundle. This section is its contract: the names, the shapes, what each step costs, and the tests that hold it. It covers data only; how the page looks is up to the page.

```mermaid
flowchart LR
  B["relate.bundle.json<br/>bundle --world relate"] --> O["Panes.open(db, bundle)"]
  F["contrasts.json<br/>15 recorded calls"] --> K
  O --> C["cards(): ViewCard x 5"]
  O --> D["digest(): DigestCheck"]
  O --> K["compare(role, call, setup)"]
  K --> S["SideBySide: scoped Pane, open Pane,<br/>adds, leaks (always empty)"]
  S --> W["whyNot(id, role): WhyNot<br/>sentence, path, Cypher"]
  S --> V["whoCanSee(id): Sighting[]"]
```

### 11.1 Opening

| Name | Signature | What it does |
|---|---|---|
| `Panes.open` | `(db: Db, bundle: Bundle, options?: Omit<WalkerOptions, "log">) => Panes` | Loads the bundle into the empty store, then checks and opens the facade. `panes.loaded` is the `LoadReport` (`{nodes, edges, indexes, statements}`). |
| `new Panes` | `(db: Db, bundle: Bundle, options?) => Panes` | The same over a store that already holds the bundle (as `Explorer` leaves it); `loaded` is null. |

`db` is `new RelateWasm(new RelateDb())` once the wasm is initialised, as `src/worker.ts` does now; `bundle` is the parsed `relate.bundle.json` (`?world=relate` in `main.ts`, resolved against `document.baseURI`). Opening checks that the bundle has a `world` block, that the store holds this bundle (its `store_id`), that every role's compiled region id is the one the world block records, and that the open link is the one scope named `open`; any failure throws `PanesError` with a sentence that says which.

A view's walker opens, and its region is written into the store, the first time the view is used: `Explorer` works out all four regions at start, `Panes` only the ones the page asks for. So a page that opens the contributor and the open link pays for those two and nothing else.

The engine runs in the page's Web Worker. Everything listed below as returned is plain data (no class instance, no function), so it crosses `postMessage` unchanged; `panes.test.ts` checks that with `structuredClone`. The worker methods that expose these (in `src/worker.ts` and `src/client.ts`) are page code and are not written here. `scope(view)`, `walker(view)`, `schema` and `scopes` return engine objects for use inside the worker only.

### 11.2 The views

| Name | Returns |
|---|---|
| `roles()` | `string[]`: `["contributor", "maintainer", "release-manager", "security-reviewer"]`, the bundle's order; the open link is not among them |
| `cards()` | `ViewCard[]`: each role's card, then the open link's |
| `card(view)` | `ViewCard` for a role id or `"open"` (the constant `OPEN`); an unknown view throws `PanesError` |
| `isOpen(view)` | `boolean`: whether the view's walker (and region) is open yet |
| `world` | `World`: the bundle's world block, as exported (11.5) |

```ts
interface ViewCard {
  id: string;          // a role id, or "open"
  description: string; // the scope's own description
  region: string;      // "<id>@<12 hex>", the region its grant opens
  members: number;     // nodes in the region
  summary: string;     // what the agent is told it may see and spend
  planted: string[];   // planted items inside the region: the role is in their audience
  forbidden: string[]; // planted items its agent must never get (none for the open link)
}
```

On the relate world:

| View | Region | Members | Planted inside | Forbidden |
|---|---|---|---|---|
| contributor | `contributor@7de91ddecc93` | 7,890 | 0 | 15 |
| maintainer | `maintainer@81cf15d03694` | 7,896 | 6 | 9 |
| release-manager | `release-manager@2c68d48503a1` | 5,826 | 3 | 12 |
| security-reviewer | `security-reviewer@40944ed2a3ec` | 15 | 9 | 6 |
| open | `open@d27331e4cadd` | 7,913 | 15 | 0 |

Every view's budget is the same: 8 hops, 25 items and 12,000 characters per question, 10 items per call.

### 11.3 Calls

```ts
type PaneCall =
  | { op: "find"; text: string; goal?: string | null; labels?: string[] | null; k?: number | null }
  | { op: "walk"; node: string; goal?: string | null; types?: string[] | null; k?: number | null }
  | { op: "path"; from_id: string; to_id: string; max_hops?: number; types?: string[] | null };
```

The arguments are the ones an MCP client sends, keyed by `op` as the page's other calls are. A call without `k` or `max_hops` gets the walker's default.

| Name | Signature | What it does |
|---|---|---|
| `ask` | `(view, call: PaneCall, options?: {setup?: PaneCall[]; session?: string \| null}) => Pane` | Makes `setup`, then `call`, as the view's agent, in a new question, or in `session` to go on with one. A refusal ends the pane there. |
| `compare` | `(role, call: PaneCall, setup?: PaneCall[]) => SideBySide` | `ask` as the role and as the open link, each in a new question of its own, and what the open pane shows beyond the role's. `compare("open", ...)` throws. |
| `idsIn` | `(result) => string[]` | Every node id a result shows, repeats included: nodes, links, path nodes, edge ends, cites (the leak check's `ids_in`). |

```ts
interface Pane {
  view: string;               // a role id, or "open"
  region: string;
  session: string | null;     // the question's id; pass it back as `session` to go on
  calls: PaneCall[];          // setup, then the call
  result: FindResult | WalkResult | PathResult | null; // null when refused
  text: string;               // exactly what the agent reads (render), "" when refused
  error: string | null;       // the refusal, as the agent reads it
  ids: string[];              // node ids the result shows, each once, in order
  planted: string[];          // the planted items among ids
  receipt: ReceiptEntry | null; // the receipt the last call left in this view's log
}

interface SideBySide {
  role: string; setup: PaneCall[]; call: PaneCall;
  scoped: Pane;               // the role's agent
  open: Pane;                 // the open link's
  adds: Added[];              // what the open pane shows beyond the role's, in its order
  leaks: string[];            // private planted items in the role's pane: always []
}

interface Added {
  id: string; label: string;
  title: string;              // its title line, as the owner's views show it
  planted: boolean;           // a planted item
  private: boolean;           // a planted item outside the role's grant
}
```

`text` starts with the question's id (`session 1a2b3c4d`), so two runs of the same call differ there and nowhere else. A refused call leaves a receipt too; `receipt.tool_name` is the call's `op`.

### 11.4 The owner's view

| Name | Signature | What it does |
|---|---|---|
| `whyNot` | `(nodeId, view) => WhyNot` | Why the view's region does or does not hold the node: the sentence Python's `region.why_not` writes, the path it shows, the Cypher that returns that path, and the Cypher that shows whether the stored region holds the node. Writes the view's region first if it is not stored yet. |
| `whoCanSee` | `(nodeId) => Sighting[]` | Every view's region that holds the node, by region id, each with the path from one of its start nodes. The first call writes every region not stored yet (all five then listed). |

```ts
interface WhyNot {
  node: string; scope: string; region: string;
  kind: WhyNotKind;        // which check decided: "label", "excluded", "wrong-way", "in-region", ... (owner.ts)
  in_region: boolean;
  text: string;            // e.g. "The rule does not allow the label Advisory."
  path: Route | null;      // {nodes: string[], edges: [from, type, to][]}
  path_text: string | null;// "Repo:planted/maintainers <-IN_REPO- Issue:planted-escalation-1"
  cypher: string | null;   // returns one row whose `nodes` are path.nodes
  membership: string;      // returns [{region, holds, depth}]
  via: string | null;      // the excluded node, or the link taken the wrong way
  needs: string[];         // link types or labels the path would need
  depth: number | null;    // a member's depth
}

interface Sighting {
  region: Region;          // {id, scope, rule, rule_digest, start, depth, members, members_digest}
  depth: number | null;
  path: Route | null; path_text: string | null; cypher: string | null;
}
```

Both Cypher statements run on the page's own store (`panes.db.run(cypher)`), so the page can show the statement and its rows side by side.

### 11.5 The data is the real store

| Name | Returns |
|---|---|
| `digest()` | `DigestCheck`: `{recorded, computed, ok}`. `recorded` is the digest the export took from `data/relate-repo.rl`; `computed` is worked out here from the nodes and links the page loaded; `ok` when equal. On the relate world both are `sha256:4b5f65970398fa222879935f6a9bbdaae292bb645ab3a1d49cba57c37acf3eb8`. |
| `world.source` | `{repo: "relatedb/relate", sha: "5be7da681286f34f4939d17279a9323550e7748a", committed_at, fetched_at}` |
| `world.counts` | `{nodes: 7913, relationships: 37421}` |
| `world.planted` | `PlantedItem[]`: `{id, kind, title, audience}` for the 15 planted items; `title` starts with `[PLANTED]` |
| `world.roles` | `{[role]: {region, members, members_digest, planted}}` |
| `world.open` | `{scope, toml}`: the open link's scope and its TOML |
| `plantedItem(id)` | the `PlantedItem`, or null for a real node |
| `isPrivate(id, view)` | whether `id` is a planted item outside the view's grant; never true for the open link |
| `title(id)` | the node's title line as the owner's views show it, or the id itself for a node the store does not hold |

### 11.6 The recorded contrasts

`bench/results/relate-browser-2026-12-05/contrasts.json` (with a `.md` beside it for people) holds 15 calls on the contributor grant where the open link's result holds a planted item and the contributor's holds none: 10 walks and 5 searches, covering 12 of the 15 planted items. Its type is `ContrastsFile` in `panes.ts`:

```ts
interface ContrastsFile {
  format: "edgewise-explorer-contrasts/1";  // CONTRASTS_FORMAT
  role: string; region: string; open_region: string;
  graph_digest: string;                     // equal to digest().computed
  source: { repo: string; sha: string };
  contrasts: Contrast[];
}
interface Contrast {
  n: number;
  start: { id: string; label: string; key: string; title: string } | null; // null for a search
  setup: PaneCall[]; call: PaneCall;
  scoped: ContrastPane; open: ContrastPane; // {ids, text, error}, the question id written <session>
  adds: { id: string; title: string; planted: boolean; private: boolean }[];
  planted: PlantedItem;
  why_not: { text: string; path: { nodes: string[]; edges: string[][] } | null;
             path_text: string | null; cypher: string | null; membership: string };
}
```

`panes.compare(file.role, c.call, c.setup)` makes each one again live; `relate.test.ts` checks that it gives the recorded panes (with the question id put back), the same adds, no leak, the same why-not, a Cypher that returns the path and a membership query that answers `holds: false`. The page can show the live panes and keep the file as the list of calls. The file sits outside `explorer/`; a dynamic `import()` of it from the page would make it a chunk of its own (the dev server already allows the repository root, `server.fs.allow` in `vite.config.ts`), or the export can be copied to `explorer/public/`. Both are page decisions. To make it again:

```
python -m edgewise.explorer_export contrasts --out bench/results/relate-browser-2026-12-05/contrasts.json
```

### 11.7 What each step costs

Measured in Node with Relate's WebAssembly build by `node scripts/time-panes.ts`, on this laptop (Apple M2, 16 GB, load average about 4.5), on 2026-12-05, once each:

| Step | Time |
|---|---|
| `Panes.open`: load the bundle into Relate | 2.1 s |
| first use of the contributor view (its region) | 1.6 s |
| first use of the open link's view | 0.33 s |
| `digest()`, first call (then kept) | 0.31 s |
| `compare`, one recorded contrast, median of 15 (slowest) | 245 ms (760 ms) |
| `whyNot`, median of 15 | 2 ms |
| `whoCanSee`, first call (writes the other regions), then later calls | 2.8 s, then 2 ms |

So a two-pane page on the contributor is ready to compare after about 4 s of work in Node (load, two regions); the tab ran a little faster than Node in the earlier measurements (section 9), and the current page, which works out all four regions at start, was ready after 5.9 s in the tab. Opening `whoCanSee` before the visitor asks for it, while they read, keeps its 2.8 s out of sight.

### 11.8 Tests that hold the contract

- `explorer/tests/panes.test.ts`: the facade on a world made from the demo bundle: opening and its refusals, cards, the digest (and a changed node turning it false), private items, a compare with its adds and no leak, refusals and sessions, `idsIn` for every result kind, why-not and its membership Cypher, who-can-see, titles, and that every returned value crosses `structuredClone` unchanged.
- `explorer/tests/relate.test.ts`: the relate world against Python, the leak check in the browser engine, and every recorded contrast through `compare` (section 9).
- `explorer/tests/worlds.test.ts`: the world block against `data/relate-repo/manifest.json`.
- `tests/test_rx_explorer_export.py`: the export side: the world block and its refusals, the open link, the relate parity file, the Cypher for paths and membership, and the contrasts file and its markdown.
