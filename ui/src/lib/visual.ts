// How labels and relationship types look. Color always comes with a second signal: each label has its
// own shape and size, and each relationship type its own line pattern.
//
// Six hues cannot all stay apart for every kind of color vision, so shape carries identity as well.
// The hues are muted and warm, so the graph reads as ink drawing, not a chart. Every one keeps at least
// 5.5:1 against the surface.

export type Shape = "hexagon" | "circle" | "diamond" | "triangle" | "square" | "ring";

export interface LabelStyle {
  color: string;
  shape: Shape;
  radius: number;
  plural: string;
}

export const LABEL_STYLES: Record<string, LabelStyle> = {
  Project: { color: "#9c8fff", shape: "hexagon", radius: 13, plural: "Projects" },
  Ticket: { color: "#d4b896", shape: "circle", radius: 4.6, plural: "Tickets" },
  Decision: { color: "#e8845a", shape: "diamond", radius: 6, plural: "Decisions" },
  Person: { color: "#c98bc2", shape: "triangle", radius: 7.5, plural: "People" },
  Doc: { color: "#7faf7f", shape: "square", radius: 5.4, plural: "Docs" },
  Commit: { color: "#8e8e96", shape: "ring", radius: 3.8, plural: "Commits" },
};

export const LABEL_ORDER = ["Project", "Ticket", "Decision", "Person", "Doc", "Commit"];

const FALLBACK: LabelStyle = { color: "#b5b1a8", shape: "circle", radius: 4.5, plural: "Other" };

export function labelStyle(label: string): LabelStyle {
  return LABEL_STYLES[label] ?? FALLBACK;
}

export interface EdgeStyle {
  dash: number[];
  width: number;
  alpha: number;
  arrow: boolean;
}

export const EDGE_STYLES: Record<string, EdgeStyle> = {
  IN_PROJECT: { dash: [], width: 0.6, alpha: 0.16, arrow: false },
  ASSIGNED_TO: { dash: [], width: 0.9, alpha: 0.3, arrow: false },
  REPORTED_BY: { dash: [1, 3], width: 1, alpha: 0.34, arrow: false },
  DECIDED_BY: { dash: [1, 2, 5, 2], width: 1, alpha: 0.4, arrow: false },
  BLOCKS: { dash: [], width: 1.7, alpha: 0.62, arrow: true },
  RELATES_TO: { dash: [5, 3], width: 1.1, alpha: 0.5, arrow: false },
  DUPLICATES: { dash: [8, 3, 2, 3], width: 1.1, alpha: 0.5, arrow: false },
  DECIDED_IN: { dash: [], width: 1.2, alpha: 0.5, arrow: true },
  REFERENCES: { dash: [2, 2], width: 1.1, alpha: 0.48, arrow: false },
  FIXES: { dash: [10, 3], width: 1.2, alpha: 0.5, arrow: true },
};

const EDGE_FALLBACK: EdgeStyle = { dash: [], width: 1, alpha: 0.3, arrow: false };

export function edgeStyle(type: string): EdgeStyle {
  return EDGE_STYLES[type] ?? EDGE_FALLBACK;
}

/** Trace a label's shape centered on (x, y) with radius r. The caller fills or strokes it. */
export function tracePath(ctx: CanvasRenderingContext2D | Path2D, shape: Shape, x: number, y: number, r: number): void {
  switch (shape) {
    case "circle":
    case "ring":
      ctx.moveTo(x + r, y);
      ctx.arc(x, y, r, 0, Math.PI * 2);
      break;
    case "square": {
      const s = r * 0.9;
      ctx.rect(x - s, y - s, s * 2, s * 2);
      break;
    }
    case "diamond":
      ctx.moveTo(x, y - r * 1.25);
      ctx.lineTo(x + r * 1.1, y);
      ctx.lineTo(x, y + r * 1.25);
      ctx.lineTo(x - r * 1.1, y);
      ctx.closePath();
      break;
    case "triangle":
      ctx.moveTo(x, y - r * 1.15);
      ctx.lineTo(x + r, y + r * 0.75);
      ctx.lineTo(x - r, y + r * 0.75);
      ctx.closePath();
      break;
    case "hexagon":
      for (let i = 0; i < 6; i++) {
        const a = (Math.PI / 3) * i + Math.PI / 6;
        const px = x + r * Math.cos(a);
        const py = y + r * Math.sin(a);
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
      break;
  }
}

/** SVG path data for the same shapes, for legends and chips. */
export function shapeSvgPath(shape: Shape, x: number, y: number, r: number): string {
  switch (shape) {
    case "circle":
    case "ring":
      return `M ${x + r} ${y} A ${r} ${r} 0 1 0 ${x - r} ${y} A ${r} ${r} 0 1 0 ${x + r} ${y} Z`;
    case "square": {
      const s = r * 0.9;
      return `M ${x - s} ${y - s} H ${x + s} V ${y + s} H ${x - s} Z`;
    }
    case "diamond":
      return `M ${x} ${y - r * 1.25} L ${x + r * 1.1} ${y} L ${x} ${y + r * 1.25} L ${x - r * 1.1} ${y} Z`;
    case "triangle":
      return `M ${x} ${y - r * 1.15} L ${x + r} ${y + r * 0.75} L ${x - r} ${y + r * 0.75} Z`;
    case "hexagon": {
      const pts: string[] = [];
      for (let i = 0; i < 6; i++) {
        const a = (Math.PI / 3) * i + Math.PI / 6;
        pts.push(`${(x + r * Math.cos(a)).toFixed(2)} ${(y + r * Math.sin(a)).toFixed(2)}`);
      }
      return `M ${pts.join(" L ")} Z`;
    }
  }
}

// Status colors, kept apart from the label hues. Each is always shown with an icon and a word.
export const STATUS = {
  good: "#8cc58c",
  warning: "#e2b65c",
  serious: "#eb9a6e",
  critical: "#f08a80",
  neutral: "#a6a39c",
} as const;

// The surfaces and lights the graph is drawn with. They match the tokens at the top of styles.css.
export const INK = {
  surface: "#121214",
  paper: "#f5f1e8",
  /** Edges and labels: warm paper white, at the alpha each draw asks for. */
  line: "237, 233, 224",
  glow: "#9d93ff",
  /** The accent's glow as an rgb triple, for halos. */
  glowRgb: "139, 127, 255",
} as const;
