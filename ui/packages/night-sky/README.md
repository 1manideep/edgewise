# night-sky

A graph drawn as a night sky. Nodes are stars with real colour temperatures, links are constellation
lines, and the sky behind them has depth, airglow and a Milky Way with dust lanes. A walk through the
graph draws itself as a constellation, step by step, at the pace it really happened.

React 19 and WebGL 2. One dependency, `d3-force`, for the layout.

```tsx
import { NightSky } from "@manideep/night-sky";

<NightSky
  style={{ width: "100%", height: 600 }}
  stars={[{ id: "a", kind: "project", name: "Lumen" }, { id: "b", kind: "task", designation: "T-12" }]}
  links={[{ id: "ab", from: "b", to: "a", kind: "in" }]}
  kinds={{
    project: { kelvin: 9800, spikes: true, lettering: "constellation", base: 0.8 },
    task: { kelvin: 6400, lettering: "designation", symbol: "circle" },
  }}
  linkKinds={{ in: { alpha: 0.2 } }}
  onSelect={(id) => console.log(id)}
/>;
```

The wrapper needs a real size: give it one through `style` or `className`.

## What it draws

- **The sky.** It is painted once per size by a noise shader. It has a deep blue zenith and a lighter, slightly green horizon. The Milky Way runs across it with star clouds, a warm core and cool arms, dark dust lanes, a ragged rift, faint pink hydrogen, and grain made of unresolved stars. The sky drifts a little behind the stars as you pan.
- **Field stars.** Between 3,000 and 30,000 faint points that are not part of the graph. They crowd into the band and come out brightest first as the sky opens.
- **Stars.** Each star has a Gaussian core and a Moffat halo, like a real point spread. Bright kinds also get diffraction spikes. Where stars crowd closer than about 26 px on screen, as on a phone, they are drawn smaller so they stay points. Brightness follows how connected a star is, and colour follows its kind's temperature. Stars twinkle gently, and each one always twinkles the same way.
- **Lines.** Lines are anti-aliased hairlines that stop short of each star. Their dash and weight come from the link kind. Past about 500 links they fade, so a large graph reads as a chart instead of a net.
- **Lettering.** Lettering is drawn the way a star atlas does it:
  - constellation names in spaced italic capitals under their hub, over their own stars as on a printed chart
  - designations in small mono, placed brightest first and never overlapping
  - chart symbols around stars once you zoom in, so colour is never the only signal
- **Regions.** `regions` draws soft nebulae in an owner's colour around the stars they hold. The glow is summed at half size and shaped by noise fixed to the sky, so it frays at the edges.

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
- **Drawing.** Each line is drawn from the star that is already lit, and its tip glows like a pen of light. Each line gets its kind's name in small mono when it lands.
- **The answer's path.** When the walk ends, the `path` links light up warm and bright, in the order they were drawn.
- **Replay.** Changing `id` replays the walk. `drawn: true` shows it finished, and reduced motion always does that.

The timeline is a pure function, `planWalk`, and is tested on its own.

## Showing part of a sky

Compute the layout once from the whole graph and pass it as `layout`. Then pass only the stars that should be seen. Stars stay where they were, so a part of the sky sits where it does in the whole. The sky has no trace of anything left out:

- no dimmed star
- no line to a hidden star
- no gap in a nebula where a hidden star would be

The view fits what is drawn. `revealFrom` makes the stars rise outward from one star, and a lower `skyGain` lets them rise out of the dark.

## Determinism

`computeLayout` sorts its input, seeds the simulation and its jitter, and runs a fixed number of ticks. The same graph and seed give the same sky on every load, in any input order. Results are cached in memory and in `localStorage` (`storageKey`, or `null` to skip). The painted sky, the field stars and each star's twinkle are seeded too.

## Props

| Prop | What it does |
| --- | --- |
| `stars`, `links` | The graph. Links whose ends are not both in `stars` are not drawn. |
| `kinds`, `linkKinds` | How each kind looks: `kelvin` or `color`, `base` and `gain` brightness, `spikes`, `lettering`, `symbol`, `twinkle`; `dash`, `width`, `alpha`. |
| `layout`, `layoutOptions`, `seed` | Positions, or options for the built-in layout. |
| `selected`, `onSelect`, `onHover`, `renderTooltip` | Selection and hover. Click a star or a line; Escape clears. |
| `regions` | Owners' nebulae. |
| `walk`, `onWalkProgress`, `frameWalk` | A walk to draw, its progress, and whether the view moves to it when it starts (on by default). |
| `revealFrom`, `skyGain`, `milkyWay` | The opening's origin, the far sky's brightness, and the band's strength. |
| `insets` | Space covered by your own panels, kept clear when fitting. |
| `reducedMotion` | Forces the still sky. `prefers-reduced-motion` is respected anyway. |
| `fonts`, `label`, `description` | Lettering fonts and the accessible name and summary. |

The ref gives `zoomBy`, `fit`, `focus`, `frame`, `flash` (a pulse for live events), `replay` and `stats`.

The keyboard works too: arrows pan, `+` and `-` zoom, `0` fits and Escape clears the selection.

## Speed

On an Apple M2 (ANGLE on Metal) in Chromium, with 4,000 stars, 15,000 links and 29,425 field stars, and the camera moving the whole time:

- **60 fps** with vsync, never lower.
- About **575 fps** with vsync off. The CPU spends about 1.3 ms on a frame.
- The layout of 4,000 stars takes about 2 s, once. After that it is cached.
- When nothing moves but the twinkle, the sky drops to 30 fps to save power.

Run `npm run demo` and open `http://localhost:8762/?n=4000&links=15000&bench=1` to measure it yourself. The result is left on `window.__nightSky`.

## Develop

```sh
npm run demo       # a made-up graph of 900 stars; ?n= and ?links= for more
npm test           # walk timing, layout determinism, the part-of-a-sky rule, colour
npm run typecheck
npm run build      # dist/ with types, for publishing
```

## License

Apache-2.0. See LICENSE.
