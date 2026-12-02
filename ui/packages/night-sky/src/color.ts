// Star colours from colour temperature, and the small seeded random tools everything else uses so the
// same input always paints the same sky.

import type { Rgb } from "./types.ts";

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

/**
 * The colour of a black body at `kelvin`, as 0 to 255 channels, after the well known fit to the CIE
 * colour matching data (Tanner Helland's). `saturation` above 1 pulls it away from grey, so kinds of
 * star read apart while staying the pastel colours real stars have.
 */
export function kelvinToRgb(kelvin: number, saturation = 1): Rgb {
  const t = clamp(kelvin, 1000, 40000) / 100;
  const r = t <= 66 ? 255 : 329.698727446 * Math.pow(t - 60, -0.1332047592);
  const g = t <= 66 ? 99.4708025861 * Math.log(t) - 161.1195681661 : 288.1221695283 * Math.pow(t - 60, -0.0755148492);
  const b = t >= 66 ? 255 : t <= 19 ? 0 : 138.5177312231 * Math.log(t - 10) - 305.0447927307;
  let c: [number, number, number] = [clamp(r, 0, 255), clamp(g, 0, 255), clamp(b, 0, 255)];
  if (saturation !== 1) {
    const grey = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
    c = c.map((v) => clamp(grey + (v - grey) * saturation, 0, 255)) as [number, number, number];
    // Keep the brightest channel at full so a saturated star is not a dimmer one.
    const top = Math.max(...c);
    if (top > 0) c = c.map((v) => (v * 255) / top) as [number, number, number];
  }
  return [Math.round(c[0]), Math.round(c[1]), Math.round(c[2])];
}

export const css = (c: Rgb, a = 1) => `rgba(${c[0]}, ${c[1]}, ${c[2]}, ${a})`;

/** A small, fast, seeded generator (mulberry32): the same seed always gives the same numbers. */
export function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** FNV-1a, for turning ids into seeds. */
export function hashString(s: string, seed = 2166136261): number {
  let h = seed >>> 0;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/** A pleasant, distinct hue for a name, from a fixed set chosen to read well as nebula light on a dark sky. */
const REGION_HUES: readonly Rgb[] = [
  [96, 196, 214], // teal
  [232, 120, 150], // rose, like hydrogen light
  [150, 132, 255], // violet
  [236, 178, 96], // amber
  [118, 214, 150], // green, like oxygen light
  [120, 160, 255], // blue
];

export function regionColor(name: string): Rgb {
  return REGION_HUES[hashString(name) % REGION_HUES.length]!;
}
