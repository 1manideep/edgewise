// The public shapes of a sky: what a star, a link, a region and a walk are, and how each kind looks.

/** A colour as three 0 to 255 channels. */
export type Rgb = readonly [number, number, number];

/** The hairline symbol drawn around a star when the sky is zoomed in, so colour is never the only signal. */
export type StarSymbol = "circle" | "ring" | "diamond" | "square" | "triangle" | "hexagon" | "none";

/** How one kind of star looks. Every field is optional; the defaults are a plain white star. */
export interface StarKind {
  /** Colour temperature in kelvin: about 3,000 is orange red, 5,800 the Sun, 10,000 and up blue white. */
  kelvin?: number;
  /** A colour to use instead of the temperature. */
  color?: Rgb;
  /** How much the temperature's colour is strengthened, so kinds stay apart: 1 is true to life. */
  saturation?: number;
  /**
   * Brightness of the least connected star of this kind, 0 to 1, on a magnitude scale: 1 is four
   * magnitudes, forty times, brighter than 0.
   */
  base?: number;
  /** How much brighter the best connected star of this kind gets, 0 to 1. */
  gain?: number;
  /**
   * @deprecated No longer drawn: a star seen by eye on a dark night is a sharp point, with no spikes.
   * Still accepted, so code written for earlier versions keeps working.
   */
  spikes?: boolean;
  /**
   * How the star is lettered. "constellation": its name in spaced italic capitals, like ORION on a chart.
   * "designation": its short designation beside it in small mono, shown for the brighter stars.
   */
  lettering?: "constellation" | "designation" | "none";
  symbol?: StarSymbol;
  /**
   * How much it may twinkle, 0 to 1. Defaults to 0.5. Only about one star in six twinkles at all, slowly,
   * over several seconds, and never with reduced motion.
   */
  twinkle?: number;
  /** A plain name for the kind, used in tooltips. */
  name?: string;
}

/** How one kind of link looks. Lines are always faint hairlines; kinds differ by pattern and weight. */
export interface LinkKind {
  /** Dash and gap in CSS pixels. Leave out for a solid line. */
  dash?: readonly [number, number];
  /** Width in CSS pixels. Defaults to 0.7. */
  width?: number;
  /** Opacity at rest, 0 to 1. Defaults to 0.14. */
  alpha?: number;
}

export interface SkyStar {
  id: string;
  kind: string;
  /** The full name, for constellation lettering and tooltips. */
  name?: string;
  /** A short designation, like "QRY-3", for star chart lettering. */
  designation?: string;
  /** Brightness 0 to 1. Leave out to derive it from how many links the star has. */
  magnitude?: number;
}

export interface SkyLink {
  id: string;
  from: string;
  to: string;
  kind: string;
}

/**
 * A part of the sky that belongs to someone.
 * @deprecated Regions are no longer drawn; `NightSky` still accepts them so older code compiles.
 */
export interface SkyRegion {
  id: string;
  color: Rgb;
  stars: readonly string[];
  /** Strength 0 to 1. Defaults to 1. */
  intensity?: number;
}

/** One step of a walk: when it happened and what it touched. */
export interface WalkStep {
  /** Milliseconds, on any clock; only the gaps between steps matter. */
  at: number;
  /** Stars the step reached. */
  stars: readonly string[];
  /** Links the step followed. Each is drawn from the end that was already lit. */
  links: readonly string[];
}

export interface SkyWalk {
  /** Changing the id replays the walk from the start. */
  id: string;
  steps: readonly WalkStep[];
  /** The links the answer rests on, drawn brightest once the walk is done. */
  path?: readonly string[];
  /** 1 plays at the real step timing (gaps are stretched to a readable minimum), 2 twice as fast. */
  speed?: number;
  /** Start drawn: no replay, every line in place. Reduced motion always starts drawn. */
  drawn?: boolean;
}

export type SkyLayout = ReadonlyMap<string, { readonly x: number; readonly y: number }>;

export interface SkyInsets {
  top?: number;
  right?: number;
  bottom?: number;
  left?: number;
}

/** What is under the pointer. */
export type SkyHit =
  | { type: "star"; star: SkyStar; x: number; y: number }
  | { type: "link"; link: SkyLink; from: SkyStar; to: SkyStar; x: number; y: number };

export interface SkyFonts {
  /** Constellation names. */
  display?: string;
  /** Designations and line names. */
  mono?: string;
}

export interface SkyStats {
  /** Frames drawn in the last second. */
  fps: number;
  /** Mean time spent preparing and submitting a frame, in milliseconds. */
  frameMs: number;
  stars: number;
  links: number;
  fieldStars: number;
  renderer: string;
}

/** What the component's ref gives you. */
export interface NightSkyHandle {
  zoomBy(factor: number): void;
  /** Fit every star into the free part of the view. */
  fit(animate?: boolean): void;
  /** Center a star. With `reveal`, only pan, and only if it is out of view. */
  focus(id: string, options?: { reveal?: boolean; zoom?: number }): void;
  /** Fit these stars into view. */
  frame(ids: readonly string[]): void;
  /** Make these stars pulse once, for live events. */
  flash(ids: readonly string[]): void;
  /** Play the current walk again from the start. */
  replay(): void;
  stats(): SkyStats;
}
