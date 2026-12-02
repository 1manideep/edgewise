# night-sky

A graph drawn as a night sky, the way it looks to the eye on a dark night: near black, with sharp
points of light, most of them barely there and a few bright. Nodes are stars in that sky, with real
colour temperatures, and links are faint star-chart lines. A walk through the graph draws itself as a
constellation, step by step, at the pace it really happened.

React 19 and WebGL 2. One dependency, `d3-force`, for the layout.

```tsx
import { NightSky } from "@manideep/night-sky";

<NightSky
  style={{ width: "100%", height: 600 }}
  stars={[{ id: "a", kind: "project", name: "Lumen" }, { id: "b", kind: "task", designation: "T-12" }]}
  links={[{ id: "ab", from: "b", to: "a", kind: "in" }]}
  kinds={{
    project: { kelvin: 9800, lettering: "constellation", base: 0.8 },
    task: { kelvin: 6400, lettering: "designation", symbol: "circle" },
  }}
  linkKinds={{ in: { alpha: 0.12 } }}
  onSelect={(id) => console.log(id)}
/>;
```

The wrapper needs a real size: give it one through `style` or `className`.

## What it draws

- **The sky.** A flat near black, `SKY_RGB` (rgb 5, 6, 11), with nothing painted on it: no Milky Way, no haze, no glow. Use `SKY_RGB` for the page behind the sky so the two meet without a seam.
- **Field stars.** The stars that are not part of the graph, a few thousand in a laptop window. Their brightness follows real star counts (`FIELD_LAW`): about three times as many stars for each magnitude fainter, so most are barely there, a few dozen in a view are clearly seen and a handful are bright. They are spread at random with soft richer and poorer stretches and loose clumps of faint stars, in pale natural colours from blue white to orange. Each sits at its own depth and drifts a little behind the graph as you pan. The field is made cell by cell from the seed, so a bigger window shows more of the same sky and nothing already in view moves.
- **Stars.** Every star, field or graph, has the same light: a narrow Gaussian core and a faint, tight wing. Faint stars are sharp points; brighter ones spread a little wider and clip to white in the middle, so the brightest are small discs with a coloured rim, as in a photograph. There are no halos and no spikes. Brightness follows a magnitude scale on how connected a star is, forty times from the least to the best connected, and colour follows its kind's temperature. Where stars crowd closer than about 26 px on screen, as on a phone, they are drawn smaller. A few stars twinkle very slowly, a swell every several seconds, and none do under reduced motion.
- **Lines.** Thin, faint hairlines that stop short of each star, as on a star chart. Their dash and weight come from the link kind. Past about 500 links they fade, so a large graph reads as a chart instead of a net. Selected, hovered and walked lines are brighter, and the answer's path a little warmer.
- **Lettering.** Quiet and small, the way a star atlas does it:
  - constellation names in spaced italic capitals under their hub
  - designations in small mono, placed brightest first and never overlapping
  - chart symbols around stars once you zoom in, so colour is never the only signal

## Walks

```ts
walk={{
  id: "run-41",
  speed: 2,
  steps: [{ at: 0, stars: ["a"], links: [] }, { at: 1800, stars: [], links: ["ab"] }],
  path: ["ab"],
}}
```

- **Timing.** Each step plays at its real gap divided by `speed`. Gaps shorter than 0.65 s are stretched, and gaps longer than 2.6 s are cut.
- **Drawing.** Each line is drawn from the star that is already lit, its tip a little brighter, like a pen. Each line gets its kind's name in small mono when it lands.
- **The answer's path.** When the walk ends, the `path` links turn a faint warm white, slightly brighter than the rest, in the order they were drawn.
- **Replay.** Changing `id` replays the walk. `drawn: true` shows it finished, and reduced motion always does that.

The timeline is a pure function, `planWalk`, and is tested on its own.

## Showing part of a sky

Compute the layout once from the whole graph and pass it as `layout`. Then pass only the stars that should be seen. Stars stay where they were, so a part of the sky sits where it does in the whole. The sky has no trace of anything left out:

- no dimmed star
- no line to a hidden star
- no gap where a hidden star would be: the field stars do not depend on the graph

The view fits what is drawn. `revealFrom` makes the stars rise outward from one star, and a lower `skyGain` lets them rise out of the dark.

## Region geometry

Pure helpers for showing whose part of the sky is whose, with no glow. They are not drawn by
`NightSky` yet; how a region looks is still to be chosen.

- `regionOutline(xy, count, inside, options)`: the border of a set of stars, as closed lines in layout
  units. It bounds every point nearer to one of the set's stars than to any other star and no further
  than `reach` from one, so every star of the set is inside and every other star outside, however the
  stars are mixed (two stars closer than a grid cell get a small ring of their own to keep that true).
- `insideOutlines(lines, x, y)`: whether a point is inside, by the even-odd rule.
- `tint(rgb, hues, amount)`: a star's colour moved toward its regions' hues at the same lightness.
- `typicalSpacing(xy, count)`: the median distance from a star to its nearest neighbour.

## Determinism

`computeLayout` sorts its input, seeds the simulation and its jitter, and runs a fixed number of ticks. The same graph and seed give the same sky on every load, in any input order. Results are cached in memory and in `localStorage` (`storageKey`, or `null` to skip). The field stars and each star's twinkle are seeded too.

## The layout runs in a Web Worker

The sky never holds up the page. When it needs a layout it does not have, it opens with its field stars and works the layout out in a Web Worker; the stars rise when it lands. The field stars are made in the same worker. The worker runs the same code as `computeLayout`, so it gives the same positions, number for number (the tests check this against the layout from before the worker, at 285 and 4,000 stars).

To lay out a graph yourself, for example once from the whole graph before showing part of it:

```ts
import { cachedLayout, layoutInWorker } from "@manideep/night-sky";

const known = cachedLayout(stars, links, { seed: 11, storageKey: "my:sky" }); // null if never laid out
const layout = known ?? (await layoutInWorker(stars, links, { seed: 11, storageKey: "my:sky" }));
```

`computeLayout` is still there and does the same on the page's thread. Where no worker can start, `layoutInWorker` and the field fall back to the page. A custom `linkLength` (a function, which cannot cross to a worker) is laid out on the page too.

The worker is created with `new Worker(new URL("./sky.worker.js", import.meta.url), { type: "module" })`, which Vite, webpack 5, Rollup and esbuild bundle without any setup.

Shader programs compile in parallel where the browser offers `KHR_parallel_shader_compile`: the sky asks once a frame whether they are ready instead of waiting for them, and its opening starts when they are.

## Props

| Prop | What it does |
| --- | --- |
| `stars`, `links` | The graph. Links whose ends are not both in `stars` are not drawn. |
| `kinds`, `linkKinds` | How each kind looks: `kelvin` or `color`, `saturation`, `base` and `gain` brightness, `lettering`, `symbol`, `twinkle`; `dash`, `width`, `alpha`. |
| `layout`, `layoutOptions`, `seed` | Positions, or options for the built-in layout. |
| `selected`, `onSelect`, `onHover`, `renderTooltip` | Selection and hover. Click a star or a line; Escape clears. |
| `walk`, `onWalkProgress`, `frameWalk` | A walk to draw, its progress, and whether the view moves to it when it starts (on by default). |
| `walkInk` | How the walk is inked: `walked`, `path` and `label`, each `[rgb, alpha]`, and `width`, `pathWidth`. Leave out for the sky's own pale blue lines and gold path. |
| `onView` | Called with `{ k, tx, ty, w, h, dpr }` whenever pan, zoom or a resize changes the view, at most once a frame. A layout point `(x, y)` is drawn at `(x·k + tx, y·k + ty)`: what your own overlays need to follow the stars. |
| `revealFrom`, `skyGain` | The opening's origin and the field stars' brightness. |
| `insets` | Space covered by your own panels, kept clear when fitting. |
| `reducedMotion` | Forces the still sky. `prefers-reduced-motion` is respected anyway. |
| `fonts`, `label`, `description` | Lettering fonts and the accessible name and summary. |

The ref gives `zoomBy`, `fit`, `focus`, `frame`, `flash` (a pulse for live events), `replay`, `stats` and `toScreen(id)` (where a star is drawn now, in CSS pixels, or null).

`regions`, `milkyWay` and a kind's `spikes` are still accepted, so older code keeps compiling, but they draw nothing: the sky has no nebulae, no band and no spikes.

The keyboard works too: arrows pan, `+` and `-` zoom, `0` fits and Escape clears the selection.

## Speed

On an Apple M2 (ANGLE on Metal) in Chromium, with 4,000 stars and 15,000 links, and the camera moving the whole time:

- **60 fps** with vsync, never lower.
- About **575 fps** with vsync off. The CPU spends about 1.3 ms on a frame.
- The layout of 4,000 stars takes about 2 s, once, in the worker. After that it is cached.
- **No long task** (over 50 ms) on the page's thread while a sky of 285 or 4,000 stars opens, cold. Before the worker, the layout held the thread for 295 ms and 1,925 ms.
- When nothing moves but the twinkle, the sky drops to 30 fps to save power.

Run `npm run demo` and open `http://localhost:8762/?n=4000&links=15000&bench=1` to measure it yourself. The result is left on `window.__nightSky`. From `ui/`, `node packages/night-sky/scripts/longtasks.mjs --n 285,4000` builds the demo, opens it cold in headless Chromium and prints every long task on the page's thread.

## Develop

```sh
npm run demo       # a made-up graph of 900 stars; ?n= and ?links= for more
npm test           # walk timing, layout determinism, the worker, the part-of-a-sky rule, colour
npm run typecheck
npm run build      # dist/ with types, for publishing
```

## License

Apache-2.0. See LICENSE.
