// The whole of the orb's motion lives in this vertex shader: JavaScript sends
// a handful of uniforms a frame and never touches a dot.
//
// View space: +x right, +y up, +z toward the viewer. A dot's resting place is its
// lattice normal; everything below moves it along that normal or, for the few
// dots with a role, carries it off the surface and back.
//
// The inner life (stage/inner.js) adds three things, each behind a uniform that
// is zero at rest so a still orb runs none of it: the motes of a recall (their
// own few vertices after the lattice) and the ripples where they land; and the
// kind of work in flight (the web turns a globe's meridians, the screen is
// scanned, a tool quickens the streams).
import { MOTES_MAX } from '../inner.js';

export const HIST = 24;
export const MOTES = MOTES_MAX;

export const VERT = `#version 300 es
precision highp float;
layout(location = 0) in vec3 aPos;
layout(location = 1) in vec4 aSeed;

uniform vec4 uPhase;   // rotation, drift time, swirl time, orbit time
uniform vec4 uShape;   // radius, noise, swirl, squash
uniform vec3 uGate;    // listen, speak, needs pulse
uniform vec4 uFx;      // streams (a count, fractional while one arrives), step pulse 0..1 (<0 off), shimmer 0..1 (<0 off), dim
uniform vec3 uView;    // sphere radius in clip x, clip y, dot diameter in device px
uniform vec3 uAim;     // centre offset x, y (clip), lean
uniform vec4 uPointer; // where the cursor touches the sphere (view space), strength
uniform float uHist[${HIST}]; // the level's last ${HIST} samples, newest first
uniform vec3 uCore;    // the state's colour where the sphere faces you (palette.js)
uniform vec3 uRim;     // ... toward its edge and behind it
uniform vec3 uSignal;  // the state's active signal: your voice, the band, the streams
uniform vec2 uAlpha;   // far alpha, near alpha
uniform vec4 uAct;     // the kind of work: web, screen (0..1 each), its phase 0..1, tool
uniform vec4 uMote[${MOTES_MAX}];  // a recalled memory on its way in: cos, sin of the side it comes from, size, flight 0..1 (<0 not flying)
uniform vec4 uLand[${MOTES_MAX}];  // where it lands (unit, view space), the ripple's age 0..1 (<0 none)
uniform vec3 uMoteC[${MOTES_MAX}]; // its colour: the Brain's colour for its kind
uniform float uRecall;   // 1 while a ripple runs; the loop below is skipped otherwise

out vec4 vColor;
out float vSoft;       // 0 a dot of the sphere, 1 a mote's glow

const float PI = 3.14159265;

vec3 rotY(vec3 p, float a) { float c = cos(a), s = sin(a); return vec3(c * p.x + s * p.z, p.y, c * p.z - s * p.x); }
vec3 rotX(vec3 p, float a) { float c = cos(a), s = sin(a); return vec3(p.x, c * p.y - s * p.z, s * p.y + c * p.z); }

float hist(float d) {
  float f = clamp(d, 0.0, 1.0) * ${HIST - 1}.0;
  int i = int(floor(f));
  int j = min(i + 1, ${HIST - 1});
  return mix(uHist[i], uHist[j], fract(f));
}

void main() {
  float role = aSeed.y;
  vSoft = 0.0;

  if (role > 3.5) {
    // A memory the agent just recalled: it drifts in from the edge and is drawn into the surface, where it lands.
    // aSeed.x is its slot, aSeed.z its place along the short trail behind it (0 the head).
    int k = int(aSeed.x + 0.5);
    vec4 m = uMote[k];
    float t = m.w - aSeed.z * 0.14;
    if (m.w < 0.0 || t < 0.0) { gl_Position = vec4(2.0, 2.0, 0.0, 1.0); gl_PointSize = 0.0; vColor = vec4(0.0); return; }
    // Slow at first, then drawn in.
    float e = t * t * (2.0 - t);
    vec2 side = m.xy;
    vec3 from = vec3(side * 1.42, 0.2);
    // It bows round the orb the more, the higher it comes from: near the horizon it comes straight in.
    vec3 bend = vec3(side * 1.08 + vec2(-side.y, side.x) * 0.26 * side.y, 0.62);
    vec3 to = uLand[k].xyz * uShape.x;
    vec3 q = mix(mix(from, bend, e), mix(bend, to, e), e);
    float pk = 1.0 / (1.0 - q.z * 0.17);
    gl_Position = vec4(q.xy * pk * uView.xy + uAim.xy, 0.0, 1.0);
    float head = 1.0 - aSeed.z;
    float sink = 1.0 - 0.55 * smoothstep(0.82, 1.0, m.w);
    gl_PointSize = uView.z * m.z * (0.9 + 4.4 * head * head * head) * sink * pk;
    vColor = vec4(uMoteC[k], smoothstep(0.0, 0.2, m.w) * (0.12 + 0.88 * head * head) * uFx.w);
    vSoft = 1.0;
    return;
  }

  // Thinking: each latitude turns a little against its neighbours, and the turn travels.
  float swirl = uShape.z * 0.6 * sin(aPos.y * 3.4 - uPhase.z);
  vec3 n = rotY(aPos, uPhase.x + swirl);
  n = rotX(n, 0.34 + uAim.z * 0.22);

  float r = uShape.x;
  float glow = 0.0;
  float accent = 0.0;
  float fade = 1.0;
  float grow = 1.0;

  // Always: a slow drift, so no two seconds look the same.
  float t = uPhase.y;
  r += uShape.y * (sin(n.x * 3.1 + t * 1.3 + aSeed.x * 6.283) * sin(n.y * 2.7 - t) + 0.6 * sin(n.z * 4.3 + t * 0.7 + aSeed.w * 6.283));
  r -= uShape.z * 0.012 * cos(aPos.y * 3.4 - uPhase.z);

  // A recalled memory landed: a ring opens on the surface from where it touched, in its colour.
  vec3 tint = vec3(0.0);
  float tintK = 0.0;
  // The kind of work's own lines (below) burn a step brighter than the state's signal.
  float hotK = 0.0;
  if (uRecall > 0.5) {
    for (int k = 0; k < ${MOTES_MAX}; k++) {
      vec4 l = uLand[k];
      if (l.w < 0.0) continue;
      float d = acos(clamp(dot(n, l.xyz), -1.0, 1.0)) / PI;
      float fall = (1.0 - l.w) * (1.0 - l.w);
      float wave = exp(-pow((d - 0.015 - l.w * 0.3) / 0.032, 2.0)) * fall;
      float touch = exp(-pow(d / 0.05, 2.0)) * (1.0 - smoothstep(0.0, 0.4, l.w));
      r += 0.032 * wave + 0.02 * touch;
      glow += 0.9 * wave + 0.8 * touch;
      float w = max(wave, touch);
      if (w > tintK) { tintK = w; tint = uMoteC[k]; }
    }
  }

  // Listening: your voice arrives at the side facing you and runs round the sphere. It swells
  // toward you more than downward: the transcript sits right under the orb.
  vec3 ear = normalize(vec3(0.0, -0.25, 1.0));
  float dl = acos(clamp(dot(n, ear), -1.0, 1.0)) / PI;
  float heard = hist(dl * 1.15);
  float reach = 1.0 - dl * 0.8;
  r += uGate.x * heard * 0.22 * reach * (0.55 + 0.9 * aSeed.w);
  glow += uGate.x * heard * 0.7 * reach;
  accent = max(accent, uGate.x * heard * reach * 0.85);
  fade *= 1.0 - 0.35 * uGate.x * (1.0 - heard * reach);

  // Speaking: rings open from the centre of the face you see.
  float ds = acos(clamp(n.z, -1.0, 1.0)) / PI;
  float said = hist(ds * 1.7);
  r += uGate.y * (0.035 * uHist[0] + 0.16 * said * (1.0 - 0.6 * ds));
  glow += uGate.y * said * (1.0 - 0.5 * ds);
  fade *= 1.0 - 0.5 * uGate.y * (1.0 - said);

  // One pulse, pole to pole, for each step the agent finishes.
  if (uFx.y >= 0.0) {
    float band = smoothstep(0.11, 0.0, abs((1.0 - n.y) * 0.5 - uFx.y));
    r += 0.045 * band;
    glow += 0.9 * band;
  }
  // Idle: now and then a soft light crosses it.
  if (uFx.z >= 0.0) {
    float q = dot(n, normalize(vec3(0.7, 0.45, 0.55))) * 0.5 + 0.5;
    glow += 0.55 * smoothstep(0.16, 0.0, abs(q - uFx.z));
  }
  // Needs you: one tilted band, in the signal colour, swelling and settling.
  float belt = smoothstep(0.17, 0.02, abs(dot(n, normalize(vec3(0.3, 0.95, 0.1)))));
  accent = max(accent, uGate.z * belt);
  r += 0.022 * uGate.z * belt;

  // Reading the web: two meridians turn round it, a globe's lines.
  if (uAct.x > 0.001) {
    float lon = atan(n.x, n.z) - uAct.z * 6.2832;
    float line = smoothstep(0.09, 0.0, abs(sin(lon))) * sqrt(max(0.0, 1.0 - n.y * n.y));
    hotK = max(hotK, uAct.x * line * 0.75);
    glow += uAct.x * line * 0.45;
    grow *= 1.0 + 0.25 * uAct.x * line;
  }
  // Working on the screen: a thin line scans it from top to bottom, a faint wake above it.
  if (uAct.y > 0.001) {
    float dy = n.y - (1.12 - 2.24 * fract(uAct.z * 2.0));
    float edge = smoothstep(0.05, 0.0, abs(dy));
    float wake = 0.35 * step(0.0, dy) * smoothstep(0.3, 0.0, dy);
    hotK = max(hotK, uAct.y * edge * 0.8);
    accent = max(accent, uAct.y * wake);
    glow += uAct.y * (0.55 * edge + 0.4 * wake);
    grow *= 1.0 + 0.3 * uAct.y * edge;
    r += uAct.y * 0.015 * edge;
  }

  // Nothing leaves the orb's reserved circle (layout.js ORB_REACH): peaks above 1.1 are softened.
  if (r > 1.1) r = 1.1 + 0.07 * tanh((r - 1.1) / 0.07);
  vec3 p = n * r;

  // Error: it sags.
  p.y = p.y * (1.0 - 0.045 * uShape.w * (1.0 + n.y)) - 0.04 * uShape.w;

  // The cursor: nearby dots lean toward it, very slightly.
  vec3 toward = uPointer.xyz - p;
  p += toward * 0.11 * uPointer.w * exp(-dot(toward, toward) * 4.5);

  if (role >= 0.0 && role < 3.5) {
    // Working: this dot belongs to stream "role". While that stream is live it leaves the
    // surface and runs a thin orbit, head first, on the stream's own tilted plane.
    float k = clamp(uFx.x - role, 0.0, 1.0);
    k = k * k * (3.0 - 2.0 * k);
    if (k > 0.0) {
      float a = uPhase.w * (1.0 - 0.14 * role) + role * 2.3 - pow(aSeed.z, 1.6) * 3.0;
      vec3 o = vec3(cos(a), (aSeed.x - 0.5) * 0.02, sin(a)) * (uShape.x * 1.24 + 0.045 * role + (aSeed.w - 0.5) * 0.014);
      o = rotX(o, 0.42 + role * 1.05);
      o = rotY(o, role * 1.9 + 0.5);
      p = mix(p, o, k);
      // A tool: quicker sparks, brighter heads, shorter tails.
      grow = mix(1.0, 1.25 - 0.75 * aSeed.z, k) * (1.0 + 0.5 * uAct.w * k * pow(1.0 - aSeed.z, 4.0));
      fade = mix(1.0, 1.0 - (0.8 + 0.15 * uAct.w) * aSeed.z, k);
      accent = max(accent, k * (1.0 - aSeed.z) * (1.0 - aSeed.z));
      glow += k * (1.0 - aSeed.z) * 0.8;
    }
  }

  float persp = 1.0 / (1.0 - p.z * 0.17);
  gl_Position = vec4(p.xy * persp * uView.xy + uAim.xy, 0.0, 1.0);

  float depth = clamp(p.z * 0.5 + 0.5, 0.0, 1.0);
  float lit = depth * depth * (3.0 - 2.0 * depth);
  gl_PointSize = max(1.0, uView.z * (0.36 + 0.64 * lit) * persp * grow * (1.0 + 0.45 * min(glow, 1.0)));

  float alpha = mix(uAlpha.x, uAlpha.y, lit) * fade * uFx.w;
  alpha = clamp(alpha * (1.0 + 1.3 * glow), 0.0, 1.0);
  // Depth shading in the state's own pair, so it reads as a sphere in every colour.
  vec3 color = mix(uRim, uCore, clamp(lit + 0.5 * glow, 0.0, 1.0));
  color = mix(color, uSignal, clamp(accent, 0.0, 1.0));
  // A step past the signal, away from the rim: lighter on the dark ground, deeper on paper.
  vec3 hot = clamp(uSignal + (uSignal - uRim) * 0.45, 0.0, 1.0);
  color = mix(color, hot, clamp(hotK, 0.0, 1.0));
  color = mix(color, tint, clamp(tintK * 0.9, 0.0, 1.0));
  alpha = mix(alpha, max(alpha, 0.9 * fade * uFx.w), clamp(max(accent, hotK), 0.0, 1.0) * step(0.25, depth));
  vColor = vec4(color, alpha);
}
`;

export const FRAG = `#version 300 es
precision mediump float;
in vec4 vColor;
in float vSoft;
out vec4 outColor;
void main() {
  vec2 c = gl_PointCoord * 2.0 - 1.0;
  float d2 = dot(c, c);
  // A dot: a small soft disc. A mote: a bright core in a soft glow.
  float shape = mix(smoothstep(1.0, 0.45, d2), exp(-d2 * 4.5) * 0.5 + smoothstep(0.06, 0.0, d2) * 0.7, vSoft);
  float a = vColor.a * shape;
  outColor = vec4(vColor.rgb * a, a);
}
`;
