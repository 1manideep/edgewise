import type { EdgeTriple } from "../lib/api";
import { withBase } from "../lib/base";
import { keyOf, labelOf } from "../lib/format";
import { graphHref } from "../lib/router";
import { LabelIcon } from "./ui";

// An answer's why path as a left-to-right chain: node, labeled edge, node. Nodes come in path order;
// two neighbors in the list are joined when one of the answer's edges links them. A node reached only
// by search stands alone, so the chain breaks there.

interface Props {
  nodes: { id: string; title: string }[];
  edges: EdgeTriple[];
  walkId: string;
  agent: string;
}

function titleRest(id: string, title: string): string {
  const key = keyOf(id);
  return title.startsWith(key) ? title.slice(key.length).trim() : title;
}

export default function PathChain({ nodes, edges, walkId, agent }: Props) {
  if (!nodes.length) return <p className="muted">This answer cites no nodes.</p>;
  const used = new Set<number>();
  const joins = nodes.map((n, i) => {
    if (i === 0) return null;
    const prev = nodes[i - 1];
    if (!prev) return null;
    const idx = edges.findIndex(
      ([a, , b], j) => !used.has(j) && ((a === prev.id && b === n.id) || (a === n.id && b === prev.id)),
    );
    if (idx < 0) return null;
    used.add(idx);
    const e = edges[idx] as EdgeTriple;
    return { type: e[1], forward: e[0] === prev.id };
  });
  const extra = edges.filter((_, j) => !used.has(j));

  return (
    <div className="path-chain-wrap">
      <ol className="path-chain" aria-label="Why path, in order">
        {nodes.map((n, i) => {
          const join = joins[i];
          const label = labelOf(n.id);
          return (
            <li key={`${n.id}-${i}`} className="path-step">
              {i > 0 &&
                (join ? (
                  <span className={`path-edge ${join.forward ? "fwd" : "back"}`}>
                    <span className="sr-only">
                      {join.forward ? `${keyOf(nodes[i - 1]?.id ?? "")} ${join.type} ${keyOf(n.id)}` : `${keyOf(n.id)} ${join.type} ${keyOf(nodes[i - 1]?.id ?? "")}`}
                    </span>
                    <span aria-hidden="true" className="path-edge-line">
                      {!join.forward && <span className="arrow">{"◀"}</span>}
                      <span className="path-edge-type">{join.type}</span>
                      {join.forward && <span className="arrow">{"▶"}</span>}
                    </span>
                  </span>
                ) : (
                  <span className="path-gap" title="Not joined by a walked edge: found by search">
                    <span className="sr-only">Not joined by a walked edge. Found by search.</span>
                  </span>
                ))}
              <a
                className="path-node"
                href={withBase(graphHref({ view: agent, walk: walkId, node: n.id }))}
                title={`${n.title} (show on the graph)`}
              >
                <LabelIcon label={label} size={12} />
                <span className="path-node-key">{keyOf(n.id)}</span>
                <span className="path-node-title">{titleRest(n.id, n.title)}</span>
              </a>
            </li>
          );
        })}
      </ol>
      {extra.length > 0 && (
        <p className="muted small">
          Also joined:{" "}
          {extra.map(([a, t, b], i) => (
            <span key={`${a}${t}${b}`} className="mono">
              {i > 0 && ", "}
              {keyOf(a)} {t} {keyOf(b)}
            </span>
          ))}
        </p>
      )}
    </div>
  );
}
