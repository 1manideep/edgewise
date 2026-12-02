// GLSL ES 3.0 sources. Screen positions are in CSS pixels; uRes is the view size in CSS pixels, so the
// same numbers work at any device pixel ratio.

const NOISE = /* glsl */ `
float hash12(vec2 p) {
  vec3 p3 = fract(vec3(p.xyx) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}
vec2 grad2(vec2 p) {
  float a = hash12(p) * 6.2831853;
  return vec2(cos(a), sin(a));
}
// Gradient noise, about -1 to 1.
float gnoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  float a = dot(grad2(i), f);
  float b = dot(grad2(i + vec2(1.0, 0.0)), f - vec2(1.0, 0.0));
  float c = dot(grad2(i + vec2(0.0, 1.0)), f - vec2(0.0, 1.0));
  float d = dot(grad2(i + vec2(1.0, 1.0)), f - vec2(1.0, 1.0));
  return mix(mix(a, b, u.x), mix(c, d, u.x), u.y) * 1.414;
}
float fbm(vec2 p, int octaves) {
  float s = 0.0;
  float a = 0.5;
  mat2 r = mat2(0.8, 0.6, -0.6, 0.8);
  for (int i = 0; i < 9; i++) {
    if (i >= octaves) break;
    s += a * gnoise(p);
    p = r * p * 2.03 + vec2(17.1, 9.2);
    a *= 0.5;
  }
  return s;
}
`;

/** A triangle that covers the screen, with uv from 0,0 at the top left to 1,1 at the bottom right. */
export const FULLSCREEN_VS = /* glsl */ `#version 300 es
out vec2 vUv;
void main() {
  vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
  vUv = vec2(p.x, 1.0 - p.y);
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
`;

/**
 * The sky, painted once per size into a texture: depth in the colour of the sky itself, airglow near
 * the horizon, and the Milky Way as a long exposure shows it: a soft band of unresolved stars, clumped
 * into star clouds, warm at its bulge and cool along its arms, with dark dust lanes and a rift down its
 * length and faint pink hydrogen clouds.
 */
export const SKY_FS = /* glsl */ `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 o;
uniform vec2 uRes;      // texture size in device pixels
uniform float uSeed;
uniform float uBand;    // Milky Way strength, 0 to 1
uniform vec2 uBandA;    // the band's two ends, in view units (height 1, centred)
uniform vec2 uBandB;
uniform float uBow;     // how much the band curves
uniform float uBulgeAt; // where along the band its bright core sits, 0 to 1
uniform vec3 uZenith;
uniform vec3 uMid;
uniform vec3 uHorizon;
uniform vec3 uGlow;     // a warm glow low in one corner, like a far town
${NOISE}
void main() {
  float aspect = uRes.x / uRes.y;
  vec2 uv = vUv;
  vec2 p = (uv - 0.5) * vec2(aspect, 1.0);
  vec2 s = vec2(uSeed * 13.7, uSeed * 7.3);

  // 1. The sky: deep blue black overhead, a little lighter and greener toward the horizon.
  float y = uv.y;
  vec3 col = mix(uZenith, uMid, smoothstep(0.0, 0.62, y));
  col = mix(col, uHorizon, smoothstep(0.55, 1.08, y));
  col += vec3(0.010, 0.026, 0.020) * exp(-(1.0 - y) * 5.0);            // green airglow
  col += uGlow * exp(-length((uv - vec2(0.02, 1.08)) * vec2(1.6, 2.6)) * 2.2);
  col += vec3(0.008, 0.010, 0.022) * (fbm(p * 1.6 + s, 4) * 0.5 + 0.5); // uneven, never flat

  // 2. The Milky Way.
  vec2 ab = uBandB - uBandA;
  float L = length(ab);
  vec2 dir = ab / L;
  vec2 nrm = vec2(-dir.y, dir.x);
  vec2 q = p - uBandA;
  float u = dot(q, dir) / L;               // 0 to 1 along the band
  float v = dot(q, nrm);                   // across it, in view units
  v -= uBow * (u - 0.5) * (u - 0.5) * 4.0 - uBow;
  vec2 bp = vec2(u * L, v);                // band space, for noise that stretches along it
  v += 0.035 * fbm(bp * vec2(2.2, 3.0) + s + 3.0, 4);
  float bulge = exp(-pow((u - uBulgeAt) / 0.17, 2.0));
  float width = 0.075 + 0.07 * bulge + 0.012 * fbm(bp * 3.0 + s, 3);
  float band = exp(-v * v / (2.0 * width * width));
  float wide = exp(-v * v / (2.0 * pow(width * 2.8, 2.0)));
  float ends = smoothstep(-0.15, 0.12, u) * smoothstep(1.15, 0.85, u);
  float clouds = 0.5 + 0.5 * fbm(bp * vec2(5.0, 9.0) + s * 1.3, 6);
  clouds = pow(clamp(clouds, 0.0, 1.0), 1.9) * 2.1;
  float mottle = 0.75 + 0.25 * fbm(bp * 26.0 + s, 4);
  float light = (band * clouds * mottle * (0.62 + 1.15 * bulge) + wide * 0.22) * ends * uBand;

  // Dust: dark lanes that run along the band, densest through its middle, and a rift that splits it.
  vec2 warp = vec2(fbm(bp * 3.0 + s + 11.0, 4), fbm(bp * 3.0 + s + 23.0, 4));
  float lanes = 1.0 - abs(fbm(bp * vec2(3.2, 11.0) + warp * 0.9 + s, 6));
  lanes = smoothstep(0.62, 0.95, lanes);
  float laneMask = exp(-pow((v - 0.012) / (width * 0.75), 2.0));
  float rift = exp(-pow((v - 0.006 - 0.02 * sin(u * 9.0 + uSeed)) / (0.014 + 0.02 * bulge), 2.0));
  // The rift is ragged: broken by noise along its length so light shows through in places.
  rift *= smoothstep(0.08, 0.3, u) * smoothstep(0.95, 0.6, u);
  rift *= smoothstep(-0.35, 0.45, fbm(bp * vec2(6.0, 14.0) + s + 5.0, 5));
  float dust = clamp(lanes * laneMask * 0.8 + rift * 0.7, 0.0, 0.9);
  float blot = smoothstep(0.3, 0.75, fbm(bp * vec2(4.0, 7.0) + s + 41.0, 5)) * band * 0.45;
  dust = clamp(dust + blot, 0.0, 0.95);

  vec3 arm = vec3(0.70, 0.77, 0.93);
  vec3 core = vec3(1.0, 0.89, 0.74);
  vec3 mw = mix(arm, core, smoothstep(0.0, 1.0, bulge * 1.15));
  mw *= mix(vec3(1.0), vec3(1.0, 0.74, 0.56), dust * 0.6);             // dust reddens what it lets through
  float pink = smoothstep(0.55, 0.85, fbm(bp * 6.0 + s + 77.0, 5) * 0.5 + 0.5) * band;
  vec3 hii = vec3(0.85, 0.30, 0.42) * pink * 0.10 * uBand;
  // Unresolved stars: the band is grainy, not smooth, because it is made of them.
  float grain = hash12(gl_FragCoord.xy * 0.71 + s * 37.0);
  float lit = light * (1.0 - dust);
  col += mw * lit * (0.30 + 0.30 * grain);
  col += hii * (1.0 - dust);

  // Single bright pixels, crowded into the band.
  float g = hash12(gl_FragCoord.xy + s * 100.0);
  float speck = pow(g, 60.0) * (0.25 + 2.4 * band * clouds * (1.0 - dust) * uBand) * 0.55;
  col += vec3(0.85, 0.88, 1.0) * speck;

  // A soft vignette, as through a lens.
  vec2 cv = (uv - 0.5) * vec2(1.0, 1.15);
  col *= 1.0 - 0.38 * smoothstep(0.35, 0.95, length(cv));

  // Dither so the dark gradients never band.
  col += (hash12(gl_FragCoord.xy * 1.37 + 0.5) - 0.5) / 255.0;
  o = vec4(max(col, 0.0), 1.0);
}
`;

/** Copy the painted sky, shifted a little when the view pans, faded by the reveal. */
export const BLIT_FS = /* glsl */ `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 o;
uniform sampler2D uSky;
uniform vec2 uShift;   // in texture uv
uniform vec2 uScale;   // the visible part of the texture, in uv
uniform float uGain;
void main() {
  vec2 uv = vec2(0.5) + (vUv - 0.5) * uScale + uShift;
  // Textures are stored bottom row first; uv here runs top down.
  o = vec4(texture(uSky, vec2(uv.x, 1.0 - uv.y)).rgb * uGain, 1.0);
}
`;

/** Field stars: thousands of faint points that are not part of the graph, drifting with the far sky. */
export const FIELD_VS = /* glsl */ `#version 300 es
layout(location = 0) in vec2 aPos;    // uv in the painted sky
layout(location = 1) in vec4 aStar;   // size px, brightness, twinkle amount, phase
layout(location = 2) in vec3 aColor;
uniform vec2 uShift;
uniform vec2 uScale;
uniform float uTime;
uniform float uTwinkle;
uniform float uReveal;
uniform float uDpr;
uniform float uGain;
out vec3 vColor;
out float vI;
out float vSize;
void main() {
  vec2 uv = (aPos - uShift - vec2(0.5)) / uScale + vec2(0.5);
  gl_Position = vec4(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0, 0.0, 1.0);
  float tw = 1.0;
  if (uTwinkle > 0.0) {
    float f = 0.6 + fract(aStar.w * 7.31) * 1.9;
    tw = 1.0 - aStar.z * uTwinkle * (0.5 + 0.5 * sin(uTime * f + aStar.w * 6.2831)) * (0.6 + 0.4 * sin(uTime * f * 2.3 + aStar.w));
  }
  // Brightest first, the way stars come out at dusk.
  float appear = smoothstep(1.0 - aStar.y, 1.0 - aStar.y + 0.35, uReveal * 1.35);
  vI = aStar.y * tw * appear * uGain;
  vColor = aColor;
  vSize = aStar.x;
  gl_PointSize = max(1.0, aStar.x * 4.0 * uDpr);
}
`;

export const FIELD_FS = /* glsl */ `#version 300 es
precision highp float;
in vec3 vColor;
in float vI;
in float vSize;
out vec4 o;
void main() {
  vec2 d = (gl_PointCoord - 0.5) * 4.0 * vSize; // CSS px from the centre
  float r2 = dot(d, d);
  float sigma = max(0.42, vSize * 0.5);
  float core = exp(-r2 / (2.0 * sigma * sigma));
  float halo = 0.06 * exp(-sqrt(r2) / max(0.8, vSize * 0.9));
  o = vec4(mix(vColor, vec3(1.0), 0.45) * (core + halo) * vI, 0.0);
}
`;

/** Graph stars: one quad each, a point spread like a real star's: a hot core, a halo, optional spikes. */
export const STAR_VS = /* glsl */ `#version 300 es
layout(location = 0) in vec2 aCorner;
layout(location = 1) in vec2 aPos;     // layout units
layout(location = 2) in vec4 aColor;   // rgb 0 to 1, magnitude 0 to 1
layout(location = 3) in vec4 aMeta;    // twinkle amount, phase, rate, spikes
layout(location = 4) in vec4 aState;   // boost, kept (1) or dimmed (0), reveal order 0 to 1, flare
uniform vec2 uRes;
uniform vec3 uView;                    // tx, ty, k
uniform float uTime;
uniform float uTwinkle;
uniform float uReveal;
uniform float uDim;
uniform float uSize;
out vec2 vP;
out vec3 vColor;
out float vI;
out float vCore;
out float vHalo;
out float vSpike;
out float vR;
void main() {
  float mag = aColor.a;
  float boost = aState.x;
  float fl = aState.w;
  float appear = smoothstep(aState.z, aState.z + 0.14, uReveal);
  float tw = 1.0;
  if (uTwinkle > 0.0) {
    float a = sin(uTime * aMeta.z + aMeta.y);
    float b = sin(uTime * aMeta.z * 2.71 + aMeta.y * 1.7);
    tw = 1.0 - aMeta.x * uTwinkle * (0.62 * (0.5 + 0.5 * a) + 0.38 * (0.5 + 0.5 * b));
  }
  float kept = mix(uDim, 1.0, aState.y);
  vI = appear * tw * kept * (0.38 + 0.85 * mag + boost * 0.9 + fl * 1.6);
  float core = (0.55 + 1.75 * mag) * uSize * (1.0 + 0.3 * boost + 0.55 * fl) * mix(0.6, 1.0, appear);
  float halo = core * (3.6 + 4.2 * mag) * (1.0 + 0.6 * fl);
  float spike = aMeta.w > 0.5 ? core * (15.0 + 16.0 * mag) * (0.9 + 0.1 * tw) * (1.0 + 0.4 * fl) : 0.0;
  float R = max(halo * 3.0, spike);
  vec2 screen = aPos * uView.z + uView.xy + aCorner * R;
  vec2 clip = screen / uRes * 2.0 - 1.0;
  gl_Position = vec4(clip.x, -clip.y, 0.0, 1.0);
  vP = aCorner * R;
  vColor = aColor.rgb;
  vCore = core;
  vHalo = halo;
  vSpike = spike;
  vR = R;
}
`;

export const STAR_FS = /* glsl */ `#version 300 es
precision highp float;
in vec2 vP;
in vec3 vColor;
in float vI;
in float vCore;
in float vHalo;
in float vSpike;
in float vR;
out vec4 o;
void main() {
  float d2 = dot(vP, vP);
  float d = sqrt(d2);
  float core = exp(-d2 / (2.0 * vCore * vCore));
  float a = vHalo * 0.32;
  float halo = pow(1.0 + d2 / (a * a), -1.45) * 0.42;
  halo *= 1.0 - smoothstep(vR * 0.5, vR, d);
  float sp = 0.0;
  if (vSpike > 0.0) {
    vec2 q = abs(vP);
    float w = max(0.5, vCore * 0.28);
    float len = vSpike;
    sp = exp(-q.y / w) * pow(max(0.0, 1.0 - q.x / len), 2.4) + exp(-q.x / w) * pow(max(0.0, 1.0 - q.y / len), 2.4);
    sp *= 0.5;
  }
  vec3 c = mix(vColor, vec3(1.0), 0.5) * core * 1.25 + vColor * halo + mix(vColor, vec3(1.0), 0.3) * sp;
  o = vec4(c * vI, 0.0);
}
`;

/** Constellation lines: anti-aliased hairlines that stop short of each star, with optional dashes. */
export const LINE_VS = /* glsl */ `#version 300 es
layout(location = 0) in vec2 aCorner;  // x 0 to 1 along, y -1 to 1 across
layout(location = 1) in vec4 aEnds;    // from x, y, to x, y in layout units
layout(location = 2) in vec4 aColor;   // rgb 0 to 1, opacity
layout(location = 3) in vec4 aStyle;   // width px, dash px, gap px, how far drawn 0 to 1
layout(location = 4) in vec2 aTrim;    // px left clear at each end
uniform vec2 uRes;
uniform vec3 uView;
uniform float uAlpha;
out vec4 vColor;
out float vAlong;
out float vAcross;
out float vHalfW;
out float vHead;
out vec3 vDash;
void main() {
  vec2 A = aEnds.xy * uView.z + uView.xy;
  vec2 B = aEnds.zw * uView.z + uView.xy;
  vec2 ab = B - A;
  float len = max(length(ab), 0.0001);
  vec2 n = ab / len;
  vec2 perp = vec2(-n.y, n.x);
  float s = min(aTrim.x, len * 0.45);
  float e = max(s, len - min(aTrim.y, len * 0.45));
  float drawnTo = mix(s, e, clamp(aStyle.w, 0.0, 1.0));
  float halfW = aStyle.x * 0.5 + 1.0;
  float along = mix(s - 1.0, drawnTo + 1.0, aCorner.x);
  vec2 pos = A + n * along + perp * aCorner.y * halfW;
  vec2 clip = pos / uRes * 2.0 - 1.0;
  gl_Position = vec4(clip.x, -clip.y, 0.0, 1.0);
  // Lines shorter than their two gaps are not drawn at all.
  float visible = e - s > 1.0 ? 1.0 : 0.0;
  vColor = vec4(aColor.rgb, aColor.a * uAlpha * visible);
  vAlong = along - s;
  vAcross = aCorner.y * halfW;
  vHalfW = aStyle.x * 0.5;
  vHead = aStyle.w < 1.0 ? drawnTo - along : 1e6;
  vDash = vec3(aStyle.y, aStyle.z, aStyle.y + aStyle.z);
}
`;

export const LINE_FS = /* glsl */ `#version 300 es
precision highp float;
in vec4 vColor;
in float vAlong;
in float vAcross;
in float vHalfW;
in float vHead;
in vec3 vDash;
out vec4 o;
void main() {
  // Coverage of a line of width 2*vHalfW, with thin lines fading instead of shrinking below a pixel.
  float w = max(vHalfW, 0.5);
  float cover = clamp(w + 0.5 - abs(vAcross), 0.0, 1.0) * min(1.0, vHalfW * 2.0);
  if (vDash.x > 0.0) {
    float m = mod(vAlong, vDash.z);
    cover *= clamp(vDash.x + 0.5 - m, 0.0, 1.0) * clamp(m + 0.5, 0.0, 1.0);
  }
  // The tip of a line being drawn glows, like a pen of light.
  float head = exp(-max(vHead, 0.0) / 7.0) * 1.8;
  float a = vColor.a * (cover + head * clamp(w + 2.5 - abs(vAcross), 0.0, 1.0) * 0.5);
  o = vec4(vColor.rgb * a, a);
}
`;

/** Region nebulae, step one: soft splats around each star of a region, added up at half size. */
export const SPLAT_VS = /* glsl */ `#version 300 es
layout(location = 0) in vec2 aCorner;
layout(location = 1) in vec4 aSplat;   // x, y in layout units, radius in layout units, reveal order
layout(location = 2) in vec4 aColor;   // rgb, intensity
uniform vec2 uRes;
uniform vec3 uView;
uniform float uReveal;
out vec2 vC;
out vec4 vColor;
void main() {
  float appear = smoothstep(aSplat.w, aSplat.w + 0.25, uReveal);
  float r = aSplat.z * uView.z * mix(0.35, 1.0, appear);
  vec2 screen = aSplat.xy * uView.z + uView.xy + aCorner * r;
  vec2 clip = screen / uRes * 2.0 - 1.0;
  gl_Position = vec4(clip.x, -clip.y, 0.0, 1.0);
  vC = aCorner;
  vColor = vec4(aColor.rgb, aColor.a * appear);
}
`;

export const SPLAT_FS = /* glsl */ `#version 300 es
precision highp float;
in vec2 vC;
in vec4 vColor;
out vec4 o;
void main() {
  float d2 = dot(vC, vC);
  float w = exp(-d2 * 3.2) * (1.0 - smoothstep(0.8, 1.0, d2));
  w *= vColor.a * 0.16;
  o = vec4(vColor.rgb * w, w);
}
`;

/**
 * Region nebulae, step two: the summed splats shaped into faint cloud by noise fixed to the sky. A
 * nebula is a glow the stars sit in, never a paint over them: it stays dim, soft and ragged at the edge.
 */
export const NEBULA_FS = /* glsl */ `#version 300 es
precision highp float;
in vec2 vUv;
out vec4 o;
uniform sampler2D uAcc;
uniform vec2 uRes;
uniform vec3 uView;
uniform float uGain;
uniform float uScale; // layout units per noise unit
${NOISE}
void main() {
  vec2 screen = vUv * uRes;
  vec2 world = (screen - uView.xy) / uView.z / uScale;
  vec2 warp = vec2(fbm(world * 0.7 + 3.1, 4), fbm(world * 0.7 + 8.7, 4));
  // Look the density up a little off true, so the edge of a region frays instead of tracing an oval.
  vec2 at = vUv + warp * 0.035;
  vec4 acc = texture(uAcc, vec2(at.x, 1.0 - at.y));
  if (acc.a < 0.002) { o = vec4(0.0); return; }
  vec3 hue = acc.rgb / max(acc.a, 1e-4);
  hue = mix(hue, vec3(dot(hue, vec3(0.3, 0.5, 0.2))), 0.3);
  float cloud = 0.5 + 0.5 * fbm(world * 1.1 + warp * 1.4, 5);
  cloud = smoothstep(0.2, 0.95, cloud);
  float fil = 1.0 - abs(fbm(world * 2.2 + warp * 1.8 + 1.7, 5));
  fil = pow(clamp(fil, 0.0, 1.0), 9.0);
  float shape = 1.0 - exp(-acc.a * 1.4);
  float lane = smoothstep(0.6, 0.95, 1.0 - abs(fbm(world * 1.6 + warp + 5.3, 4)));
  float glow = shape * (0.25 + 0.75 * cloud) * (1.0 - 0.55 * lane) + fil * shape * 0.35;
  o = vec4(hue * glow * uGain * 0.85, 0.0);
}
`;
