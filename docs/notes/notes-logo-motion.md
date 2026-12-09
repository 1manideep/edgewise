# Logo and landing pace (branch site-logo-motion)

Commits on top of integ-dec4 569ef78:

- 7752c0a Landing: the first constellation draws at the pace of the rest
- 385bb45 One mark everywhere: the walk mark in the brand blue

Shots: scratchpad/logo/out/ (paths in the last section).

## 1. The landing's pace

### What it was doing

`site/src/app.js`, `landGen` (section 7). Every link grows in the same 0.55 s (`LAND.GROW`, ease-out cubic).
That is the same for every link in every set, before and after. What differed was **when** the links start.
A link starts when the light reaches its nearer star. Its distance, as a share of all the links, is mapped
to a moment on `LAND_PACE`, a curve measured from an older deployed landing. That curve is slow at the start:

| stretch of LAND_PACE | seconds per fortieth of the links |
|---|---|
| fortieths 0 to 1 | 0.68 (the root hub's burst, then a 0.70 s wait with nothing new) |
| fortieths 4 to 7 | 0.32, 0.53, 0.29 |
| the rest, on average | 0.15 |

At 1440 x 900 the first set (the root constellation, "QRY Exports and reports", 889 of 6,061 links)
covers fortieths 0 to 5.9. So it drew alone for 1.84 s before anything else moved.

Measured from the link schedule, with frames painted at fixed moments every 0.15 s:

| | before | after |
|---|---|---|
| first set: from its first link to its last start | 1.84 s | 0.90 s |
| first set: 10% to 90% of its links started | 1.52 s | 0.80 s |
| longest wait inside the first set with no new link | 0.70 s | 0.18 s |
| whole sky while the first set draws | 485 links/s, 0.313 s per fortieth | 998 links/s, 0.152 s per fortieth |
| everything after the first set | 997 links/s, 0.152 s per fortieth | 997 links/s, 0.152 s per fortieth |
| each link's own draw time | 0.55 s, every set | 0.55 s, every set |
| later sets: 10% to 90% started, each | unchanged (for example g5 0.45 s, g3 0.74 s, g7 1.69 s) | the same values |
| fence glows (env files, Leadership) | 6.92 s, 7.34 s | 5.97 s, 6.40 s |
| sky still | 8.59 s | 7.65 s |

The first set now draws at 0.152 s per fortieth, the same rate as everything after it. Its 10% to 90% time
(0.80 s) sits with the middle sets (0.45 to 0.74 s), and its longest wait (0.18 s) is below their 0.19 to 0.52 s.
Other screens: 390 x 844 gives 0.162 against 0.163 s per fortieth, 1024 x 768 gives 0.152 against 0.152,
and 1920 x 1080 gives 0.151 against 0.151.

### What changed

- `landGen`: `when` is split into `share(d)` (the link's share, as before) and the moment. `f1` is the share
  at which the root constellation's last link starts. `later` is the rest's rate,
  `(landPace(1) - landPace(f1)) / (1 - f1)`. Up to `f1` a link starts at `landPace(0) + f * later`. After `f1`
  it starts at `landPace(f) - lead`, where `lead` is the time saved, about 0.95 s at 1440 x 900. So every set
  after the first keeps its own rhythm exactly, just that much earlier. `lead` is never negative: a sky whose
  first set is already quick is left alone.
- The constellation names: their cap `LAND.END - 0.55` becomes `LAND.END - lead - 0.55`.
- `landFenceProbes` takes `lead`. Its clamps (58% and 82% of the draw, the 76% fallback) and the tail all move
  by the same `lead`. So the walks that stop at the fences, the fence glow, its name and the end keep the same
  timing relative to the sky.
- The header comment of section 7 says so.

What is drawn is unchanged. The settled last frame before and after differs in 0.02% of pixels: that is the
order in which finished links are batched into the cache, not a different line. The order, the fence stop, the
fence glow and the names are unchanged. Reduced motion still paints the final frame at once
(`landing-reduced-motion.png`).

A note on the brief's wording: there was no per-link duration to fix, because every link already took 0.55 s.
What Mani saw as slow was the start cadence: one constellation creeping alone for about 2 s at half the rate
the sky keeps afterwards. That is what changed.

## 2. One mark everywhere

### Colour

- `site/src/page.html`, tokens: `--brand: #7c8cff`. It is one value, the same in both themes (not
  `light-dark`), exactly the blue Mani picked. `--scoped` and `--sky-region` are untouched.
- `.brand-mark` takes `color: var(--brand)`. The three page-specific overrides are removed (`.land`, `.read`,
  `.ask-view .brand-mark` set `--sky-region`). So are the five inline `style="color:var(--scoped)"`: three in
  page.html (Ask, Connect, the app's phone bar) and two in app.js (the app nav in `renderNav` around line 1741,
  and `CREW_VIEW`). The brand svgs get `aria-hidden="true"`, since the word "Edgewise" beside them is the
  link's name.
- `.chat-empty-mark` (Ask's empty state), `.msg-who svg` (the speaker mark on Ask's and Compare's answers,
  including the "For you, the operator" line, whose muted override `.msg-who-op svg` is removed) and
  `.crawl-name svg` (the mark over EDGEWISE in How it works' intro, was #b9c1ff) all use `var(--brand)`.
- Checked in the browser: on every route at 1440 and 390, dark and light, every visible svg that uses `#i-mark`
  computes to rgb(124, 140, 255).

### Tab icon

- `site/tools/make_icons.py` (new, Pillow only) writes three files into `site/public/`, all from the
  `#i-mark` geometry:
  - `icon.svg`: the bare mark, viewBox cropped to a 22-unit square round the mark so it fills the 16 px.
  - `favicon.ico`: 16, 32 and 48, each drawn at its own size.
  - `apple-touch-icon.png`: 180 px, the mark on the night sky #04050b, full bleed. A phone rounds the corners
    itself and would fill transparency with black.
- `site/build.sh`: the star data URL is replaced by
  `favicon.ico` (sizes="32x32", so Chrome prefers the SVG), `icon.svg`, and `apple-touch-icon.png`.
  All three are served 200 with the right types by the local server. firebase.json needs no change.

### Why no backing, and the stroke unchanged

I rendered four variants in mock Chrome and Safari tabs, light and dark, at 1x and 2x: bare, bare with a
heavier stroke, on a dark rounded square, and on a dark square with a heavier stroke.

- A backing square has to leave padding, so the mark shrinks to about 11 px at 16 px. At 1x its hollow point
  closes up. The bare mark spans the full 16 px and reads clearly at both densities.
- A heavier stroke (2.5, radius 2.6) fills in the hollow point at 16 px 1x, and that hollow point is what
  makes the mark this mark. The original stroke of 2 keeps a visible hole at 1x and a crisp ring at 2x.
- Contrast of #7c8cff against tab colours: 3.7:1 on a dark Chrome tab, 2.98:1 on white. It reads in both
  (`favicon-tabs-1x.png`, `favicon-tabs-2x.png`), and with no box it matches the header mark exactly.

### Contrast, flagged and not changed

#7c8cff against each background the mark sits on:

| background | ratio |
|---|---|
| the night sky (#04050b), on the landing, How it works, Ask, Compare, Crew and Connect, in both themes | 6.84:1 |
| the dark board (#0b0e18) | 6.47:1 |
| the light board (#fbfaf6): the app's phone bar, in the light theme | 2.85:1 |
| the light frame (#e4dfd3): the app's side nav (#app/...), in the light theme | 2.24:1 |

The last two are below the 3:1 that WCAG asks of meaningful graphics. A logo next to its own wordmark is
generally exempt, and in the screenshots it still reads clearly (`mark-on-each-background.png`). But it is
visibly lighter on the light app pages. This only affects the #app/... screens in the light theme. Every page
a judge lands on first is on the night sky. I left the colour as Mani chose it.

## Checks

- Every route at 1440 x 900 and 390 x 844, dark and light: #home, #how, #ask, #ask/compare, #crew,
  #settings, #app, #app/who. Result: 0 console errors, 0 page errors, 0 failed requests, 0 px sideways
  scroll. I looked at every screenshot (`routes-1440-dark-light.png`, `routes-390-dark-light.png`).
- An Ask run played to the end shows the speaker marks in the brand blue (`after-ask-run-marks_1440_dark.png`).
  How it works' intro shows the mark over the name (checked at 5.6 s in).
- Landing in real time, sampled about every 35 ms from load: the loop runs, with no errors.
- Tests: nothing under tests/ reads site/. The only site mentions are the runner's allowed origin in
  test_runner_config.py and test_runner_app.py, which are not about the page. So no test applies. The build's
  own `node --check` passes.
- No push, no deploy, no firebase or cloud command. The committed index.html was built with the normal
  `sh build.sh` (the demo download check answered 200), so it matches what a deploy would build.

## Shots (scratchpad/logo/out/)

- `landing-first-3s-before-vs-after.png`: 0.6 to 2.7 s, both rows
- `landing-before-every-0.3s.png`, `landing-after-every-0.3s.png`: the whole draw
- `sets-before.png`, `sets-after.png`: each constellation cropped from its first link (g2 is the first set)
- `landing-after-final_1440_dark.png`, `landing-reduced-motion.png`
- `favicon-tabs-1x.png`, `favicon-tabs-2x.png`: icon.svg and favicon.ico at 16 and 32 px in light and dark
  tabs, plus the apple-touch-icon
- `mark-on-each-background.png`, `routes-1440-dark-light.png`, `routes-390-dark-light.png`,
  `after-ask-run-marks_1440_dark.png`

# Connect: the page stays still, only the card moves

Commit `e76a13b`, "Connect: the page stays still and only the card moves".

## What was wrong

Connect (#settings) was driven by the window's scroll. The deck was a tall block, and the scroll position
picked the card. So every wheel tick moved the whole page:

- The header slid off the top, and the title and step menu shifted 32 px.
- A fast wheel ran straight through all six cards.
- Cards changed with a cross-fade, so two cards' text showed on top of each other (Mani's g175).

Recorded with `page.mouse.wheel` at 1440 dark, a frame every 100 ms. Across 76 frames, scrollY took 37
different values, and the header and title band changed in 73 of them.

## What it is now

**The view is exactly one screen.**

- The site header, the step menu, the title and its two lines, and the sky never move. The document does
  not scroll at all (`html` overflow is hidden while Connect shows).
- The deck takes the room left under the title.
- The old sticky-stage machinery is gone (cnMeasure, cnUpdate, cnGo, the tall `.cn-scroll`).

**A change is one strip.** The card in view rises out at the top while the next rises in one gap behind it,
so their text can never overlap. Going back runs the other way. Both cards travel the same distance with
the page's `--ease`, over 460 to 780 ms depending on height. The deck's top and bottom edges fade over
24 px, so a card melts into the sky instead of being cut. At rest nothing sits in that fade.

**One gesture moves one card.**

- Wheel and trackpad: a gesture is a run of wheel events with no pause over 200 ms. It moves a card after
  50 px of travel and is then spent, so momentum and fast spins move exactly one card. A clear new push
  during fading momentum (2.5 times the last three deltas, after the slide ends) counts as a new gesture.
- Touch: the card follows the finger at half speed. 48 px, or a quick flick, moves it; less settles back.
- Keys: the arrows, Page Up and Down, Space and Shift+Space, Home and End. Keys are not taken from the agent
  select or inputs, and Space still presses buttons.
- Step menu clicks slide straight to the chosen card. `#settings/<card>` opens on it with no slide.
- Tab into a hidden card's control brings that card in.
- A re-render (for example `#settings` to `#settings/`) keeps the card in view. A new visit starts at Try.
- Reduced motion: every change is instant, with no animation (checked: 0 running animations).

**First and last card (point 4).** Nothing sits below the deck: the page has no footer and the store card
is the end. So nothing needs to stay reachable past it. A gesture past either end gives a 14 px nudge
toward the gesture that settles back, like an iOS overscroll. Touch gets a held-back drag.

**Tall cards and phones (point 5).**

- A card taller than the deck scrolls inside itself first. A soft fade shows on the side where more is
  hidden. The gesture that scrolled the card never also changes it, so the next card comes with the next
  gesture at the card's foot.
- A card coming back from above returns at its foot.
- Up to 16 px of overflow counts as fitting: that is only the card's own padding, so no extra gesture is
  needed for it. At 1440 x 900, Agents and grants was 4 px over.
- Under 900 px wide, the step menu is one row that scrolls sideways edge to edge. It keeps the current
  card's name centred, instead of wrapping into four rows.
- Deck heights: 323 px at 375 x 667, about 500 px at 390 x 844, 182 px at 844 x 390.
- Below 560 px tall, the two intro lines hide so the deck keeps the room.

**Light theme (point 6).** Connect was already on the night sky in both themes, and the site is now dark
only (below). A visitor whose system is set to light gets identical frames.

## Checks

| Recording (frames every 100 ms) | Header and title | Menu, same card | scrollY | Cards |
|---|---|---|---|---|
| before, 1440 fast wheel | changed in 73 of 76 | changed in 14 | 37 values | ran through all 6 and back |
| 1440 fast wheel, 40 ticks at 60 ms then 20 up | 0 | 0 | 0 only | try > run > try |
| 1440 slow wheel, 8 ticks down, 3 up | 0 | 0 | 0 only | through all 6, nudges at the end, back |
| 1440 trackpad momentum, 7 gestures | 0 | 0 | 0 only | one card per gesture; tall cards scroll first |
| 390 touch, 14 swipes up, 4 down | 0 | 0 | 0 only | same, with in-card scrolling |
| 390 wheel, light system | 0 | 0 | 0 only | same |

Notes on the table:

- "Header and title" is pixel-identical against the first frame, menu excluded.
- "Menu, same card" compares the menu against a settled frame of the same card, leaving out the 400 ms its
  highlight takes to move.
- Every other route still shows 0 errors.

Shots, in scratchpad/logo/out/:

- `connect-before-1440-wheel.png`, `connect-before-390.png`
- `connect-after-1440-wheel-slide.png`, `connect-after-1440-wheel-agents-store.png`,
  `connect-after-1440-menu-jump-mid.png`, `connect-after-1440-run.png`
- `connect-after-390.png`, `connect-after-390-touch.png`
- `connect-after-375x667.png`, `connect-after-844x390.png`, `connect-after-1280x720-tall-card.png`

# Dark only

Mani: "we will only have dark mode". The site renders dark whatever the visitor's system says.

- `:root` is `color-scheme: dark`. Every `light-dark(light, dark)` token became its dark value (25 of them),
  so the light values are gone from the source.
- Removed:
  - `:root[data-theme=light|dark]`
  - the `prefers-color-scheme` listener in the script
  - `data-theme` in the root observer (the observer stays for zoom and style changes; `themeListeners` is
    now `redrawListeners`)
  - the per-view `color-scheme: dark` lines (landing, How, crawl, Ask map, Ask, Connect), which now do nothing
  - the "in both themes" comments
- There was no theme toggle and no stored theme key in the site.
- Nothing light-only was left in place: no light-only rule existed outside the tokens.
- The dark values are unchanged, so every page that was dark before looks exactly as it did.

**#app pages.** They now always use the dark board. I looked at all eleven at 1440 and 390. One real flaw,
not caused by the theme: on Ledger, "What the ledger holds" used the store's 4-column `.facts` grid, so
MAY_USE_TOOL, MAY_READ_DATA and SUPERVISES ran into their counts. It now uses its own two-column list
(`.holds`), checked at 1440 and 390. Shots: `dark-app_1440_a.png`, `dark-app_1440_b.png`, `dark-app_390.png`,
`dark-ledger-holds-before.png`, `dark-ledger-holds-fixed.png`.

**Brand mark contrast.** The earlier flag goes away. #7c8cff against every dark surface: sky 6.84:1,
frame 6.80:1, sunk 6.63:1, board 6.47:1, raised 6.03:1. All are above 4.5:1.

**Checks.**

- Every route (#home, #how, #ask, #ask/compare, #crew, #settings, #settings/store, #app and all ten app
  screens) at 1440 x 900 and 390 x 844, once with the system set to light and once set to dark: 36 of 36
  pass.
- In each pair the light and dark screenshots differ by 0 pixels. The computed scheme is dark in both, and
  the body is #05060b.
- 0 console errors, 0 page errors, 0 failed requests, 0 sideways scroll.
