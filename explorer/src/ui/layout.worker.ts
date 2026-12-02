// Places the stars away from the page. The force layout for the whole store takes a few hundred
// milliseconds (more on a phone); here it runs while the page stays free for the walk.

import { computeLayout, type SkyLink, type SkyStar } from "@manideep/night-sky";

export interface LayoutRequest {
  stars: SkyStar[];
  links: SkyLink[];
  seed: number;
}

const scope = self as unknown as DedicatedWorkerGlobalScope;

scope.onmessage = (event: MessageEvent<LayoutRequest>) => {
  const { stars, links, seed } = event.data;
  // A worker has no localStorage, so the layout is computed on each visit, off the page's thread.
  scope.postMessage(computeLayout(stars, links, { seed, storageKey: null }));
};
