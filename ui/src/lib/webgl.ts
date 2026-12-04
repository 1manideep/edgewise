// The Graph screen draws its sky with WebGL 2. A browser that has it turned off (hardware acceleration
// off, a locked-down machine, a headless run with --disable-gpu) is told so at once, with what to do,
// instead of waiting on a sky that can never draw.

/** What the Graph screen says when this browser cannot draw the sky. */
export const NO_WEBGL = {
  title: "The graph needs WebGL",
  line: "This browser has WebGL 2 turned off. Turn on hardware acceleration in its settings, or open this page in another browser; the other screens work without it.",
} as const;

/** Whether this browser can draw the night sky: a throwaway WebGL 2 context, released at once. */
export function canDrawSky(doc: { createElement(tag: "canvas"): { getContext(kind: "webgl2"): unknown } } = document): boolean {
  try {
    const gl = doc.createElement("canvas").getContext("webgl2") as WebGL2RenderingContext | null;
    gl?.getExtension("WEBGL_lose_context")?.loseContext();
    return Boolean(gl);
  } catch {
    return false;
  }
}
