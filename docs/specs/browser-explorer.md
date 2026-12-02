# The browser explorer: feasibility and design

A judge opens one URL and, with nothing to install, walks the made-up demo workspace as a scoped agent and sees what that agent can and cannot see. This document records whether Relate's WebAssembly build can carry that, what was measured, and how the prototype in `explorer/` is built.

Credit: the idea of a zero-install Relate page in the browser comes from the Relate Ideas list ([github.com/jexp/relate-ideas](https://github.com/jexp/relate-ideas)), whose WASM category and entries such as "Graph School" (Cypher in a browser tab, no install) and "Keyhive's Share Menu" (grants scoped to subgraph selections, checked with Cypher at the surface) shaped this page.

## 1. Verdict

**Feasible, on the real engine.** Relate publishes its WebAssembly build to npm as `@relate/relate-wasm`, at the same version Edgewise pins in Python (1.5.0). It runs every Cypher template the walker uses, including full-text `SEARCH` and `ALL SHORTEST` quantified path patterns, and returned the same rows and the same full-text scores as `relate-db` 1.5.0 in Python on the queries checked. It cannot open a `.rl` file, so a build step exports the demo store to a JSON bundle (91 KB) that loads into an in-memory `RelateDb` at start.

## 2. What ships, and how it loads

| Question | Finding | Evidence |
|---|---|---|
| Is there a browser build? | Yes: `@relate/relate-wasm` on npm, built from `surfaces/relate-wasm` in `relatedb/relate`. Versions 1.0.0 to 1.5.0; 1.5.0 published 2026-12-01, the same day as the Python 1.5.0 Edgewise pins. | npm registry; upstream commit `91575ed` (2026-12-02) |
| How is it loaded? | An ES module (`relate.js`, wasm-bindgen glue) plus `relate_bg.wasm`. `await init(wasmUrl)` then `new RelateDb()`. In Node, `initSync({ module })` with the bytes. | package `README.md`, `relate.d.ts` |
| API | `execute(cypher, paramsJson)` returns the standard Relate wire envelope as JSON text (`columns`, `rows`, `stats`, `error`); `executeScript` runs several statements; `renderResult` renders a recording. Engine errors come back in `error`, not as exceptions. A Rust panic traps the instance (`isWasmTrap` in `trap.js`); the page must then start a new worker. | `relate.d.ts`, `trap.js` |
| Can it open a `.rl` file? | No. `new RelateDb()` is in-memory; `RelateDb.open("opfs://<name>")` opens a durable store in the browser's origin-private file system, only in a dedicated worker. There is no call that takes the bytes of a `.rl` file, and the OPFS slot layout is internal (a private catalog format), so writing a `.rl` into OPFS by hand would depend on undocumented internals. | `relate.d.ts`, `opfs.js`, `src/opfs/catalog.rs` |
| Which queries work? | Every template in `src/edgewise/query.py` that does not need a vector: `CREATE CONSTRAINT ... IS UNIQUE`, `CREATE FULLTEXT INDEX ... OPTIONS {indexConfig: {fulltext.analyzer: 'english'}}`, `UNWIND ... CREATE ... SET`, `MERGE`, full-text `SEARCH ... SCORE AS score`, map projection `n {.key, .title}`, `startNode(r) = a`, `any(l IN labels(b) ...)`, `MATCH p = ALL SHORTEST ... {1,4}`, `datetime()`. The 45 analyzers Python lists are all present, `english` included. | spike runs, section 4 |
| Vector search? | The engine supports vector indexes, but the browser has no embedding model to turn a question into a vector. The page uses the walker's own no-model path (keyword and exact-key search, title-word ranking for `next_hop`), which the Python engine already takes when the model is unavailable, and says so on screen. | `walker.py` `MEANING_OFF`, `_keyword_scores` |

## 3. Size and time

Measured on this laptop (Apple M2, 16 GB), Node 24.11.1, relate-wasm 1.5.0.

| Item | Size |
|---|---|
| npm tarball | 2.70 MB |
| `relate_bg.wasm` | 7.34 MB raw, 2.66 MB gzip -9, 1.89 MB brotli -q 11 |
| `relate.js` glue | 29.6 KB |
| Demo bundle (all 285 nodes and 612 edges, no vectors) | 91 KB raw |

GitHub Pages serves gzip, so a first visit downloads about 2.8 MB in total. Later visits come from the browser cache.

| Step (Node, warm disk) | Time |
|---|---|
| `WebAssembly.compile` of the module | 8 ms |
| instantiate | 1 ms |
| create 6 constraints and 13 full-text indexes | 34 ms |
| load 285 nodes (datetimes as `datetime()`) | 54 ms |
| load 612 edges (`MERGE`, matched by label and `_id`) | 56 ms |
| one `fetch_props` query | 5 ms |

So the engine is ready about 150 ms after the bytes arrive. Browser numbers, measured with headless Chromium on the built site, are in section 8.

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
    EX --> BU["explorer/public/demo.bundle.json<br/>91 KB, no vectors"]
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
    COMP --> WALK["walker: find, neighbors, next_hop,<br/>path, answer, why (port of walker.py)"]
    WALK -->|"fixed Cypher templates<br/>(port of query.py)"| RDB[("Relate in WebAssembly")]
    RDB --> WALK
    WALK --> UI["page: region, results, budget,<br/>receipts, why-path"]
    UI --> SKY["sky slot<br/>(night-sky component later)"]
  end
```

Rules the port keeps:

- **One engine.** Every read goes through Relate: the same Cypher text, the same parameters, the same indexes. The TypeScript port covers only what Python does around the queries: compiling a scope, choosing templates, ranking (RRF, k = 60), budgets, provenance.
- **Same region.** `compileScope`, `edgeOk`, `visibleProps`, `searchProps`, `titleProps` and the region view (`Graph.view`, `Graph.node` in `ui_api.py`) are line-for-line ports with the same error messages.
- **No model, said out loud.** `find` and `next_hop` take the walker's no-model path, and the page shows the walker's own message for it.
- **Receipts without keys.** A public page holds no Ratchet token and no store secret. Each call still leaves a receipt with the same body Python writes (`nodes`, `edges`, `items`, `chars`, `hops`, `budget`, reason `OK`, `BUDGET_EXHAUSTED` or `REFUSED`), chained with SHA-256 the way Ratchet chains its log, and labeled as an unsigned browser log.
- **Invented data only.** The bundle is exported from `data/demo.rl`; nothing from a real board.

## 6. Parity test

`explorer/tests/parity.test.ts` runs the Python engine (`python -m edgewise.explorer_export parity`) to produce, for every demo scope:

- the region: which nodes and edges the scope sees, and for every node, its visible and hidden properties and which of its edges are in scope;
- `compileScope` errors for a set of bad scopes;
- `keyword_terms` for a set of texts, including unspaced scripts;
- full walk transcripts: every public demo question's walk (`find`, `neighbors`), then `next_hop`, `path`, `answer`, `why` and `end`, with every result, every refusal and every receipt body.

It then runs the TypeScript port on the WebAssembly build with the same inputs and requires identical output. Session and answer ids (random) and timings are the only fields left out.

A pytest test checks that the committed bundle equals a fresh export of `data/demo.rl`, so the site cannot drift from the store.

## 7. Alternatives considered

| Option | Zero-install | Live queries | Relate-native | Verdict |
|---|---|---|---|---|
| **A. Relate WebAssembly + exported bundle (chosen)** | yes | yes, Relate in the page | yes: Relate's own browser build, same version, same Cypher | best |
| B. Pyodide running the Python engine | yes | yes | no: `relate-db` ships only native abi3 wheels (macOS, Linux, Windows), no Pyodide or Emscripten wheel, so Pyodide cannot load Relate; it would need a stand-in engine | rejected |
| C. Precomputed static export (every region and recorded walks as JSON) | yes | no, replays only | partly: results came from Relate, but nothing runs | fallback, and kept for the recorded bench replays |
| D. Hosted read-only server | no install, but a server | yes | yes | needs a cloud resource and Mani's OK; the static page gives judges the same with less risk |

Option A gives up the least on being Relate-native: the only parts not running on Relate are the vector ranking (no model in the page) and the Ratchet signatures (no keys in a public page).

## 8. Browser measurements

Filled in from the built prototype (headless Chromium, see `explorer/scripts/measure.mjs`).

## 9. Open questions for Mani

1. Approve a GitHub Pages site for this page (static, invented data, no server, no keys). Recommended: yes. Without it, the same folder can be served by `edgewise demo`.
2. Meaning search in the page would need an embedding model in the browser (tens of MB for `bge-small` in ONNX). Recommended: not for the hackathon; keyword search plus recorded walks is enough, and it keeps the first load near 3 MB.
