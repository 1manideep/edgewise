// GLSL ES 3.0 sources. Screen positions are in CSS pixels; uRes is the view size in CSS pixels, so the
// same numbers work at any device pixel ratio.

/**
 * A star's light, the same for every star in the sky: a narrow Gaussian core and a faint, tight wing,
 * the way a good lens spreads a point. `F` is the peak brightness, 1 being white. Faint stars are sharp
 * points. Brighter ones spread a little wider (`grow`), the way the eye and a photograph both see a
 * bright star as larger, and past 1 the core clips to white, so the brightest are small discs with a
 * coloured rim. There is no halo and no spike.
 */
const PSF = /* glsl */ `
const float WING = 0.06;
const float WING_W = 2.2;
// Spread for a star of peak brightness F: unchanged up to about 0.3, then wider, at most twice.
float grow(float F) {
  return min(2.0, 1.0 + 0.4 * max(0.0, log(max(F, 1e-6)) + 1.2));
}
float psf(float r2, float s) {
  float s2 = 2.0 * s * s;
  return exp(-r2 / s2) + WING * exp(-r2 / (s2 * WING_W * WING_W));
}
// How far out the light is worth drawing: until it is under 1/400 of white.
float psfRadius(float F, float s) {
  float c = s * sqrt(2.0 * log(max(F * 400.0, 1.0001)));
  float w = s * WING_W * sqrt(2.0 * log(max(F * WING * 400.0, 1.0001)));
  return max(c, w) + 0.5;
}
`;

/**
 * Field stars: the thousands of points that are not part of the graph. Most are barely there, a few
 * dozen are clearly seen and a handful are bright, in the proportions real star counts have. Each sits
 * at its own depth and drifts a little behind the graph as the view pans, the far ones least.
 */
export const FIELD_VS = /* glsl */ `#version 300 es
layout(location = 0) in vec2 aPos;    // uv over the view and its margin
layout(location = 1) in vec4 aStar;   // peak brightness, twinkle amount, phase, depth 0 to 1
layout(location = 2) in vec3 aColor;
uniform vec2 uShift;   // the drift of the nearest stars, in uv
uniform vec2 uScale;   // the visible part of the field, in uv
uniform float uTime;
uniform float uTwinkle;
uniform float uReveal;
uniform float uDpr;
uniform float uGain;
uniform float uSigma;
out vec3 vColor;
out float vF;
out float vSpan;
out float vS;
${PSF}
void main() {
  vec2 uv = (aPos - uShift * aStar.w - vec2(0.5)) / uScale + vec2(0.5);
  gl_Position = vec4(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0, 0.0, 1.0);
  float tw = 1.0;
  if (uTwinkle > 0.0 && aStar.y > 0.0) {
    // Slow: one swell every 7 to 16 seconds, never a flicker.
    float f = 0.4 + fract(aStar.z * 7.31) * 0.5;
    tw = 1.0 - aStar.y * uTwinkle * (0.5 + 0.5 * sin(uTime * f + aStar.z * 6.2831));
  }
  // Brightest first, the way stars come out at dusk.
  float order = 1.0 - clamp(log(aStar.x * 200.0) / log(500.0), 0.0, 1.0);
  float appear = smoothstep(order, order + 0.3, uReveal * 1.3);
  vF = aStar.x * tw * appear * uGain;
  vColor = aColor;
  vS = uSigma * grow(vF);
  float size = vF < 0.002 ? 0.0 : ceil(2.0 * psfRadius(vF, vS) * uDpr) + 1.0;
  vSpan = size / uDpr;
  gl_PointSize = size;
}
`;

export const FIELD_FS = /* glsl */ `#version 300 es
precision highp float;
in vec3 vColor;
in float vF;
in float vSpan;
in float vS;
out vec4 o;
${PSF}
void main() {
  vec2 d = (gl_PointCoord - 0.5) * vSpan; // CSS px from the centre
  o = vec4(vColor * psf(dot(d, d), vS) * vF, 0.0);
}
`;

/**
 * Graph stars: one small quad each, lit with the same point spread as the field, only brighter. How
 * bright a star is follows a magnitude scale: each quarter of `magnitude` is one magnitude, so the
 * best connected stars are forty times brighter than the least, as wide a spread as the eye sees.
 */
export const STAR_VS = /* glsl */ `#version 300 es
layout(location = 0) in vec2 aCorner;
layout(location = 1) in vec2 aPos;     // layout units
layout(location = 2) in vec4 aColor;   // rgb 0 to 1, magnitude 0 to 1
layout(location = 3) in vec4 aMeta;    // twinkle amount, phase, rate, unused
layout(location = 4) in vec4 aState;   // boost, kept (1) or dimmed (0), reveal order 0 to 1, flare
uniform vec2 uRes;
uniform vec3 uView;                    // tx, ty, k
uniform float uTime;
uniform float uTwinkle;
uniform float uReveal;
uniform float uDim;
uniform float uSize;
uniform float uSigma;
out vec2 vP;
out vec3 vColor;
out float vF;
out float vS;
${PSF}
void main() {
  float mag = aColor.a;
  float boost = aState.x;
  float fl = aState.w;
  float appear = smoothstep(aState.z, aState.z + 0.14, uReveal);
  float tw = 1.0;
  if (uTwinkle > 0.0 && aMeta.x > 0.0) {
    tw = 1.0 - aMeta.x * uTwinkle * (0.5 + 0.5 * sin(uTime * aMeta.z + aMeta.y));
  }
  float kept = mix(uDim, 1.0, aState.y);
  float F = 0.16 * pow(10.0, 1.6 * mag) * (1.0 + 1.3 * boost) * (1.0 + 2.5 * fl);
  vF = F * appear * tw * kept;
  vS = uSigma * mix(1.0, uSize, 0.5) * grow(vF) * (1.0 + 0.15 * fl);
  float R = psfRadius(vF, vS) + 1.0;
  vec2 screen = aPos * uView.z + uView.xy + aCorner * R;
  vec2 clip = screen / uRes * 2.0 - 1.0;
  gl_Position = vec4(clip.x, -clip.y, 0.0, 1.0);
  vP = aCorner * R;
  vColor = aColor.rgb;
}
`;

export const STAR_FS = /* glsl */ `#version 300 es
precision highp float;
in vec2 vP;
in vec3 vColor;
in float vF;
in float vS;
out vec4 o;
${PSF}
void main() {
  o = vec4(vColor * psf(dot(vP, vP), vS) * vF, 0.0);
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
  // The end of a line being drawn is a little brighter, like the tip of a pen; it never glows.
  float head = exp(-max(vHead, 0.0) / 4.0) * 0.6;
  float a = vColor.a * cover * (1.0 + head);
  o = vec4(vColor.rgb * a, a);
}
`;
