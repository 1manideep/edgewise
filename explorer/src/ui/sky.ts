// The sky slot: the one place on the page that draws the store and the walk across it.
//
// Anything that implements MountSky can fill it. The default below draws a plain ledger: one row per
// label, one mark per node. The night-sky component (ui/packages/night-sky) is meant to replace it by
// exporting a function of the same type; main.ts imports the mount from this file and nothing else.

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
}

export interface SkyEvents {
  select(nodeId: string): void;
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
