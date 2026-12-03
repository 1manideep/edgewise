# The browser explorer: feasibility and design

A judge opens one URL and, with nothing to install, walks the made-up demo workspace as a scoped agent and sees what that agent can and cannot see. This document records whether Relate's WebAssembly build can carry that, what was measured, and how the prototype in `explorer/` is built.

Credit: the idea of a zero-install Relate page in the browser comes from the Relate Ideas list ([github.com/jexp/relate-ideas](https://github.com/jexp/relate-ideas)), whose WASM category and entries such as "Graph School" (Cypher in a browser tab, no install) and "Keyhive's Share Menu" (grants scoped to subgraph selections, checked with Cypher at the surface) shaped this page.

## 1. Verdict

**Feasible, on the real engine.** Relate publishes its WebAssembly build to npm as `@relate/relate-wasm`, at the same version Edgewise pins in Python (1.5.0). It runs every Cypher template the walker uses, including full-text `SEARCH` and `ALL SHORTEST` quantified path patterns, and returned the same rows and the same full-text scores as `relate-db` 1.5.0 in Python on the queries checked. It cannot open a `.rl` file, so a build step exports the demo store to a JSON bundle (100 KB) that loads into an in-memory `RelateDb` at start.

## 2. What ships, and how it loads

| Question | Finding | Evidence |
|---|---|---|
| Is there a browser build? | Yes: `@relate/relate-wasm` on npm, built from `surfaces/relate-wasm` in `relatedb/relate`. Versions 1.0.0 to 1.5.0; 1.5.0 published 2026-12-01, the same day as the Python 1.5.0 Edgewise pins. | npm registry; upstream commit `91575ed` (2026-12-02) |
| How is it loaded? | An ES module (`relate.js`, wasm-bindgen glue) plus `relate_bg.wasm`. `await init(wasmUrl)` then `new RelateDb()`. In Node, `initSync({ module })` with the bytes. | package `README.md`, `relate.d.ts` |
| API | `execute(cypher, paramsJson)` returns the standard Relate wire envelope as JSON text (`columns`, `rows`, `stats`, `error`); `executeScript` runs several statements; `renderResult` renders a recording. Engine errors come back in `error`, not as exceptions. A Rust panic traps the instance (`isWasmTrap` in `trap.js`); the page must then start a new worker. | `relate.d.ts`, `trap.js` |
| Can it open a `.rl` file? | No. `new RelateDb()` is in-memory; `RelateDb.open("opfs://<name>")` opens a durable store in the browser's origin-private file system, only in a dedicated worker. There is no call that takes the bytes of a `.rl` file, and the OPFS slot layout is internal (a private catalog format), so writing a `.rl` into OPFS by hand would depend on undocumented internals. | `relate.d.ts`, `opfs.js`, `src/opfs/catalog.rs` |
| Which queries work? | Every template in `src/edgewise/query.py` that does not need a vector: `CREATE CONSTRAINT ... IS UNIQUE`, `CREATE FULLTEXT INDEX ... OPTIONS {indexConfig: {fulltext.analyzer: 'english'}}`, `UNWIND ... CREATE ... SET`, `MERGE`, full-text `SEARCH ... SCORE AS score`, map projection `n {.key, .title}`, `startNode(r) = a`, `any(l IN labels(b) ...)`, `MATCH p = ALL SHORTEST ... {1,4}`, `datetime()`. The 45 analyzers Python lists are all present, `english` included. | spike runs, section 4 |
| Vector search? | The engine supports vector indexes, but the browser has no embedding model to turn a question into a vector. The page uses the walker's own no-model path (keyword and exact-key search, title-word ranking for `walk` with a goal), which the Python engine already takes when the model is unavailable, and says so on screen. | `walker.py` `MEANING_OFF`, `_keyword_scores` |

## 3. Size and time

Measured on this laptop (Apple M2, 16 GB), Node 24.11.1, relate-wasm 1.5.0.

| Item | Size |
|---|---|
| npm tarball | 2.70 MB |
| `relate_bg.wasm` | 7.34 MB raw, 2.66 MB gzip -9, 1.89 MB brotli -q 11 |
| `relate.js` glue | 29.6 KB |
| Demo bundle (all 285 nodes and 612 edges, the scopes and questions, no vectors) | 100 KB raw |

GitHub Pages serves gzip, so a first visit downloads about 2.8 MB in total. Later visits come from the browser cache.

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
    RL[("data/demo.rl<br/>relate-db 1.5.0")] --> EX["python -m edgewise.explorer_export<br/>schema, scopes, nodes, edges"]
    EX --> BU["explorer/public/demo.bundle.json<br/>100 KB, no vectors"]
    BU --> VB["vite build"]
    WA["@relate/relate-wasm 1.5.0<br/>relate_bg.wasm"] --> VB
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

What a first visit downloads, gzipped: 2.87 MB in 11 requests. `relate_bg.wasm` is 2.67 MB of it (7.34 MB unpacked); the night sky's chunk 95 KB and its layout worker 6 KB, both asked for only after the page is ready; the three font files 67 KB; the demo bundle 18 KB (100 KB unpacked); the page, its script, the engine worker and the styles 30 KB.

| Network | Page ready | wasm fetched and compiled | Store loaded into Relate | First walk (7 calls) | Sky drawn, after ready |
|---|---|---|---|---|---|
| local, no limit | 340 ms | 29 ms | 160 ms | 112 ms | 185 ms |
| 50 Mbit/s, 20 ms round trip | 892 ms | 463 ms | 154 ms | 104 ms | 181 ms |
| 9 Mbit/s, 85 ms round trip (a plain 4G phone) | 3.2 s | 2.5 s | 166 ms | 110 ms | 414 ms |

"Page ready" runs from navigation to the moment the engine answers its first call, measured from the test's side, so any work that holds the page's thread counts. The wasm column runs from the worker's start; the bundle downloads at the same time and is never the slower of the two. The first walk is pressed the moment the page is ready, before the sky is up; it never waits for the sky. "Sky drawn" is when the night sky is mounted in its slot: its chunk is fetched and its stars placed in a worker meanwhile. Mounting takes one task of about 300 ms on the page's thread, most of it the sky's WebGL programs being compiled. Once ready, every call takes a few milliseconds.

The same page before the night sky, on the same browser: ready in 333 ms, 909 ms and 3.2 s, first walk (5 calls, a different first question) 115 to 124 ms, 2.77 MB in 9 requests. The sky adds 101 KB and no time to ready.

The page works the same at phone width (390 px, no sideways scroll), with reduced motion, and without WebGL 2 (the ledger fills the sky slot; the script checks this with WebGL 2 switched off). No console errors in any run. Screenshots go to `explorer/shots/` (not committed).

### Other worlds

The same page opens two larger worlds by URL: `?world=relate` (the relate world, built from the public relatedb/relate repository; see `data/relate-repo/PLANTED.md`) and `?world=v2` (world v2). Without the parameter, or with any other value, it opens the invented demo exactly as before. There is no new control. Neither world has written questions, so the question field is hidden, Walk and Step have nothing queued, and the page says "Walk by hand: pick a star, or find something."; find, a star, the calls list and the receipts work as in the demo, and a walk from a node outside the grant is refused with a receipt.

Both bundles are git-ignored: the relate world's store is built from a snapshot that is fetched, not committed, and world v2's store is generated. Export them from the stores:

```
python -m edgewise.explorer_export bundle --store data/relate-repo.rl --scopes scopes/relate --no-questions --out explorer/public/relate.bundle.json
python -m edgewise.explorer_export bundle --store data/demo-v2.rl --scopes scopes/v2 --no-questions --out explorer/public/v2.bundle.json
```

When `public/relate.bundle.json` exists, `npm test` also loads it into Relate in Node and requires every role grant's region to be the one Python stored in `data/relate-repo/manifest.json`: the same region id, member count, member digest and planted items. It passes on the real world (7,890, 7,896, 5,826 and 15 members); without the bundle the test is skipped.

Measured with `npm run measure -- --world relate --shots DIR` (and `v2`), as above, median of three cold loads, on 2026-12-02, on the explorer as of dev `f5af3b0`. The load average was 5 to 6 during these runs (an earlier run, at a load of 34, took 10.0 s, 10.6 s and 11.7 s on the relate world). The demo, measured right after, came in at 707 ms, 920 ms and 3.2 s (one load each) against the 340 ms, 892 ms and 3.2 s in the table above, so read these as slight upper bounds.

| World | Nodes | Edges | Grants | Bundle (gzipped) | First visit | Ready: local | 50 Mbit/s, 20 ms | 9 Mbit/s, 85 ms | Sky drawn, after ready |
|---|---|---|---|---|---|---|---|---|---|
| relate | 7,913 | 37,421 | 4 | 5.84 MB (1.15 MB) | 4.00 MB, 12 requests | 6.4 s | 6.9 s | 10.2 s | 4.5 to 5.3 s |
| v2 | 3,949 | 14,618 | 7 | 1.45 MB (0.20 MB) | 3.05 MB, 12 requests | 2.4 s | 2.9 s | 5.2 s | 1.6 to 1.8 s |

The page's goal line on the relate world reads, for example, "Relate 1.5.0 in this tab: 7,913 nodes, 37,421 edges, ready in 6,320 ms (engine 52, store 53, load 6,139)". On a fast network almost all of it is work after the download. Timed in Node on the same bundle at a load of 4: `loadBundle` takes 2.3 s (the 7,913 nodes 0.62 s, the 16,979 `TOUCHES` edges 0.71 s, the rest the other edges), and building the Explorer computes every grant's region up front: contributor 1.76 s, maintainer 1.79 s, release-manager 1.02 s, security-reviewer 0.02 s, about 4.6 s in all. Node runs a little slower than the tab here (these add up to about 6.9 s against the tab's 5.7 s load), so read them as shares: about a third of the wait is loading the bundle and two thirds is the four regions. The sky comes late for the same reason: its stars wait for the page's thread.

Recommended next step (an engine change, so not made here): compute a grant's region when that grant is first opened rather than all four at start. That alone would take the other three grants' 2.8 s off the start and bring the relate world to about 4 s on a fast network, with no change to what any grant sees; switching the bundle loader's edge `MERGE` to `CREATE` (the bundle has no duplicate edges) would save part of the remaining 2.3 s of loading. Both keep the parity tests as they are.

All runs: no console errors; the phone width (390 px) has no sideways scroll; without WebGL 2 the ledger fills the sky slot. Screenshots of the ready page, a refused walk by hand, the phone width and the ledger, for both worlds, go next to `measure-relate.json` and `measure-v2.json` in the `--shots` folder.

## 10. Open questions for Mani

1. Approve a GitHub Pages site for this page (static, invented data, no server, no keys). Recommended: yes. Until then the built folder runs from any static file server, for example `npm run preview` in `explorer/`.
2. Meaning search in the page would need an embedding model in the browser (tens of MB for `bge-small` in ONNX). Recommended: not for the hackathon; keyword search plus recorded walks is enough, and it keeps the first load near 3 MB.
