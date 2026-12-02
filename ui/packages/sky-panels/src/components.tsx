// The panels, as plain semantic HTML with class names and data attributes and no styles of their own:
// how each looks is the page's choice, through `className`, the `look` prop and its CSS.

import { useId, type ReactNode } from "react";
import { routeSteps, seenBy, visibleRows, type AccessRow, type Route, type Viewer } from "./access.ts";

/** A free name for a visual treatment, written to `data-look` for the page's CSS to pick up. */
export type Look = string;

export interface RoutePathProps {
  route: Route;
  /** How a node is shown. Defaults to its id. */
  renderNode?: (id: string) => ReactNode;
  onPick?: (id: string) => void;
  look?: Look;
  className?: string;
}

/** A path as an ordered list: each node, and the link that leads to the next, with its direction. */
export function RoutePath({ route, renderNode, onPick, look, className }: RoutePathProps) {
  const steps = routeSteps(route);
  const node = (id: string) => {
    const body = renderNode ? renderNode(id) : id;
    return onPick ? (
      <button type="button" className="sp-node" onClick={() => onPick(id)}>
        {body}
      </button>
    ) : (
      <span className="sp-node">{body}</span>
    );
  };
  if (!route.nodes.length) return null;
  return (
    <ol className={["sp-route", className].filter(Boolean).join(" ")} data-look={look}>
      <li className="sp-step" data-start="">
        {node(route.nodes[0]!)}
      </li>
      {steps.map((s, i) => (
        <li key={`${i}:${s.to}`} className="sp-step">
          <span className="sp-link" data-way={s.way} aria-label={`${s.type}, ${s.way === "out" ? "outward" : "inward"}`}>
            {s.type}
          </span>
          {node(s.to)}
        </li>
      ))}
    </ol>
  );
}

export interface AccessListProps {
  rows: readonly AccessRow[];
  /** "owner" lists every region with why-not; "agent" lists only its own region, and only if it sees the node. */
  viewer: Viewer;
  /** Show the path each seeing region reaches the node by. Defaults to true. */
  paths?: boolean;
  renderNode?: (id: string) => ReactNode;
  onPick?: (id: string) => void;
  look?: Look;
  className?: string;
  /** The list's heading. Defaults to "Who can see this" for the owner and "Why you can see this" for an agent. */
  title?: ReactNode;
}

/** Who can see a node and why, and for the owner, why not. */
export function AccessList({ rows, viewer, paths = true, renderNode, onPick, look, className, title }: AccessListProps) {
  const id = useId();
  const shown = visibleRows(rows, viewer);
  if (!shown.length) return null;
  return (
    <section className={["sp-access", className].filter(Boolean).join(" ")} data-look={look} data-viewer={viewer} aria-labelledby={id}>
      <h3 id={id} className="sp-title">
        {title ?? (viewer === "owner" ? "Who can see this" : "Why you can see this")}
      </h3>
      {viewer === "owner" && <p className="sp-summary">Seen by {seenBy(shown)}.</p>}
      <ul className="sp-rows">
        {shown.map((r) => (
          <li key={r.region} className="sp-row" data-sees={r.sees ? "" : undefined} data-rule={r.rule ?? undefined}>
            <span className="sp-who">{r.holders.length ? r.holders.map((h) => h.name).join(", ") : r.scope}</span>
            {r.sees ? (
              <>
                {typeof r.depth === "number" && (
                  <span className="sp-depth">
                    {r.depth} {r.depth === 1 ? "step" : "steps"} from its start
                  </span>
                )}
                {paths && r.path && <RoutePath route={r.path} renderNode={renderNode} onPick={onPick} />}
              </>
            ) : (
              <span className="sp-why-not" title={r.detail ?? undefined}>
                {r.line}
              </span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

export interface RegionOption {
  id: string;
  /** What the option says, e.g. the agent's name. */
  name: string;
  /** How many nodes the region holds, shown after the name when given. */
  count?: number;
}

export interface RegionPickerProps {
  regions: readonly RegionOption[];
  /** The chosen region id, "" for all of them, or null for none. */
  value: string | null;
  onChange: (value: string | null) => void;
  label?: string;
  look?: Look;
  className?: string;
}

/** One dropdown to choose which regions the sky shows: all, one, or none. */
export function RegionPicker({ regions, value, onChange, label = "Regions", look, className }: RegionPickerProps) {
  const id = useId();
  return (
    <span className={["sp-regions", className].filter(Boolean).join(" ")} data-look={look}>
      <label htmlFor={id} className="sp-label">
        {label}
      </label>
      <select
        id={id}
        className="sp-select"
        value={value === null ? "none" : value === "" ? "all" : `r:${value}`}
        onChange={(e) => {
          const v = e.target.value;
          onChange(v === "none" ? null : v === "all" ? "" : v.slice(2));
        }}
      >
        <option value="all">All</option>
        {regions.map((r) => (
          <option key={r.id} value={`r:${r.id}`}>
            {r.count === undefined ? r.name : `${r.name} (${r.count})`}
          </option>
        ))}
        <option value="none">None</option>
      </select>
    </span>
  );
}
