// The WebGL 2 renderer. It knows nothing about graphs: it clears to the dark of the sky and draws field
// stars, lines and stars from flat arrays the component fills. Everything costly happens once: programs
// at start, static buffers when the data changes. A frame is a handful of instanced draws, which is what
// holds 60 frames a second at thousands of stars.

import { FIELD_FS, FIELD_VS, LINE_FS, LINE_VS, STAR_FS, STAR_VS } from "./shaders.ts";

export const STAR_STATIC = 10; // pos 2, colour 4, meta 4
export const STAR_STATE = 4;
export const LINE_FLOATS = 14; // ends 4, colour 4, style 4, trim 2
export const FIELD_FLOATS = 9; // uv 2, brightness, twinkle, phase, depth, colour 3

export interface FrameUniforms {
  /** View transform: screen = layout * k + (tx, ty), in CSS pixels. */
  tx: number;
  ty: number;
  k: number;
  time: number;
  twinkle: number;
  /** 0 to 1 over the opening. */
  reveal: number;
  /** How bright stars that are not kept stay, 0 to 1. */
  dim: number;
  /** Star size multiplier for the zoom. */
  size: number;
  /** The nearest field stars' drift, in field uv. */
  shiftX: number;
  shiftY: number;
  /** The dark of the sky, 0 to 1 per channel. */
  sky: readonly [number, number, number];
  /** Width of a star's core, in CSS pixels. */
  sigma: number;
  fieldGain: number;
  lineAlpha: number;
  litAlpha: number;
}

type Program = { p: WebGLProgram; u: Record<string, WebGLUniformLocation | null> };

function compile(gl: WebGL2RenderingContext, type: number, src: string): WebGLShader {
  const s = gl.createShader(type)!;
  gl.shaderSource(s, src);
  gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS) && !gl.isContextLost()) {
    const log = gl.getShaderInfoLog(s);
    gl.deleteShader(s);
    throw new Error(`night-sky: shader did not compile: ${log}`);
  }
  return s;
}

function program(gl: WebGL2RenderingContext, vs: string, fs: string, uniforms: string[]): Program {
  const p = gl.createProgram()!;
  const v = compile(gl, gl.VERTEX_SHADER, vs);
  const f = compile(gl, gl.FRAGMENT_SHADER, fs);
  gl.attachShader(p, v);
  gl.attachShader(p, f);
  gl.linkProgram(p);
  gl.deleteShader(v);
  gl.deleteShader(f);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS) && !gl.isContextLost()) {
    throw new Error(`night-sky: program did not link: ${gl.getProgramInfoLog(p)}`);
  }
  const u: Record<string, WebGLUniformLocation | null> = {};
  for (const name of uniforms) u[name] = gl.getUniformLocation(p, name);
  return { p, u };
}

interface Batch {
  vao: WebGLVertexArrayObject;
  buf: WebGLBuffer;
  count: number;
  capacity: number;
}

export class SkyRenderer {
  readonly gl: WebGL2RenderingContext;
  readonly name: string;
  private w = 0;
  private h = 0;
  private dpr = 1;
  private margin = 0;
  private progs: Record<"field" | "star" | "line", Program>;
  private quad: WebGLBuffer;
  private strip: WebGLBuffer;
  private stars: { vao: WebGLVertexArrayObject; statics: WebGLBuffer; state: WebGLBuffer; count: number };
  private baseLines: Batch;
  private litLines: Batch;
  private field: Batch;

  constructor(gl: WebGL2RenderingContext) {
    this.gl = gl;
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    this.name = String(info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER));
    const view = ["uRes", "uView"];
    this.progs = {
      field: program(gl, FIELD_VS, FIELD_FS, ["uShift", "uScale", "uTime", "uTwinkle", "uReveal", "uDpr", "uGain", "uSigma"]),
      star: program(gl, STAR_VS, STAR_FS, [...view, "uTime", "uTwinkle", "uReveal", "uDim", "uSize", "uSigma"]),
      line: program(gl, LINE_VS, LINE_FS, [...view, "uAlpha"]),
    };
    // A unit quad for stars (-1 to 1), and a strip for lines (0 to 1 along, -1 to 1 across).
    this.quad = this.buffer(new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]));
    this.strip = this.buffer(new Float32Array([0, -1, 1, -1, 0, 1, 1, 1]));

    const statics = gl.createBuffer()!;
    const state = gl.createBuffer()!;
    const vao = gl.createVertexArray()!;
    gl.bindVertexArray(vao);
    this.corner(this.quad);
    gl.bindBuffer(gl.ARRAY_BUFFER, statics);
    this.attr(1, 2, STAR_STATIC, 0);
    this.attr(2, 4, STAR_STATIC, 2);
    this.attr(3, 4, STAR_STATIC, 6);
    gl.bindBuffer(gl.ARRAY_BUFFER, state);
    this.attr(4, 4, STAR_STATE, 0);
    gl.bindVertexArray(null);
    this.stars = { vao, statics, state, count: 0 };

    this.baseLines = this.lineBatch();
    this.litLines = this.lineBatch();
    this.field = this.fieldBatch();
  }

  private buffer(data: Float32Array): WebGLBuffer {
    const gl = this.gl;
    const b = gl.createBuffer()!;
    gl.bindBuffer(gl.ARRAY_BUFFER, b);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    return b;
  }

  private corner(buf: WebGLBuffer) {
    const gl = this.gl;
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.vertexAttribDivisor(0, 0);
  }

  private attr(loc: number, size: number, stride: number, offset: number, divisor = 1) {
    const gl = this.gl;
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride * 4, offset * 4);
    gl.vertexAttribDivisor(loc, divisor);
  }

  private batch(corner: WebGLBuffer, floats: number, attrs: [number, number, number][]): Batch {
    const gl = this.gl;
    const vao = gl.createVertexArray()!;
    const buf = gl.createBuffer()!;
    gl.bindVertexArray(vao);
    this.corner(corner);
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    for (const [loc, size, off] of attrs) this.attr(loc, size, floats, off);
    gl.bindVertexArray(null);
    return { vao, buf, count: 0, capacity: 0 };
  }

  private lineBatch(): Batch {
    return this.batch(this.strip, LINE_FLOATS, [
      [1, 4, 0],
      [2, 4, 4],
      [3, 4, 8],
      [4, 2, 12],
    ]);
  }

  private fieldBatch(): Batch {
    const gl = this.gl;
    const vao = gl.createVertexArray()!;
    const buf = gl.createBuffer()!;
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    this.attr(0, 2, FIELD_FLOATS, 0, 0);
    this.attr(1, 4, FIELD_FLOATS, 2, 0);
    this.attr(2, 3, FIELD_FLOATS, 6, 0);
    gl.bindVertexArray(null);
    return { vao, buf, count: 0, capacity: 0 };
  }

  private upload(b: Batch, data: Float32Array, count: number, usage: number) {
    const gl = this.gl;
    b.count = count;
    if (!data.length) return;
    gl.bindBuffer(gl.ARRAY_BUFFER, b.buf);
    if (data.length > b.capacity) {
      gl.bufferData(gl.ARRAY_BUFFER, data, usage);
      b.capacity = data.length;
    } else {
      gl.bufferSubData(gl.ARRAY_BUFFER, 0, data);
    }
  }

  setStars(statics: Float32Array, count: number) {
    const gl = this.gl;
    gl.bindBuffer(gl.ARRAY_BUFFER, this.stars.statics);
    gl.bufferData(gl.ARRAY_BUFFER, statics, gl.STATIC_DRAW);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.stars.state);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(count * STAR_STATE), gl.DYNAMIC_DRAW);
    this.stars.count = count;
  }

  setStarState(state: Float32Array) {
    const gl = this.gl;
    gl.bindBuffer(gl.ARRAY_BUFFER, this.stars.state);
    gl.bufferSubData(gl.ARRAY_BUFFER, 0, state);
  }

  setBaseLines(data: Float32Array, count: number) {
    this.upload(this.baseLines, data, count, this.gl.STATIC_DRAW);
  }

  setLitLines(data: Float32Array, count: number) {
    this.upload(this.litLines, data, count, this.gl.DYNAMIC_DRAW);
  }

  setField(data: Float32Array, count: number) {
    this.upload(this.field, data, count, this.gl.STATIC_DRAW);
  }

  /** The field of stars is larger than the view by this many CSS pixels on each side, for the drift. */
  get skyMargin() {
    return this.margin;
  }

  /** Size the drawing buffer. Returns true when the size changed. */
  resize(w: number, h: number, dpr: number): boolean {
    if (w === this.w && h === this.h && dpr === this.dpr) return false;
    this.w = w;
    this.h = h;
    this.dpr = dpr;
    this.margin = Math.round(Math.max(w, h) * 0.04) + 24;
    const canvas = this.gl.canvas as HTMLCanvasElement;
    canvas.width = Math.max(1, Math.round(w * dpr));
    canvas.height = Math.max(1, Math.round(h * dpr));
    return true;
  }

  render(f: FrameUniforms) {
    const gl = this.gl;
    const W = Math.round(this.w * this.dpr);
    const H = Math.round(this.h * this.dpr);
    const tw = this.w + this.margin * 2;
    const th = this.h + this.margin * 2;
    const scaleX = this.w / tw;
    const scaleY = this.h / th;

    // 1. The dark of the sky: flat, as it is on a clear night away from towns.
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, W, H);
    gl.clearColor(f.sky[0], f.sky[1], f.sky[2], 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);

    // 2. Field stars.
    if (this.field.count) {
      const { p, u } = this.progs.field;
      gl.useProgram(p);
      gl.uniform2f(u.uShift!, f.shiftX, f.shiftY);
      gl.uniform2f(u.uScale!, scaleX, scaleY);
      gl.uniform1f(u.uTime!, f.time);
      gl.uniform1f(u.uTwinkle!, f.twinkle);
      gl.uniform1f(u.uReveal!, f.reveal);
      gl.uniform1f(u.uDpr!, this.dpr);
      gl.uniform1f(u.uGain!, f.fieldGain);
      gl.uniform1f(u.uSigma!, f.sigma);
      gl.bindVertexArray(this.field.vao);
      gl.drawArrays(gl.POINTS, 0, this.field.count);
    }

    // 3. Lines: the faint ones at rest, then the lit ones over them.
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    const line = this.progs.line;
    gl.useProgram(line.p);
    gl.uniform2f(line.u.uRes!, this.w, this.h);
    gl.uniform3f(line.u.uView!, f.tx, f.ty, f.k);
    if (this.baseLines.count && f.lineAlpha > 0) {
      gl.uniform1f(line.u.uAlpha!, f.lineAlpha);
      gl.bindVertexArray(this.baseLines.vao);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, this.baseLines.count);
    }
    if (this.litLines.count) {
      gl.blendFunc(gl.ONE, gl.ONE);
      gl.uniform1f(line.u.uAlpha!, f.litAlpha);
      gl.bindVertexArray(this.litLines.vao);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, this.litLines.count);
    }

    // 4. The stars, added as light.
    if (this.stars.count) {
      gl.blendFunc(gl.ONE, gl.ONE);
      const { p, u } = this.progs.star;
      gl.useProgram(p);
      gl.uniform2f(u.uRes!, this.w, this.h);
      gl.uniform3f(u.uView!, f.tx, f.ty, f.k);
      gl.uniform1f(u.uTime!, f.time);
      gl.uniform1f(u.uTwinkle!, f.twinkle);
      gl.uniform1f(u.uReveal!, f.reveal);
      gl.uniform1f(u.uDim!, f.dim);
      gl.uniform1f(u.uSize!, f.size);
      gl.uniform1f(u.uSigma!, f.sigma);
      gl.bindVertexArray(this.stars.vao);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, this.stars.count);
    }
    gl.bindVertexArray(null);
  }

  dispose() {
    const gl = this.gl;
    for (const pr of Object.values(this.progs)) gl.deleteProgram(pr.p);
    for (const b of [this.quad, this.strip, this.stars.statics, this.stars.state, this.baseLines.buf, this.litLines.buf, this.field.buf]) {
      gl.deleteBuffer(b);
    }
    for (const v of [this.stars.vao, this.baseLines.vao, this.litLines.vao, this.field.vao]) {
      gl.deleteVertexArray(v);
    }
  }
}
