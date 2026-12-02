# sky-panels

Panels that sit beside a graph drawn as a sky ([night-sky](../night-sky)), for least-privilege access:
who can see a node and by what path, why a region leaves it out, and one dropdown to choose which
regions the sky shows.

React 19, no dependencies, and **no styles of its own**: every element has a `sp-` class and the
components take a `look` prop, written to `data-look`, so the page decides how each panel looks.

```tsx
import { AccessList, RegionPicker, RoutePath } from "@manideep/sky-panels";

<AccessList rows={rows} viewer="owner" onPick={(id) => select(id)} />
```

## The rule it keeps

- `viewer="owner"` lists every region: the ones that see the node, with the path from their start,
  then the others, each with one line naming the rule that keeps the node out (`line`, with the full
  sentence in `detail`).
- `viewer="agent"` lists only regions that see the node. A node an agent cannot see does not exist for
  it, so it never gets a row that does not see, and never a why-not: `visibleRows` drops them and strips
  `line`, `detail` and `rule` from what is left. Your server should not send them either.

## Components

| Component | What it shows |
| --- | --- |
| `AccessList` | Who can see a node and why; for the owner, why not. Props: `rows`, `viewer`, `paths`, `renderNode`, `onPick`, `look`, `title`. |
| `RoutePath` | A path as an ordered list of nodes and the links between them, each link with `data-way="out"` or `"in"`. |
| `RegionPicker` | One `<select>`: all regions, one, or none. `value` is `""` for all, an id, or `null` for none. |

Pure helpers, tested on their own: `visibleRows`, `routeSteps`, `routeText` (the path as the owner's
command line prints it), `seenBy`, `joinNames`.

## Demo and tests

```sh
npm run demo   # http://localhost:8903
npm test
```

Apache-2.0. By Manideep Pendyala.
