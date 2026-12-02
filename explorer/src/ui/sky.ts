// The sky slot: the one place on the page that draws the store and the walk across it.
//
// Anything that implements MountSky can fill it. The page draws the night sky (./night.tsx, the
// night-sky package from ui/packages/night-sky) once the engine is ready, loaded on its own so the walk
// never waits for it. The ledger below is the fallback: one row per label, one mark per node, for a
// browser without WebGL 2 or a sky that did not load.

import type { Edge } from "../engine/provenance.ts";
import type { ViewEdge, ViewNode } from "../engine/region.ts";
import { h, plural, replace } from "./dom.ts";

export interface SkyScene {
  /** Every node and edge in the store, each marked in or out of the agent's scope. */
  nodes: readonly ViewNode[];
  edges: readonly ViewEdge[];
  /** Nodes the current session has been shown. */
  seen: ReadonlySet<string>;
  /** Edges the current session has walked, in the relationship's own direction. */
  walked: readonly Edge[];
  /** The why path of the latest answer: its nodes in path order, and the edges that join them. */
  path: { nodes: readonly string[]; edges: readonly Edge[] } | null;
  /** The node the person picked, if any. */
  selected: string | null;
  /** The walk as a sky draws it, call by call. A sky that draws only what is revealed can ignore it. */
  walk?: SceneWalk | null;
  /** Nodes that just came into view, to make them pulse once. A new seq is a new pulse. */
  flash?: { ids: readonly string[]; seq: number } | null;
  /** Room the page's own panels take over the sky, in CSS pixels, kept clear when the sky frames itself. */
  insets?: { top: number; right: number; bottom: number; left: number };
}

/** A walk to draw. The same id means the same walk: a sky keeps drawing it and never starts it over. */
export interface SceneWalk {
  id: string;
  /** One step per call, in order: the nodes it showed and the edges it walked for the first time. */
  steps: readonly { stars: readonly string[]; edges: readonly Edge[] }[];
  /** When each step lands, in milliseconds after the sky gets the walk. Null draws it all at once. */
  times: readonly number[] | null;
  /** The edges the answer rests on, lit last. */
  path: readonly Edge[];
}

export interface SkyEvents {
  /** The person picked a node, or picked nothing (null) to clear the pick. */
  select(nodeId: string | null): void;
}

export interface Sky {
  update(scene: SkyScene): void;
  destroy(): void;
}

export type MountSky = (host: HTMLElement, scene: SkyScene, events: SkyEvents) => Sky;

/** The default sky: a ledger of marks, lit for what the agent can see, ringed for what it has seen. */
export const mountSky: MountSky = (host, first, events) => {
  const root = h("div", { class: "ledger", role: "group", "aria-label": "Every node in the store, by label" });
  host.append(root);

  const draw = (scene: SkyScene): void => {
    const onPath = new Set(scene.path?.nodes ?? []);
    const byLabel = new Map<string, ViewNode[]>();
    for (const n of scene.nodes) byLabel.set(n.label, [...(byLabel.get(n.label) ?? []), n]);
    const rows = [...byLabel.entries()].sort(([a], [b]) => (a < b ? -1 : 1));
    replace(
      root,
      rows.map(([label, nodes]) => {
        const visible = nodes.filter((n) => n.in_scope).length;
        const seen = nodes.filter((n) => scene.seen.has(n.id)).length;
        return h(
          "div",
          { class: `ledger-row${visible ? "" : " is-out"}` },
          h(
            "div",
            { class: "ledger-label" },
            h("span", { class: "mono" }, label),
            h("span", { class: "ledger-count" }, visible ? (seen ? `${seen} seen of ${visible}` : plural(visible, "node")) : "out of scope"),
          ),
          h(
            "div",
            { class: "ledger-marks" },
            nodes.map((n) => {
              const state = [
                "mark",
                n.in_scope ? "is-in" : "is-out",
                scene.seen.has(n.id) ? "is-seen" : "",
                onPath.has(n.id) ? "is-path" : "",
                scene.selected === n.id ? "is-selected" : "",
              ].join(" ");
              const name = n.in_scope ? n.title : `${n.id} (outside the scope)`;
              return h("button", {
                type: "button",
                class: state.trim(),
                title: name,
                "aria-label": name,
                "aria-pressed": scene.selected === n.id ? "true" : "false",
                onclick: () => events.select(n.id),
              });
            }),
          ),
        );
      }),
    );
  };

  draw(first);
  return { update: draw, destroy: () => root.remove() };
};

/** Whether this browser can draw the night sky. Checked before loading it, so the ledger shows at once without. */
export function canDrawNightSky(): boolean {
  try {
    const gl = document.createElement("canvas").getContext("webgl2");
    gl?.getExtension("WEBGL_lose_context")?.loseContext();
    return Boolean(gl);
  } catch {
    return false;
  }
}
