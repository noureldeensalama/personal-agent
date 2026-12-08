// The Brain's programs:
//
//   stars   faint star dust far behind, turning with the camera (decoration, never data)
//   dust    the brain itself: specks on its surface that trace the folds and catch light at its rim (decoration,
//           never data)
//   links   luminous filaments, each a gentle curve bowed toward the centre, one instanced draw; a signal is a
//           small comet running along one
//   nodes   what the agent knows: a bright core in a soft bloom; far ones sink into a cool haze (depth); a ring when
//           the agent has just recalled one; the hovered one brightens and its neighbours lift toward you; also the
//           comets' heads
//
// The projection is camera.js's, line for line (a neighbour's lift is a few hundredths along the depth), so the
// picker and the GPU agree on where everything is. In the dark theme light adds up (a glow over a glow is
// brighter); on paper it is ordinary alpha.
//
// Motion lives here, as in the orb: JavaScript sends a few uniforms a frame (the camera, the time, the breath,
// the hover's ease, the signals) and only re-sends the vertex buffers while the layout settles or when what is
// lit changes.

export const NODE_STRIDE = 8; // x, y, z, radius (CSS px), kind, seed, state, index (< 0: a comet's head)
export const LINK_STRIDE = 13; // a xyz, b xyz, kind a, kind b, seed a, seed b, link index, state, strength
export const LINK_SEGMENTS = 12;
export const SIGNALS = 8;
export const RECALLS = 6;
export const SPARK = 6; // the kind index of a comet's head (the spark colour, after the six kinds in model.js)
export const DRIFT = 0.006;
export const BEND = 0.18; // how far a link's middle bows toward the centre
export const SKY = Object.freeze({ radius: 2.3, dist: 6.0 });
export const LIFT = 0.07; // how far a hovered node's neighbours come toward you (world units, at full hover)

const COMMON = `
uniform vec4 uCam;     // yaw, pitch, pan x, pan y
uniform vec4 uView;    // zoom, clip units per world unit (x, y), device pixel ratio
uniform vec2 uTime;    // seconds, motion on (1) or off (0)
uniform vec4 uFeel;    // hover ease 0..1, breath (about 1), haze strength, unused
uniform vec3 uHaze;    // the colour far things sink into
uniform vec3 uKinds[${SPARK + 1}];
uniform vec3 uAccent;
uniform vec2 uLook;    // light theme (0/1), something is lit (0/1)
const float DIST = 3.0;

vec3 drift(vec3 p, float seed) {
  float t = uTime.x;
  return p + uTime.y * ${DRIFT} * vec3(sin(t * 0.37 + seed * 6.283), sin(t * 0.31 + seed * 4.7 + 1.3), sin(t * 0.29 + seed * 3.1 + 2.1));
}

vec3 turn(vec3 p) {
  float cy = cos(uCam.x), sy = sin(uCam.x);
  vec3 a = vec3(cy * p.x + sy * p.z, p.y, cy * p.z - sy * p.x);
  float cp = cos(uCam.y), sp = sin(uCam.y);
  return vec3(a.x, cp * a.y - sp * a.z, sp * a.y + cp * a.z);
}

// -> clip x, clip y, depth scale k; lift brings the point toward you.
vec3 projectLift(vec3 p, float lift) {
  vec3 v = turn(p);
  v.z += lift;
  float k = DIST / (DIST - v.z);
  vec2 q = (v.xy - uCam.zw) * k * uView.x;
  return vec3(q * uView.yz, k);
}
vec3 project(vec3 p) { return projectLift(p, 0.0); }

// The depth: 0 at the back of the brain, 1 at its front.
float nearness(float k) { return clamp((k - 0.76) / 0.62, 0.0, 1.0); }

// Far things sink into the haze: their colour toward it, and fainter.
vec3 hazed(vec3 col, float near) { return mix(uHaze, col, mix(1.0 - 0.55 * uFeel.z, 1.0, near)); }
`;

export const NODE_VERT = `#version 300 es
precision highp float;
layout(location = 0) in vec3 aPos;
layout(location = 1) in vec4 aInfo;   // radius, kind, seed, state
layout(location = 2) in float aIndex;
${COMMON}
uniform float uFlash[${SIGNALS}];    // nodes a signal just reached (-1 none)
uniform float uFlashK[${SIGNALS}];   // how bright each arrival still is
uniform float uRecall[${RECALLS}];   // nodes the agent just recalled (-1 none)
uniform float uRecallK[${RECALLS}];  // 1 at the moment of recall, 0 two seconds later
out vec4 vColor;
out float vCore;
out float vGlow;
out float vHot;
out float vRing;

void main() {
  bool comet = aIndex < -0.5;
  float state = aInfo.w;
  float focus = step(1.5, state);
  float neighbour = step(0.5, state) * (1.0 - focus);
  float hover = uFeel.x;
  // Hover magnetism: the neighbours of what is pointed at lift toward you as the hover eases in.
  vec3 c = projectLift(comet ? aPos : drift(aPos, aInfo.z), ${LIFT} * neighbour * hover);
  gl_Position = vec4(c.xy, 0.0, 1.0);
  float flash = 0.0;
  for (int i = 0; i < ${SIGNALS}; i++) flash = max(flash, step(abs(aIndex - uFlash[i]), 0.5) * uFlashK[i]);
  float ring = 0.0;
  for (int i = 0; i < ${RECALLS}; i++) ring = max(ring, step(abs(aIndex - uRecall[i]), 0.5) * uRecallK[i]);
  float lit = max(focus, 0.6 * neighbour);
  float dim = step(state, -0.5);
  float near = nearness(c.z);
  float breath = comet ? 1.0 : uFeel.y;
  float r = aInfo.x * c.z * pow(uView.x, 0.55) * breath * (1.0 + (0.3 * focus + 0.16 * neighbour) * hover + 0.3 * flash + 0.25 * ring);
  float HALO = 3.4 + 1.4 * focus * hover + 1.6 * ring;
  gl_PointSize = max(2.0, r * 2.0 * HALO * uView.w);
  vCore = 1.0 / HALO;
  vec3 col = uKinds[int(aInfo.y + 0.5)];
  col = mix(col, uAccent, 0.35 * focus * hover);
  col = comet ? col : hazed(col, near);
  float a = mix(0.28, 1.0, near * near) * (1.0 - 0.82 * dim);
  vColor = vec4(col, clamp(a * (1.0 + 0.6 * flash + 0.8 * ring + 0.35 * focus * hover), 0.0, 1.0));
  vGlow = (0.38 * breath + 0.45 * lit * hover + 0.6 * focus * hover + 0.8 * flash + (comet ? 1.0 : 0.0)) * (1.0 - 0.75 * dim) * mix(1.0, 0.4, uLook.x);
  vHot = (0.3 + 0.35 * focus * hover + 0.5 * flash + (comet ? 0.7 : 0.0)) * (1.0 - uLook.x);
  vRing = ring;
}
`;

export const NODE_FRAG = `#version 300 es
precision mediump float;
in vec4 vColor;
in float vCore;
in float vGlow;
in float vHot;
in float vRing;
uniform vec3 uSpark;
out vec4 outColor;
void main() {
  float d = length(gl_PointCoord * 2.0 - 1.0);
  if (d > 1.0) discard;
  float core = smoothstep(vCore, vCore * 0.6, d);
  // A bloom: a bright centre falling off softly, wider than the core.
  float halo = (exp(-d * d * 6.0) * 0.8 + exp(-d * d * 22.0) * 0.6) * vGlow * (1.0 - core);
  // Recalled: a thin bright ring that widens as it fades.
  float rr = mix(0.85, 0.45, vRing);
  float ring = vRing * exp(-pow((d - rr) / 0.06, 2.0));
  vec3 col = mix(vColor.rgb, vec3(1.0), vHot * smoothstep(vCore, 0.0, d));
  col = mix(col, uSpark, clamp(ring * 1.5, 0.0, 1.0));
  float a = clamp(vColor.a * clamp(core + halo, 0.0, 1.0) + ring * 0.9, 0.0, 1.0);
  outColor = vec4(col * a, a);
}
`;

export const LINK_VERT = `#version 300 es
precision highp float;
layout(location = 0) in float aT;     // 0 at a .. 1 at b (per vertex)
layout(location = 1) in vec3 aA;      // per link from here on
layout(location = 2) in vec3 aB;
layout(location = 3) in vec4 aInfo;   // kind a, kind b, seed a, seed b
layout(location = 4) in vec2 aMeta;   // link index, state
layout(location = 5) in float aStrength;
${COMMON}
uniform float uSig[${SIGNALS}];       // link indexes of the signals (-1 none)
uniform float uSigP[${SIGNALS}];      // where each head is, 0 at a .. 1 at b
uniform float uSigD[${SIGNALS}];      // its direction: 1 from a to b, -1 back
out vec4 vColor;
out float vT;
out float vPulse;
out float vDir;

void main() {
  vec3 a = drift(aA, aInfo.z);
  vec3 b = drift(aB, aInfo.w);
  vec3 m = (a + b) * 0.5;
  vec3 c = m * (1.0 - ${BEND});
  float t = aT;
  vec3 p = mix(mix(a, c, t), mix(c, b, t), t);
  float lit = step(0.5, aMeta.y);
  // A lit link (its end is what is pointed at) lifts with the neighbour it leads to.
  vec3 q = projectLift(p, ${LIFT} * lit * uFeel.x * 0.5);
  gl_Position = vec4(q.xy, 0.0, 1.0);
  vT = t;
  vPulse = -1.0;
  vDir = 1.0;
  for (int i = 0; i < ${SIGNALS}; i++) {
    if (abs(aMeta.x - uSig[i]) < 0.5) { vPulse = uSigP[i]; vDir = uSigD[i]; }
  }
  float dim = step(aMeta.y, -0.5);
  float near = nearness(q.z);
  vec3 col = mix(mix(uKinds[int(aInfo.x + 0.5)], uKinds[int(aInfo.y + 0.5)], t), uAccent, 0.6 * lit);
  col = hazed(col, near);
  float alpha = mix(0.21, 0.18, uLook.x) * mix(0.35, 1.0, aStrength) * mix(0.25, 1.0, near);
  alpha = mix(alpha, 0.75, lit * mix(0.4, 1.0, uFeel.x)) * (1.0 - 0.82 * dim);
  vColor = vec4(col, alpha);
}
`;

export const LINK_FRAG = `#version 300 es
precision mediump float;
in vec4 vColor;
in float vT;
in float vPulse;
in float vDir;
uniform vec3 uSpark;
out vec4 outColor;
void main() {
  vec3 col = vColor.rgb;
  float a = vColor.a;
  if (vPulse >= 0.0) {
    // A comet: a bright head and a tail that fades behind it.
    float x = (vT - vPulse) * vDir;
    float head = exp(-(x * x) / 0.0009);
    float tail = x < 0.0 ? exp(x / 0.18) * 0.65 : 0.0;
    float g = max(head, tail);
    col = mix(col, uSpark, g);
    a = max(a, g);
  }
  outColor = vec4(col * a, a);
}
`;

export const DUST_VERT = `#version 300 es
precision highp float;
layout(location = 0) in vec3 aPos;
layout(location = 1) in float aGlow;
layout(location = 2) in vec3 aNormal;
${COMMON}
uniform vec4 uDust;   // colour, strength
out float vA;
void main() {
  vec3 c = project(aPos);
  gl_Position = vec4(c.xy, 0.0, 1.0);
  // The surface turned with the brain: a speck seen edge-on (on the rim) glows, one facing you is fainter, so the
  // outline reads like light caught at its edge; the far side is almost gone.
  vec3 n = turn(aNormal);
  float facing = n.z;
  float rim = 1.0 - abs(facing);
  float near = nearness(c.z);
  gl_PointSize = max(1.0, (1.1 + 1.9 * aGlow * aGlow) * c.z * pow(uView.x, 0.35) * uView.w);
  vA = uDust.w * aGlow * aGlow * (0.6 + 0.7 * rim * rim) * mix(0.25, 1.0, near) * (facing < 0.0 ? 0.12 : 1.0) * (0.92 + 0.08 * uFeel.y);
}
`;

export const DUST_FRAG = `#version 300 es
precision mediump float;
in float vA;
uniform highp vec4 uDust;   // the same precision as in the vertex shader, or the program does not link
out vec4 outColor;
void main() {
  float d = length(gl_PointCoord * 2.0 - 1.0);
  if (d > 1.0) discard;
  float a = vA * smoothstep(1.0, 0.2, d);
  outColor = vec4(uDust.rgb * a, a);
}
`;

export const STAR_VERT = `#version 300 es
precision highp float;
layout(location = 0) in vec3 aDir;
layout(location = 1) in vec2 aStar;  // size 0..1, twinkle seed
${COMMON}
uniform vec4 uSky;   // radius, distance, twinkle on (0/1), strength
out float vA;
void main() {
  vec3 v = turn(aDir * uSky.x);
  float k = uSky.y / (uSky.y - v.z);
  // Far away: it barely grows with zoom and does not follow the pan.
  vec2 q = v.xy * k * pow(uView.x, 0.2);
  gl_Position = vec4(q * uView.yz, 0.0, 1.0);
  // Only the far side shows: the stars are behind the brain, never in front of it.
  float behind = smoothstep(0.3, -0.35, v.z / uSky.x);
  float tw = 1.0 - uSky.z * 0.35 * (0.5 + 0.5 * sin(uTime.x * (0.5 + aStar.y * 1.5) + aStar.y * 40.0));
  gl_PointSize = (0.9 + 2.4 * aStar.x) * uView.w;
  vA = uSky.w * (0.22 + 0.78 * aStar.x) * behind * tw;
}
`;

export const STAR_FRAG = `#version 300 es
precision mediump float;
in float vA;
uniform vec3 uStar;
out vec4 outColor;
void main() {
  float d = length(gl_PointCoord * 2.0 - 1.0);
  if (d > 1.0) discard;
  float a = vA * smoothstep(1.0, 0.1, d);
  outColor = vec4(uStar * a, a);
}
`;
