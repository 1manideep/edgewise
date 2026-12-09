# Port lane notes (branch site-port)

The site is one page: `site/src/page.html` (CSS and markup) and `site/src/app.js` (one block, `{ 'use strict'; ... }`).
`sh site/build.sh` writes `site/public/index.html`, which is tracked. Build before every commit.

## Commits, one per item

| Commit | Item |
| --- | --- |
| df0d92d | The approved final UI as plain code (no picker, gates or test switches); `data/compare-runs.json` and `site/tools/export_compare.py` |
| c7435d0 | Landing links draw at the deployed landing's pace |
| 098eb75 | Ask opens a new chat on every entry; history button and list |
| 8ef3cb3 | Connect: "Try it yourself" card, demo file facts, setup lines, build HEAD check |
| f3e9ecd | Seams: one suggestions list, one run object for Compare |
| 4c40ce3 | Landing: names placed again once the web font is in |

## What changed, by file and function

### app.js

- **Landing pace (c7435d0)**
  - `LAND` is now GROW 0.55, END 8.2.
  - `LAND_PACE` holds 41 moments measured from the deployed landing. `landPace(f)` interpolates them.
  - In `buildLand`, each link starts when the light reaches its nearer star, ranked as a share of all links and mapped through `landPace`.
  - The full draw takes about 8.5 s. Reduced motion shows the final frame.
- **Ask history (098eb75)**
  - `askNew` runs on every entry to `#ask`, so Ask always opens on an empty chat.
  - `histRead`, `histWrite`, `histAdd`, `histWhen`, `histOpen`, `histSync` and `histBoot` manage the history.
  - History is stored in localStorage under `edgewise-ask-history`, every access wrapped in try/catch.
  - The page works without storage: the history is then kept for that page only.
  - The button is hidden while the history is empty.
  - The button `#chat-hist` sits next to the new-chat `+`. Its popover `#chat-hist-pop` has "Clear history".
  - Compare is untouched.
- **Try it yourself (8ef3cb3)**
  - `DEMO_FILE` is the one place for the download: url, name, bytes 119414784, sha256, items, links, and `ok`. `ok` is written by build.sh.
  - `REPO` and `SETUP_LINES` hold the README's four lines. `renderSettings` reuses them for Run Edgewise.
  - The card is built by `tryCard()`, `tryFile(f)`, `tryLines(lines, label)` and `tryCode(line)`.
  - `codeHtml(text)` is shared with `codeCopy`.
  - The copy handler restores a text button's label. Icon buttons (`.copy-i`) swap to a tick instead.
  - With `ok: false`, the card shows the setup alone (`.try-solo`), with no file, no Relate line and no download.
- **Router**
  - `#settings/<card>` opens Connect on `set-<card>` through `connectJump`.
  - Cards: try, run, ask, add, store, agents.
  - The `#settings` check is handled in both `go()` and `moveView`.
- **Connect rail**
  - `data-gap` now sits wherever a step and a non-step meet. The rail reads: Try, gap, three steps, gap, Store and Agents.
- **Seam 1, suggestions (f3e9ecd)**
  - `askRuns()` is plain data. Its `match` field is a pattern string, compiled in `askRunOf` with a try/catch.
  - `askSuggested(id)` and `askPlaceholder()` read from that list.
  - The empty state, the "not recorded" answer, the input placeholder, Connect step 3's command and `askWithout` all read the same list.
  - A `data/suggestions.json` with the same fields can replace `askRuns()` later. The brief's suggestion must stay the question the example run answers.
- **Seam 2, run object (f3e9ecd)**
  - `cmpValid(d)` accepts only `edgewise-compare/1`. Both sides need steps (finite ms), `totals.ms > 0` and an answer string.
  - `cmpLoad(d)` returns false for anything else and leaves the shown run alone.
  - Called again with a valid run, `cmpLoad` removes the strip and both panes and rebuilds. A live result can go in this way.
- **Landing names (4c40ce3)**
  - In `buildLand`, `document.fonts.ready` now re-runs `landKeepOut`, `landTags` and `sizeLand`, so the names are measured with the real font.
  - The approved page reaches the same placement a moment later. Screenshots taken around 2.7 s caught either state, which was the "flaky" landing diff. Both pages now settle on identical tag boxes.

### page.html

- **Try card CSS** (`.try-*`, `.copy-i`):
  - columns .9fr / 1.3fr;
  - one column at ≤900px;
  - the file row wraps at ≤640px;
  - 44px copy targets on coarse pointers;
  - transitions off under reduced motion.
- **Settings nav**: `.set-nav .set-nav-gap { margin-top: 0 }` at ≤900px. The nav wraps there, and the gap had lifted one name. This also drops the approved Agents offset at that width, on purpose.
- **How it works**: the end now has a third button, "Try it yourself" (`#settings/try`). At ≤640px, `.read-close .btn` flexes so all three fit.
- **New SVG symbols**: `i-copy`, `i-check`, `i-store`.

### build.sh

- Reads `url` and `bytes` from the `DEMO_FILE` block, and exits 1 if either is missing.
- HEADs the url with `curl -sSIL --max-time 25 --retry 2`, following redirects. The download shows only on `200` with a content-length equal to `bytes`.
- Writes the result into `ok: /* __DEMO_FILE_OK__ */`, asserting the marker appears exactly once.
- Prints `demo data download shown` or `demo data download left out`, with the reason.
- `DEMO_FILE_CHECK=off` skips the check and builds without the download.
- Tested: 404, size mismatch and bad host give false; missing bytes exits 1; the real release gives true.
- The committed index.html has `ok: true`.
- The 119 MB file is never hosted on Firebase. The link points at the GitHub release `demo-data-v2`.

## Checks run

All checks ran headless, through the memory gate, served from `site/public` on 8801.

- **Matrix** (`shots/matrix/`): every route at dark-1440-reduce, light-390-reduce, light-1440-motion and dark-390-motion.
  - Routes: landing; Ask at rest, answered and with history open; Compare mid and done; How it works and its end; each of the six Settings cards; Crew.
  - Result: ALL PASS. No console or page errors, no sideways scroll, no stray scrollbars, no em or double dashes, no middle dots, no uppercase-by-CSS labels.
  - I looked at the contact sheets: `shots/sheet-390-dark.png`, `sheet-390-light.png`, `sheet-1440-light.png`.
- **Side by side with the approved page** (cmp, 4 reduced configs), 0 errors, nothing sideways.
  - Element diffs appear only where intended: the history button, the Try card, the third How button, and the chat head's `position: relative`.
  - Landing pixels match once both pages have their fonts (see `shots/landing-names/`).
- **Try card** (`shots/try/`): 21 checks per config, with and without the download, ALL PASS. Covers copy per line, Copy all, the SHA, the nav, the How link and `#settings/run`. Nothing is fetched from the release.
- **Seams** (`shots/seams/`): 10 checks ALL PASS. **Ask history** (`ask-history-*`): ALL PASS.
- **Tests and lint**:
  - No file under `tests/` touches `site/`, so there were no targeted pytest runs.
  - ruff is clean on `site/tools`.
  - The lint items in build.sh's inline Python (SIM115, E501) were already there. I added no Python that needs a subprocess.

## For the next lane

- To show a live Compare result: build an `edgewise-compare/1` object and call `cmpLoad(run)`. Check its return.
- To move suggestions to JSON: fetch it and return it from `askRuns()`. Keep the fields `id`, `q`, `tag` and `match` (pattern string).
- If the demo file moves: change `DEMO_FILE.url` (and `bytes` and `sha256` if it changed) and rebuild. The HEAD check decides whether the button shows.
- `shots/` is untracked working output, not for the repo.
