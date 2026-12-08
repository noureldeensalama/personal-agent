// The Brain engine: one canvas, five draw calls (the stars, the brain's
// surface, the links, what the agent knows, the signals' heads).
//
// PERFORMANCE BUDGET (an 8 GB laptop that swaps), after the orb's:
//   - WebGL2 point sprites and lines, no depth buffer, no antialias buffer, no
//     textures, no post-processing. At most 400 nodes and their links (drawn
//     instanced: one curve each, 12 segments, from 13 numbers), about 1,100
//     faint stars and 6,400 specks of the brain's surface, made once.
//   - The force layout (layout.js) runs one step a frame (about 1 ms at 400
//     nodes) while it settles, then stops for good; only then are the node and
//     link buffers re-sent, and otherwise only when what is lit changes.
//   - At rest it spins slowly by itself: JavaScript sends a few uniforms and the
//     signals' heads (64 numbers) a frame. No allocations in the loop.
//   - Frame rate from camera.js brainPolicy: 60 fps while settling, dragged,
//     coasting after a flick, zooming or flying to a node; 30 at rest; 20 when
//     the window is not focused; STOPPED (no rAF) while the window is hidden or
//     minimised. prefers-reduced-motion: settled before the first frame, no
//     spin, no coasting, no drift or signals, flights are cuts, and a frame is
//     drawn only when something changes.
//   - DPR capped at 2. Canvas 2D fallback with the same projection when WebGL2
//     is missing.
//   - `?brainstats=1` shows fps and frame time (Brain.jsx reads `stats`).
import { createLoop } from '../../stage/orb/policy.js';
import { rgb, paletteFor } from '../../stage/orb/palette.js';
import { KINDS, kindColor, toModel, highlight } from './model.js';
import { createLayout, settle, step } from './layout.js';
import { stars } from './stars.js';
import { dust } from './shape.js';
import {
  createCamera, viewOf, project, projectAll, pick, zoomToward, panBy, easeCamera, brainPolicy, sizeScale, fitSphere,
  orbit, createInertia, fling, coast, aimAt, flyTarget, tween, REST, IDLE_RATE, IDLE_AFTER, ORBIT, ZOOM_MIN, ZOOM_MAX,
  createDragTracker, rubber, createSpring, springTo,
} from './camera.js';
import {
  NODE_VERT, NODE_FRAG, LINK_VERT, LINK_FRAG, STAR_VERT, STAR_FRAG, DUST_VERT, DUST_FRAG, NODE_STRIDE, LINK_STRIDE,
  LINK_SEGMENTS, SIGNALS, RECALLS, SPARK, DRIFT, BEND, SKY,
} from './shaders.js';

export const DPR_CAP = 2;
const FLASH_MS = 700;
export const RECALL_MS = 2000;
const SIGNAL_GAP = [420, 1000];       // a signal every second or so
const COMET_R = 3.1;                  // a signal's head, CSS px
const FLY_MS = 750;                   // a click's flight to the node
const TURN_MS = 1600;                 // turning gently toward something the agent just recalled
const KEY_MS = 220;                   // an arrow key's turn
const IDLE_EASE = 900;                // the idle spin's ease in, ms
const HOVER_MS = 140;                 // how quickly a hovered node brightens and its neighbours lift
const BREATH_S = 6;                   // one slow breath of the whole brain, seconds
const BREATH = 0.035;                 // how deep: a few percent of size and glow
const RUBBER_HOLD_MS = 180;           // after the last zoom input, a stretched zoom springs back to its limit
const CASCADE = 0.45;                 // the chance a signal that lands fires on along another link
const CASCADE_DEPTH = 3;

// The scene's own colours, from the tokens (tokens.css): the accent ring is the orb's idle ink (--orb-from on the
// dark ground, --orb-to on paper, read from the page by palette.js); the stars are the text colour, the surface
// specks the violet end of the gradient, the depth haze the raised surface (--bg-raised).
const THEMES = {
  dark: { spark: '#E6FFFB', star: '#E8ECF5', starA: 0.85, dust: '#A78BFA', dustA: 0.8, haze: '#1A2440', hazeK: 1, additive: true },
  light: { spark: '#4C1D95', star: '#5B6478', starA: 0.28, dust: '#7C3AED', dustA: 0.5, haze: '#EEF2F8', hazeK: 0.8, additive: false },
};

function compile(gl, type, source) {
  const shader = gl.createShader(type);
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(shader);
    gl.deleteShader(shader);
    throw new Error(`brain shader: ${log}`);
  }
  return shader;
}

function program(gl, vert, frag, names) {
  const p = gl.createProgram();
  gl.attachShader(p, compile(gl, gl.VERTEX_SHADER, vert));
  gl.attachShader(p, compile(gl, gl.FRAGMENT_SHADER, frag));
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(`brain program: ${gl.getProgramInfoLog(p)}`);
  const u = {};
  for (const name of names) u[name] = gl.getUniformLocation(p, name);
  return { p, u };
}

const COMMON_U = ['uCam', 'uView', 'uTime', 'uFeel', 'uHaze', 'uKinds', 'uAccent', 'uLook'];

function glRenderer(canvas) {
  const gl = canvas.getContext('webgl2', { alpha: true, antialias: false, depth: false, stencil: false, premultipliedAlpha: true, powerPreference: 'low-power', preserveDrawingBuffer: false });
  if (!gl) return null;
  const nodes = program(gl, NODE_VERT, NODE_FRAG, [...COMMON_U, 'uFlash', 'uFlashK', 'uRecall', 'uRecallK', 'uSpark']);
  const links = program(gl, LINK_VERT, LINK_FRAG, [...COMMON_U, 'uSig', 'uSigP', 'uSigD', 'uSpark']);
  const sky = program(gl, STAR_VERT, STAR_FRAG, [...COMMON_U, 'uSky', 'uStar']);
  const surface = program(gl, DUST_VERT, DUST_FRAG, [...COMMON_U, 'uDust']);
  const F = 4;

  function pointVao(stride) {
    const vao = gl.createVertexArray();
    const buf = gl.createBuffer();
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, stride * F, 0);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 4, gl.FLOAT, false, stride * F, 12);
    gl.enableVertexAttribArray(2);
    gl.vertexAttribPointer(2, 1, gl.FLOAT, false, stride * F, 28);
    return { vao, buf, cap: 0, count: 0 };
  }
  const nodeV = pointVao(NODE_STRIDE);
  const cometV = pointVao(NODE_STRIDE);

  // Links: a static strip of t values per vertex, and one instance per link.
  const linkVao = gl.createVertexArray();
  const tBuf = gl.createBuffer();
  const instBuf = gl.createBuffer();
  gl.bindVertexArray(linkVao);
  const ts = new Float32Array(LINK_SEGMENTS * 2);
  for (let s = 0; s < LINK_SEGMENTS; s += 1) { ts[s * 2] = s / LINK_SEGMENTS; ts[s * 2 + 1] = (s + 1) / LINK_SEGMENTS; }
  gl.bindBuffer(gl.ARRAY_BUFFER, tBuf);
  gl.bufferData(gl.ARRAY_BUFFER, ts, gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 1, gl.FLOAT, false, 4, 0);
  gl.bindBuffer(gl.ARRAY_BUFFER, instBuf);
  for (const [loc, size, offset] of [[1, 3, 0], [2, 3, 12], [3, 4, 24], [4, 2, 40], [5, 1, 48]]) {
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, size, gl.FLOAT, false, LINK_STRIDE * F, offset);
    gl.vertexAttribDivisor(loc, 1);
  }
  let linkCap = 0;
  let linkCount = 0;

  const starVao = gl.createVertexArray();
  const starBuf = gl.createBuffer();
  gl.bindVertexArray(starVao);
  gl.bindBuffer(gl.ARRAY_BUFFER, starBuf);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 20, 0);
  gl.enableVertexAttribArray(1);
  gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 20, 12);
  let starCount = 0;

  const dustVao = gl.createVertexArray();
  const dustBuf = gl.createBuffer();
  gl.bindVertexArray(dustVao);
  gl.bindBuffer(gl.ARRAY_BUFFER, dustBuf);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 28, 0);
  gl.enableVertexAttribArray(1);
  gl.vertexAttribPointer(1, 1, gl.FLOAT, false, 28, 12);
  gl.enableVertexAttribArray(2);
  gl.vertexAttribPointer(2, 3, gl.FLOAT, false, 28, 16);
  let dustCount = 0;
  gl.bindVertexArray(null);

  gl.disable(gl.DEPTH_TEST);
  gl.enable(gl.BLEND);
  gl.clearColor(0, 0, 0, 0);
  let look = null;

  function common(u, f) {
    gl.uniform4f(u.uCam, f.cam.yaw, f.cam.pitch, f.cam.panX, f.cam.panY);
    gl.uniform4f(u.uView, f.cam.zoom, f.clipX, f.clipY, f.dpr);
    gl.uniform2f(u.uTime, f.time, f.motion);
    gl.uniform4f(u.uFeel, f.hover, f.breath, look.hazeK, 0);
    gl.uniform3fv(u.uHaze, look.haze);
    gl.uniform2f(u.uLook, look.light, f.lit);
  }
  function upload(v, data, n) {
    v.count = n;
    if (!n) return;
    gl.bindBuffer(gl.ARRAY_BUFFER, v.buf);
    if (data.length > v.cap) { gl.bufferData(gl.ARRAY_BUFFER, data, gl.DYNAMIC_DRAW); v.cap = data.length; }
    else gl.bufferSubData(gl.ARRAY_BUFFER, 0, data, 0, n * NODE_STRIDE);
  }

  return {
    kind: 'webgl2',
    setLook(next) {
      look = next;
      for (const prog of [nodes, links, sky, surface]) {
        gl.useProgram(prog.p);
        gl.uniform3fv(prog.u.uKinds, look.kinds);
        gl.uniform3fv(prog.u.uAccent, look.accent);
      }
      gl.useProgram(nodes.p);
      gl.uniform3fv(nodes.u.uSpark, look.spark);
      gl.useProgram(links.p);
      gl.uniform3fv(links.u.uSpark, look.spark);
      gl.useProgram(sky.p);
      gl.uniform3fv(sky.u.uStar, look.star);
      gl.useProgram(surface.p);
      gl.uniform4f(surface.u.uDust, look.dust[0], look.dust[1], look.dust[2], look.dustA);
      // Dark: light adds up (rgb), coverage is ordinary. Paper: ordinary alpha.
      if (look.additive) gl.blendFuncSeparate(gl.ONE, gl.ONE, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      else gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    },
    setStars(s) {
      const data = new Float32Array(s.n * 5);
      for (let i = 0; i < s.n; i += 1) {
        data.set([s.dir[i * 3], s.dir[i * 3 + 1], s.dir[i * 3 + 2], s.size[i], s.twinkle[i]], i * 5);
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, starBuf);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      starCount = s.n;
    },
    setDust(d) {
      const n = d.glow.length;
      const data = new Float32Array(n * 7);
      for (let i = 0; i < n; i += 1) {
        data[i * 7] = d.pos[i * 3];
        data[i * 7 + 1] = d.pos[i * 3 + 1];
        data[i * 7 + 2] = d.pos[i * 3 + 2];
        data[i * 7 + 3] = d.glow[i];
        data[i * 7 + 4] = d.normal[i * 3];
        data[i * 7 + 5] = d.normal[i * 3 + 1];
        data[i * 7 + 6] = d.normal[i * 3 + 2];
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, dustBuf);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      dustCount = n;
    },
    setNodes(data, n) { upload(nodeV, data, n); },
    setComets(data, n) { upload(cometV, data, n); },
    setLinks(data, count) {
      linkCount = count;
      if (!count) return;
      gl.bindBuffer(gl.ARRAY_BUFFER, instBuf);
      if (data.length > linkCap) { gl.bufferData(gl.ARRAY_BUFFER, data, gl.DYNAMIC_DRAW); linkCap = data.length; }
      else gl.bufferSubData(gl.ARRAY_BUFFER, 0, data, 0, count * LINK_STRIDE);
    },
    resize(w, h) { gl.viewport(0, 0, w, h); },
    draw(f) {
      gl.clear(gl.COLOR_BUFFER_BIT);
      if (!look) return;
      if (starCount) {
        gl.useProgram(sky.p);
        common(sky.u, f);
        gl.uniform4f(sky.u.uSky, SKY.radius, SKY.dist, f.motion, look.starA);
        gl.bindVertexArray(starVao);
        gl.drawArrays(gl.POINTS, 0, starCount);
      }
      if (dustCount) {
        gl.useProgram(surface.p);
        common(surface.u, f);
        gl.bindVertexArray(dustVao);
        gl.drawArrays(gl.POINTS, 0, dustCount);
      }
      if (linkCount) {
        gl.useProgram(links.p);
        common(links.u, f);
        gl.uniform1fv(links.u.uSig, f.sig);
        gl.uniform1fv(links.u.uSigP, f.sigP);
        gl.uniform1fv(links.u.uSigD, f.sigD);
        gl.bindVertexArray(linkVao);
        gl.drawArraysInstanced(gl.LINES, 0, LINK_SEGMENTS * 2, linkCount);
      }
      if (nodeV.count || cometV.count) {
        gl.useProgram(nodes.p);
        common(nodes.u, f);
        gl.uniform1fv(nodes.u.uFlash, f.flash);
        gl.uniform1fv(nodes.u.uFlashK, f.flashK);
        gl.uniform1fv(nodes.u.uRecall, f.recall);
        gl.uniform1fv(nodes.u.uRecallK, f.recallK);
        if (nodeV.count) { gl.bindVertexArray(nodeV.vao); gl.drawArrays(gl.POINTS, 0, nodeV.count); }
        if (cometV.count) { gl.bindVertexArray(cometV.vao); gl.drawArrays(gl.POINTS, 0, cometV.count); }
      }
      gl.bindVertexArray(null);
    },
    lost: () => gl.isContextLost(),
    destroy() {
      for (const b of [nodeV.buf, cometV.buf, tBuf, instBuf, starBuf, dustBuf]) gl.deleteBuffer(b);
      for (const v of [nodeV.vao, cometV.vao, linkVao, starVao, dustVao]) gl.deleteVertexArray(v);
      for (const prog of [nodes, links, sky, surface]) gl.deleteProgram(prog.p);
      gl.getExtension('WEBGL_lose_context')?.loseContext();
    },
  };
}

// The same picture in plain canvas calls, for a machine without WebGL2: the
// same projection, the links as curves, a softer glow, the stars as specks.
function canvasRenderer(canvas) {
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  let look = null;
  let nodeData = null;
  let nodeCount = 0;
  let linkData = null;
  let linkCount = 0;
  let cometData = null;
  let cometCount = 0;
  let sky = null;
  let brainDust = null;
  let w = 0;
  let h = 0;
  const p = [0, 0, 0];
  const q = [0, 0, 0];
  const c = [0, 0, 0];
  const css = (col, i, a) => `rgba(${Math.round(col[i] * 255)},${Math.round(col[i + 1] * 255)},${Math.round(col[i + 2] * 255)},${a})`;
  return {
    kind: 'canvas2d',
    setLook(next) { look = next; },
    setStars(s) { sky = s; },
    setDust(d) { brainDust = d; },
    setNodes(data, n) { nodeData = data; nodeCount = n; },
    setComets(data, n) { cometData = data; cometCount = n; },
    setLinks(data, count) { linkData = data; linkCount = count; },
    resize(nw, nh) { w = nw; h = nh; },
    draw(f) {
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.globalAlpha = 1;
      ctx.clearRect(0, 0, w, h);
      if (!look) return;
      ctx.setTransform(f.dpr, 0, 0, f.dpr, 0, 0);
      const view = f.view;
      if (sky) {
        ctx.fillStyle = css(look.star, 0, 1);
        const cy = Math.cos(f.cam.yaw);
        const sy = Math.sin(f.cam.yaw);
        const cp = Math.cos(f.cam.pitch);
        const sp = Math.sin(f.cam.pitch);
        const grow = f.cam.zoom ** 0.2 * view.unit;
        for (let i = 0; i < sky.n; i += 1) {
          const x = sky.dir[i * 3] * SKY.radius;
          const y = sky.dir[i * 3 + 1] * SKY.radius;
          const z = sky.dir[i * 3 + 2] * SKY.radius;
          const x1 = cy * x + sy * z;
          const z1 = cy * z - sy * x;
          const y2 = cp * y - sp * z1;
          const z2 = sp * y + cp * z1;
          const behind = Math.max(0, Math.min(1, (0.3 - z2 / SKY.radius) / 0.65));
          if (behind <= 0) continue;
          const k = SKY.dist / (SKY.dist - z2);
          const s = 0.8 + 1.8 * sky.size[i];
          ctx.globalAlpha = look.starA * (0.22 + 0.78 * sky.size[i]) * behind;
          ctx.fillRect(view.cx + x1 * k * grow - s / 2, view.cy - y2 * k * grow - s / 2, s, s);
        }
        ctx.globalAlpha = 1;
      }
      if (brainDust) {
        // The brain's surface: the same rim light as the shader, as small squares.
        ctx.fillStyle = css(look.dust, 0, 1);
        const cy = Math.cos(f.cam.yaw);
        const sy = Math.sin(f.cam.yaw);
        const cp = Math.cos(f.cam.pitch);
        const sp = Math.sin(f.cam.pitch);
        const { pos, glow, normal } = brainDust;
        for (let i = 0; i < glow.length; i += 1) {
          project(f.cam, view, pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2], p);
          const nz1 = cy * normal[i * 3 + 2] - sy * normal[i * 3];
          const facing = sp * normal[i * 3 + 1] + cp * nz1;
          const rim = 1 - Math.abs(facing);
          const near = Math.max(0.25, Math.min(1, (p[2] - 0.76) / 0.62));
          ctx.globalAlpha = Math.min(1, look.dustA * glow[i] * glow[i] * (0.6 + 0.7 * rim * rim) * near * (facing < 0 ? 0.12 : 1));
          ctx.fillRect(p[0] - 0.7, p[1] - 0.7, 1.4, 1.4);
        }
        ctx.globalAlpha = 1;
      }
      ctx.lineWidth = 1 / f.dpr;
      for (let k = 0; k < linkCount; k += 1) {
        const o = k * LINK_STRIDE;
        const mx = (linkData[o] + linkData[o + 3]) / 2;
        const my = (linkData[o + 1] + linkData[o + 4]) / 2;
        const mz = (linkData[o + 2] + linkData[o + 5]) / 2;
        project(f.cam, view, linkData[o], linkData[o + 1], linkData[o + 2], p);
        project(f.cam, view, linkData[o + 3], linkData[o + 4], linkData[o + 5], q);
        project(f.cam, view, mx * (1 - BEND * 2), my * (1 - BEND * 2), mz * (1 - BEND * 2), c);
        const state = linkData[o + 11];
        const kind = linkData[o + 6] * 3;
        ctx.strokeStyle = state > 0.5 ? css(look.accent, 0, 0.75) : css(look.kinds, kind, state < -0.5 ? 0.03 : 0.16 * (0.35 + 0.65 * linkData[o + 12]));
        ctx.beginPath();
        ctx.moveTo(p[0], p[1]);
        ctx.quadraticCurveTo(c[0], c[1], q[0], q[1]);
        ctx.stroke();
      }
      const dot = (data, count, glow) => {
        for (let i = 0; i < count; i += 1) {
          const o = i * NODE_STRIDE;
          project(f.cam, view, data[o], data[o + 1], data[o + 2], p);
          const state = data[o + 6];
          const kind = data[o + 4] * 3;
          const ring = data[o + 7] >= 0 && f.recall.includes(data[o + 7]) ? 1 : 0;
          const r = data[o + 3] * sizeScale(p[2], f.cam.zoom) * (state > 1.5 ? 1.3 : 1);
          const a = (state < -0.5 ? 0.2 : 1) * Math.max(0.28, Math.min(1, (p[2] - 0.76) / 0.62));
          ctx.fillStyle = css(look.kinds, kind, a * glow);
          ctx.beginPath();
          ctx.arc(p[0], p[1], r * 2.4, 0, 6.2832);
          ctx.fill();
          ctx.fillStyle = state > 1.5 ? css(look.accent, 0, a) : css(look.kinds, kind, a);
          ctx.beginPath();
          ctx.arc(p[0], p[1], r, 0, 6.2832);
          ctx.fill();
          if (ring) {
            ctx.strokeStyle = css(look.spark, 0, 0.9);
            ctx.beginPath();
            ctx.arc(p[0], p[1], r * 2.2, 0, 6.2832);
            ctx.stroke();
          }
        }
      };
      dot(nodeData, nodeCount, look.light ? 0.08 : 0.16);
      if (cometData) dot(cometData, cometCount, 0.3);
    },
    lost: () => false,
    destroy() {},
  };
}

function lookOf(theme) {
  const light = theme === 'light';
  const t = THEMES[light ? 'light' : 'dark'];
  const kinds = new Float32Array((KINDS.length + 1) * 3);
  KINDS.forEach((k, i) => kinds.set(rgb(kindColor(k, theme)), i * 3));
  kinds.set(rgb(t.spark), SPARK * 3);
  return {
    light: light ? 1 : 0, kinds, additive: t.additive, starA: t.starA, dustA: t.dustA, hazeK: t.hazeK,
    accent: Float32Array.from(rgb(paletteFor(theme).idle.ink)), spark: Float32Array.from(rgb(t.spark)), star: Float32Array.from(rgb(t.star)),
    dust: Float32Array.from(rgb(t.dust)), haze: Float32Array.from(rgb(t.haze)),
  };
}

function mulberry(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6D2B79F5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const seedOf = i => (i * 0.6180339887) % 1;
const PAN_KEYS = Object.freeze(['yaw', 'pitch', 'panX', 'panY']);

export function createBrain(canvas, opts = {}) {
  const raf = opts.raf || (fn => requestAnimationFrame(fn));
  const caf = opts.caf || (id => cancelAnimationFrame(id));
  const clock = opts.now || (() => performance.now());
  let renderer = null;
  if (!opts.forceCanvas) {
    try { renderer = glRenderer(canvas); } catch (error) { console.warn(String(error)); renderer = null; }
  }
  if (!renderer) renderer = canvasRenderer(canvas);
  if (!renderer) return null;

  const SKYDUST = stars();
  const SURFACE = dust();
  const surfaceN = SURFACE.glow.length;
  let model = toModel(null);
  let layout = createLayout(model);
  let lit = highlight(model, {});
  let focus = { hover: -1, selected: -1, query: null };
  let nodeData = new Float32Array(0);
  let linkData = new Float32Array(0);
  const cometData = new Float32Array(SIGNALS * NODE_STRIDE);
  let projected = new Float32Array(0);
  let projectedFor = '';
  let theme = opts.theme === 'light' ? 'light' : 'dark';
  let cssW = 0;
  let cssH = 0;
  let dpr = 1;
  let view = viewOf(1, 1);
  // `cam` is where the pan is going (eased) and the zoom is going (sprung); `shown` is what is drawn. A turn (a
  // drag, a flick, the idle spin, a flight) moves both at once.
  const cam = { ...createCamera(), ...REST };
  const shown = { ...cam };
  const spin = createInertia();
  const zoomSpring = createSpring(cam.zoom);
  let zoomGoal = cam.zoom;           // where the pinch or wheel has asked to go, before the rubber band
  let zoomAnchor = null;             // the point zoomed about, for the spring back
  let lastZoomAt = -Infinity;
  let flight = null;
  let arrive = null;
  let dragging = false;
  let tracker = createDragTracker();
  let hoverK = 0;                    // the hover's ease, 0..1
  let lastTouch = -Infinity;
  let idle = 0;
  let touched = false;               // the camera was moved by hand: no more framing it
  let positionsDirty = true;
  let stateDirty = true;
  let moving = false;
  let coasting = false;
  let destroyed = false;
  const rand = mulberry(29);
  const signals = Array.from({ length: SIGNALS }, () => ({ edge: -1, dir: 1, at: 0, ms: 1, to: -1, depth: 0 }));
  const flashes = Array.from({ length: SIGNALS }, () => ({ node: -1, at: 0 }));
  const recalls = Array.from({ length: RECALLS }, () => ({ node: -1, at: 0 }));
  let recallTimer = 0;
  let nextSignal = 0;
  const env = { visible: true, shown: true, focused: true, reducedMotion: false };
  const stats = { kind: renderer.kind, fps: 0, ms: 0, frames: 0, nodes: 0, links: 0, stars: SKYDUST.n, surface: surfaceN, signals: 0, cascades: 0, recalls: 0, policy: 'stopped', settled: true, steps: 0 };
  let fpsAt = 0;
  let fpsFrames = 0;
  let lastRc = '';
  // Everything a frame hands the renderer, reused.
  const f = {
    cam: shown, view, clipX: 1, clipY: 1, dpr: 1, time: 0, motion: 1, lit: 0, hover: 0, breath: 1,
    sig: new Float32Array(SIGNALS).fill(-1), sigP: new Float32Array(SIGNALS), sigD: new Float32Array(SIGNALS).fill(1),
    flash: new Float32Array(SIGNALS).fill(-1), flashK: new Float32Array(SIGNALS),
    recall: new Float32Array(RECALLS).fill(-1), recallK: new Float32Array(RECALLS),
  };

  renderer.setLook(lookOf(theme));
  renderer.setStars(SKYDUST);
  renderer.setDust(SURFACE);

  function writeNodes() {
    const { n } = model;
    if (nodeData.length < n * NODE_STRIDE) nodeData = new Float32Array(n * NODE_STRIDE);
    const pos = layout.pos;
    for (let i = 0; i < n; i += 1) {
      const o = i * NODE_STRIDE;
      nodeData[o] = pos[i * 3];
      nodeData[o + 1] = pos[i * 3 + 1];
      nodeData[o + 2] = pos[i * 3 + 2];
      nodeData[o + 3] = model.radius[i];
      nodeData[o + 4] = model.kind[i];
      nodeData[o + 5] = seedOf(i);
      nodeData[o + 6] = lit.node[i];
      nodeData[o + 7] = i;
    }
    renderer.setNodes(nodeData, n);
  }

  function writeLinks() {
    const { e } = model;
    if (linkData.length < e * LINK_STRIDE) linkData = new Float32Array(e * LINK_STRIDE);
    const pos = layout.pos;
    for (let k = 0; k < e; k += 1) {
      const a = model.edges[k * 2];
      const b = model.edges[k * 2 + 1];
      const o = k * LINK_STRIDE;
      linkData[o] = pos[a * 3];
      linkData[o + 1] = pos[a * 3 + 1];
      linkData[o + 2] = pos[a * 3 + 2];
      linkData[o + 3] = pos[b * 3];
      linkData[o + 4] = pos[b * 3 + 1];
      linkData[o + 5] = pos[b * 3 + 2];
      linkData[o + 6] = model.kind[a];
      linkData[o + 7] = model.kind[b];
      linkData[o + 8] = seedOf(a);
      linkData[o + 9] = seedOf(b);
      linkData[o + 10] = k;
      linkData[o + 11] = lit.edge[k * 2];
      linkData[o + 12] = model.strength[k];
    }
    renderer.setLinks(linkData, e);
  }

  const busy = () => !layout.settled || moving || dragging || coasting || !!flight;

  function applyPolicy() {
    if (destroyed) return;
    const policy = brainPolicy({ ...env, busy: busy() });
    loop.setPolicy(policy);
    stats.policy = policy.mode === 'live' ? `${policy.fps} fps` : policy.mode;
  }

  // From inside a frame the policy changes after it: the loop's tick re-arms itself when draw returns, and a
  // change made during draw would arm it a second time (two frame chains).
  let policyQueued = false;
  function policyAfterFrame() {
    if (policyQueued) return;
    policyQueued = true;
    Promise.resolve().then(() => { policyQueued = false; applyPolicy(); });
  }

  // It was touched: the idle spin stops at once (it eases back in only after IDLE_AFTER of leaving it be).
  const touch = () => { lastTouch = clock(); idle = 0; };

  // The zoom's target is set (a fit, a reset): the spring takes it from where it is drawn.
  function setZoom(z) {
    cam.zoom = z;
    zoomGoal = z;
    springTo(zoomSpring, z);
    if (env.reducedMotion) { zoomSpring.value = z; zoomSpring.velocity = 0; shown.zoom = z; }
  }

  // Frame the whole brain for any angle, unless the camera was moved by hand. Reduced motion: at once.
  function frame(force = false) {
    if (touched && !force) return;
    const z = fitSphere({ ...cam }, SURFACE.pos, surfaceN, view).zoom;
    cam.panX = 0;
    cam.panY = 0;
    setZoom(z);
    if (env.reducedMotion) Object.assign(shown, cam);
    else moving = true;
  }

  /** Fly the drawn camera to `to` (a cut with reduced motion); `done` runs when it is there. */
  function fly(to, ms, done = null) {
    spin.yaw = 0;
    spin.pitch = 0;
    coasting = false;
    if (env.reducedMotion || ms <= 0) {
      Object.assign(shown, to);
      Object.assign(cam, to);
      flight = null;
      if (done) Promise.resolve().then(done);
    } else {
      flight = tween(shown, to, ms);
      arrive = done;
    }
    applyPolicy();
    loop.invalidate();
  }

  // Where a point of a link is, as the shader puts it (drift, then the curve toward the centre).
  const da = [0, 0, 0];
  const db = [0, 0, 0];
  function drifted(i, t, out) {
    const s = seedOf(i);
    const on = f.motion * DRIFT;
    out[0] = layout.pos[i * 3] + on * Math.sin(t * 0.37 + s * 6.283);
    out[1] = layout.pos[i * 3 + 1] + on * Math.sin(t * 0.31 + s * 4.7 + 1.3);
    out[2] = layout.pos[i * 3 + 2] + on * Math.sin(t * 0.29 + s * 3.1 + 2.1);
    return out;
  }

  function fire(edge, dir, now, depth = 0) {
    if (edge < 0 || edge >= model.e) return;
    const slot = signals.find(s => s.edge < 0) || signals.reduce((a, b) => (a.at < b.at ? a : b));
    const a = model.edges[edge * 2];
    const b = model.edges[edge * 2 + 1];
    const len = Math.hypot(layout.pos[a * 3] - layout.pos[b * 3], layout.pos[a * 3 + 1] - layout.pos[b * 3 + 1], layout.pos[a * 3 + 2] - layout.pos[b * 3 + 2]);
    slot.edge = edge;
    slot.dir = dir;
    slot.at = now;
    slot.ms = Math.max(750, Math.min(1700, 650 + len * 800));
    slot.to = dir > 0 ? b : a;
    slot.depth = depth;
    stats.signals += 1;
  }

  // The link between two nodes, or -1 (a lookup made once per graph).
  let pairs = null;
  function edgeBetween(a, b) {
    if (!pairs) {
      pairs = new Map();
      for (let k = 0; k < model.e; k += 1) pairs.set(`${model.edges[k * 2]}:${model.edges[k * 2 + 1]}`, k);
    }
    return pairs.get(`${a}:${b}`) ?? pairs.get(`${b}:${a}`) ?? -1;
  }

  /** Signals out along up to `most` of node i's links. */
  function fireFrom(i, most, now) {
    let sent = 0;
    for (let k = 0; k < model.e && sent < most; k += 1) {
      const a = model.edges[k * 2];
      const b = model.edges[k * 2 + 1];
      if (a === i || b === i) { fire(k, a === i ? 1 : -1, now); sent += 1; }
    }
  }

  function signalStep(now) {
    // A finished signal lights the node it reached.
    for (const s of signals) {
      if (s.edge < 0 || now - s.at < s.ms) continue;
      const slot = flashes.find(x => x.node < 0) || flashes.reduce((a, b) => (a.at < b.at ? a : b));
      slot.node = s.to;
      slot.at = now;
      // Neural firing: now and then the node a signal reached fires on along another of its links, a short chain.
      const from = s.to;
      const came = s.edge;
      s.edge = -1;
      if (s.depth < CASCADE_DEPTH && rand() < CASCADE) {
        const out = model.neighbours[from];
        if (out.length > 1) {
          for (let tries = 0; tries < 4; tries += 1) {
            const j = out[Math.floor(rand() * out.length)];
            const k = edgeBetween(from, j);
            if (k >= 0 && k !== came) { fire(k, model.edges[k * 2] === from ? 1 : -1, now, s.depth + 1); stats.cascades += 1; break; }
          }
        }
      }
    }
    if (model.e > 0 && now >= nextSignal && !dragging) {
      // Among the links, now and then one carries a signal; a link that names something more often.
      if (nextSignal > 0) {
        let k = Math.floor(rand() * model.e);
        if (model.strength[k] < 1 && rand() < 0.6) k = Math.floor(rand() * model.e);
        fire(k, rand() < 0.5 ? 1 : -1, now);
      }
      nextSignal = now + SIGNAL_GAP[0] + rand() * (SIGNAL_GAP[1] - SIGNAL_GAP[0]);
    }
    let heads = 0;
    const t = f.time;
    for (let s = 0; s < SIGNALS; s += 1) {
      const sig = signals[s];
      if (sig.edge < 0) { f.sig[s] = -1; continue; }
      const k = Math.min(1, (now - sig.at) / sig.ms);
      const along = sig.dir > 0 ? k : 1 - k;
      f.sig[s] = sig.edge;
      f.sigP[s] = along;
      f.sigD[s] = sig.dir;
      // The comet's head, on the same curve the shader draws.
      drifted(model.edges[sig.edge * 2], t, da);
      drifted(model.edges[sig.edge * 2 + 1], t, db);
      const o = heads * NODE_STRIDE;
      for (let c = 0; c < 3; c += 1) {
        const ctrl = ((da[c] + db[c]) / 2) * (1 - BEND);
        cometData[o + c] = (1 - along) * (1 - along) * da[c] + 2 * along * (1 - along) * ctrl + along * along * db[c];
      }
      cometData[o + 3] = COMET_R * (0.7 + 0.3 * Math.sin(Math.PI * k));
      cometData[o + 4] = SPARK;
      cometData[o + 5] = 0;
      cometData[o + 6] = 0;
      cometData[o + 7] = -1;
      heads += 1;
    }
    renderer.setComets(cometData, heads);
    for (let s = 0; s < SIGNALS; s += 1) {
      const fl = flashes[s];
      const k = fl.node < 0 ? 1 : (now - fl.at) / FLASH_MS;
      if (k >= 1) { fl.node = -1; f.flash[s] = -1; f.flashK[s] = 0; continue; }
      f.flash[s] = fl.node;
      f.flashK[s] = Math.sin(k * Math.PI);
    }
  }

  function recallStep(now) {
    for (let s = 0; s < RECALLS; s += 1) {
      const r = recalls[s];
      const k = r.node < 0 ? 1 : (now - r.at) / RECALL_MS;
      if (k >= 1) { r.node = -1; f.recall[s] = -1; f.recallK[s] = 0; continue; }
      f.recall[s] = r.node;
      // A still brain shows the ring whole until it is over; otherwise it fades as it widens.
      f.recallK[s] = env.reducedMotion ? 1 : 1 - k;
    }
  }

  function draw(now, dt) {
    if (destroyed || renderer.lost()) return;
    const t0 = stats.frames % 30 === 0 ? clock() : 0;
    const ms = dt || 16;
    if (!layout.settled) {
      // One step a frame (two when frames come slowly), so it settles in the same few seconds at 30 fps.
      step(layout, model);
      if (dt > 25) step(layout, model);
      positionsDirty = true;
      if (layout.settled) { stats.settled = true; stats.steps = layout.steps; frame(); policyAfterFrame(); }
    }
    if (positionsDirty || stateDirty) {
      writeNodes();
      writeLinks();
      positionsDirty = false;
      stateDirty = false;
    }
    const was = { moving, coasting, flying: !!flight };
    if (flight) {
      if (!flight.step(shown, ms)) {
        flight = null;
        Object.assign(cam, shown);
        const done = arrive;
        arrive = null;
        if (done) Promise.resolve().then(done);
      } else Object.assign(cam, shown);
      // A flight carries the zoom itself: the spring rests where the flight has it.
      zoomGoal = cam.zoom;
      zoomSpring.value = shown.zoom;
      zoomSpring.target = cam.zoom;
      zoomSpring.velocity = 0;
    } else if (!dragging) {
      coasting = !env.reducedMotion && coast(shown, spin, ms);
      if (coasting) { cam.yaw = shown.yaw; cam.pitch = shown.pitch; }
    }
    // A zoom held past a limit by the rubber band springs back once the push stops.
    if (!flight && (zoomGoal > ZOOM_MAX || zoomGoal < ZOOM_MIN) && now - lastZoomAt > RUBBER_HOLD_MS) {
      zoomGoal = Math.max(ZOOM_MIN, Math.min(ZOOM_MAX, zoomGoal));
      const at = zoomAnchor || { x: view.cx, y: view.cy };
      zoomToward(cam, view, zoomGoal, at.x, at.y);
      springTo(zoomSpring, cam.zoom);
      moving = true;
    }
    if (env.reducedMotion) { Object.assign(shown, cam); zoomSpring.value = cam.zoom; zoomSpring.velocity = 0; moving = false; }
    else {
      // The pan and the turn glide; the zoom springs, with a soft overshoot.
      const gliding = easeCamera(shown, cam, ms, PAN_KEYS);
      springTo(zoomSpring, cam.zoom);
      const springing = !flight && zoomSpring.step(ms);
      if (!flight) shown.zoom = zoomSpring.value;
      moving = gliding || springing;
    }
    // Hover magnetism eases in (and out), so the bloom and the neighbours' lift are a motion, not a switch.
    const hoverWant = focus.hover >= 0 ? 1 : 0;
    hoverK = env.reducedMotion ? hoverWant : hoverK + (hoverWant - hoverK) * (1 - Math.exp(-ms / HOVER_MS));
    if (Math.abs(hoverK - hoverWant) < 0.002) hoverK = hoverWant;
    f.hover = focus.hover >= 0 ? hoverK : 1;
    // The brain breathes: a very slow few-percent swell of size and glow (none with reduced motion).
    f.breath = env.reducedMotion ? 1 : 1 + BREATH * Math.sin(((now / 1000) * 2 * Math.PI) / BREATH_S);
    // At rest it spins slowly by itself; it waits while it is being touched (and a few seconds after), while
    // something is pointed at or open, and never with reduced motion. It eases in rather than lurching.
    const want = !env.reducedMotion && !dragging && !coasting && !flight && focus.hover < 0 && focus.selected < 0
      && now - lastTouch > IDLE_AFTER ? 1 : 0;
    idle += (want - idle) * (1 - Math.exp(-ms / IDLE_EASE));
    if (idle > 0.001) { shown.yaw += (IDLE_RATE * idle * ms) / 1000; cam.yaw = shown.yaw; }
    if (was.moving !== moving || was.coasting !== coasting || was.flying !== !!flight) policyAfterFrame();
    f.cam = shown;
    f.view = view;
    f.clipX = (view.unit * 2) / Math.max(1, cssW);
    f.clipY = (view.unit * 2) / Math.max(1, cssH);
    f.dpr = dpr;
    f.time = env.reducedMotion ? 0 : (now / 1000) % 100000;
    f.motion = env.reducedMotion ? 0 : 1;
    f.lit = lit.focus >= 0 || (focus.query && focus.query.count >= 0) ? 1 : 0;
    if (env.reducedMotion) { f.sig.fill(-1); f.flash.fill(-1); renderer.setComets(cometData, 0); } else signalStep(now);
    recallStep(now);
    renderer.draw(f);
    const key = `${shown.yaw.toFixed(5)}|${shown.pitch.toFixed(5)}|${shown.panX.toFixed(5)}|${shown.panY.toFixed(5)}|${shown.zoom.toFixed(5)}|${layout.steps}`;
    if (key !== lastRc) { lastRc = key; opts.onView?.(); }
    stats.frames += 1;
    fpsFrames += 1;
    if (t0) stats.ms = clock() - t0;
    if (now - fpsAt >= 1000) { stats.fps = Math.round((fpsFrames * 1000) / Math.max(1, now - fpsAt)); fpsAt = now; fpsFrames = 0; }
  }

  const loop = createLoop({ draw, raf, caf, wantsFrame: () => false });

  function ensureProjected() {
    const key = `${lastRc}|${model.n}`;
    if (projectedFor === key && projected.length === model.n * 3) return;
    if (projected.length !== model.n * 3) projected = new Float32Array(model.n * 3);
    projectAll(shown, view, layout.pos, model.n, projected);
    projectedFor = key;
  }

  function relight() {
    lit = highlight(model, focus, lit);
    stateDirty = true;
    loop.invalidate();
  }

  const onLost = e => { e.preventDefault(); };
  const onRestored = () => { if (!destroyed) { renderer.setLook(lookOf(theme)); renderer.setStars(SKYDUST); positionsDirty = true; loop.invalidate(); } };
  canvas.addEventListener?.('webglcontextlost', onLost);
  canvas.addEventListener?.('webglcontextrestored', onRestored);

  return {
    stats,
    get kind() { return renderer.kind; },
    get model() { return model; },
    get settled() { return layout.settled; },
    get running() { return loop.running; },
    /** The camera as drawn now (a copy). */
    get camera() { return { ...shown }; },
    /** The feel as drawn now: the hover's ease (0..1) and the breath (about 1). */
    get feel() { return { hover: f.hover, breath: f.breath }; },
    /** Where every node is, in the cloud's coordinates (a test reads it). */
    get layout() { return layout; },
    /** The core's memory_graph (or a model.js model of it). Known nodes keep their places. */
    setGraph(graph, from = null) {
      const next = graph && Array.isArray(graph.ids) && graph.kind ? graph : toModel(graph);
      const prevLayout = model.n ? layout : from?.layout || null;
      if (!model.n && from?.camera) {
        Object.assign(cam, from.camera);
        Object.assign(shown, from.camera);
        zoomGoal = cam.zoom;
        zoomSpring.value = cam.zoom;
        zoomSpring.target = cam.zoom;
        touched = from.touched !== false;
      }
      const keep = id => (id >= 0 && id < model.n ? model.ids[id] : '');
      const was = { hover: keep(focus.hover), selected: keep(focus.selected) };
      model = next;
      layout = createLayout(model, prevLayout);
      if (env.reducedMotion) settle(layout, model);
      focus = { hover: model.index.get(was.hover) ?? -1, selected: model.index.get(was.selected) ?? -1, query: null };
      lit = highlight(model, focus);
      for (const s of signals) s.edge = -1;
      for (const x of flashes) x.node = -1;
      for (const r of recalls) r.node = -1;
      pairs = null;
      stats.nodes = model.n;
      stats.links = model.e;
      stats.settled = layout.settled;
      positionsDirty = true;
      projectedFor = '';
      if (layout.settled) frame();
      applyPolicy();
      loop.invalidate();
      return model;
    },
    setTheme(next) {
      theme = next === 'light' ? 'light' : 'dark';
      renderer.setLook(lookOf(theme));
      loop.invalidate();
    },
    /** CSS size of the canvas and the device pixel ratio. */
    resize(w, h, devicePixelRatio = 1) {
      cssW = Math.max(1, w);
      cssH = Math.max(1, h);
      dpr = Math.max(1, Math.min(DPR_CAP, devicePixelRatio || 1));
      const pw = Math.round(cssW * dpr);
      const ph = Math.round(cssH * dpr);
      if (canvas.width !== pw) canvas.width = pw;
      if (canvas.height !== ph) canvas.height = ph;
      renderer.resize(pw, ph);
      view = viewOf(cssW, cssH);
      projectedFor = '';
      frame();
      if (moving) applyPolicy();
      loop.invalidate();
    },
    /** visible / shown / focused / reducedMotion: any subset. */
    setEnv(patch) {
      const wasReduced = env.reducedMotion;
      Object.assign(env, patch);
      if (env.reducedMotion && !wasReduced) {
        if (!layout.settled) { settle(layout, model); stats.settled = true; positionsDirty = true; frame(); }
        spin.yaw = 0;
        spin.pitch = 0;
        coasting = false;
        if (flight) { while (flight.step(shown, 1000)); flight = null; Object.assign(cam, shown); }
        Object.assign(shown, cam);
        moving = false;
      }
      applyPolicy();
      loop.invalidate();
    },
    /** What is lit: the hovered node, the selected one, a search (model.js matchQuery). */
    setFocus(patch) {
      const next = { ...focus, ...patch };
      if (next.hover === focus.hover && next.selected === focus.selected && next.query === focus.query) return;
      const newHover = next.hover >= 0 && next.hover !== focus.hover;
      focus = next;
      // Pointing at something, or opening it, holds the cloud still at once.
      if (focus.hover >= 0 || focus.selected >= 0) idle = 0;
      relight();
      // A node under the pointer sends signals out along its links: its neighbours light up along them.
      if (newHover && !env.reducedMotion) fireFrom(next.hover, 4, clock());
    },
    get focus() { return focus; },
    pickAt(x, y) {
      ensureProjected();
      return pick(projected, model.radius, model.n, x, y, shown.zoom);
    },
    /** Where a node is on screen now (CSS px) and its drawn radius. */
    screenOf(i) {
      if (!(i >= 0 && i < model.n)) return null;
      const out = project(shown, view, layout.pos[i * 3], layout.pos[i * 3 + 1], layout.pos[i * 3 + 2], [0, 0, 0]);
      return { x: out[0], y: out[1], r: model.radius[i] * sizeScale(out[2], shown.zoom), k: out[2] };
    },
    /** The cloud was taken hold of: it stops coasting, flying and spinning. */
    dragStart() {
      dragging = true;
      touched = true;
      touch();
      spin.yaw = 0;
      spin.pitch = 0;
      coasting = false;
      flight = null;
      arrive = null;
      tracker = createDragTracker();
      applyPolicy();
      loop.invalidate();
    },
    /** A drag of (dx, dy) CSS px turns it (left/right) and tilts it (up/down). */
    orbitBy(dx, dy) {
      touch();
      orbit(cam, dx, dy);
      shown.yaw = cam.yaw;
      shown.pitch = cam.pitch;
      tracker.add(clock(), dx, dy);
      loop.invalidate();
    },
    /** A drag of (dx, dy) CSS px moves the view instead (two fingers, shift or the right button). */
    panDrag(dx, dy) {
      touch();
      touched = true;
      panBy(cam, view, dx, dy);
      shown.panX = cam.panX;
      shown.panY = cam.panY;
      loop.invalidate();
    },
    /** Let go: the drag's last 80 ms set the flick, which eases out; a pause before letting go is no flick. */
    dragEnd() {
      dragging = false;
      const v = tracker.velocity(clock());
      touch();
      if (!env.reducedMotion) fling(spin, v.x, v.y);
      coasting = Math.hypot(spin.yaw, spin.pitch) > 0;
      tracker = createDragTracker();
      applyPolicy();
      loop.invalidate();
    },
    /**
     * Zoom by `factor` about (x, y) CSS px. It springs there with a soft overshoot; pushed past a limit it gives a
     * little like a rubber band and springs back on release. With reduced motion it is a cut, inside the limits.
     */
    zoomBy(factor, x = view.cx, y = view.cy) {
      touch();
      const now = clock();
      zoomGoal = env.reducedMotion ? Math.max(ZOOM_MIN, Math.min(ZOOM_MAX, zoomGoal * factor)) : zoomGoal * factor;
      zoomAnchor = { x, y };
      lastZoomAt = now;
      zoomToward(cam, view, rubber(zoomGoal), x, y);
      touched = true;
      moving = true;
      applyPolicy();
      loop.invalidate();
    },
    /** Move the view by (dx, dy) CSS px, eased (the keyboard). */
    panStep(dx, dy) {
      touch();
      panBy(cam, view, dx, dy);
      touched = true;
      moving = true;
      applyPolicy();
      loop.invalidate();
    },
    /** Turn by (dx, dy) as a drag of that many px would, in a short glide (the arrow keys). */
    orbitStep(dx, dy) {
      touch();
      const to = { ...shown, yaw: cam.yaw, pitch: cam.pitch, zoom: cam.zoom, panX: cam.panX, panY: cam.panY };
      orbit(to, dx, dy);
      fly(to, KEY_MS);
    },
    /** Fly to node i: turned to face you, in the middle, closer. `done` runs when it is there. */
    flyTo(i, done = null) {
      if (!(i >= 0 && i < model.n)) { if (done) done(); return; }
      touch();
      touched = true;
      fly(flyTarget(shown, layout.pos[i * 3], layout.pos[i * 3 + 1], layout.pos[i * 3 + 2], 2.2), FLY_MS, done);
    },
    /** Back to the first view: the rest angle, the whole brain framed; it keeps framing until it is moved. */
    reset() {
      touch();
      touched = false;
      const to = { ...shown, ...REST, panX: 0, panY: 0, zoom: fitSphere({ ...shown }, SURFACE.pos, surfaceN, view).zoom };
      zoomGoal = to.zoom;
      fly(to, 600);
    },
    /**
     * The agent just used these memories (node ids, recall.js): each one rings, signals run out along its links, and
     * when the cloud is not being touched it turns gently toward the first. Ids not on the map are ignored.
     * -> how many were found.
     */
    recall(ids) {
      const found = [];
      for (const id of ids || []) {
        const i = model.index.get(id);
        if (i !== undefined && !found.includes(i)) found.push(i);
      }
      if (!found.length) return 0;
      const now = clock();
      for (const i of found.slice(0, RECALLS)) {
        const slot = recalls.find(r => r.node < 0 || r.node === i) || recalls.reduce((a, b) => (a.at < b.at ? a : b));
        slot.node = i;
        slot.at = now;
        if (!env.reducedMotion) fireFrom(i, 4, now);
      }
      stats.recalls += found.length;
      const free = !dragging && !coasting && !flight && focus.hover < 0 && focus.selected < 0 && now - lastTouch > IDLE_AFTER;
      if (free && !env.reducedMotion) {
        const i = found[0];
        const aim = aimAt(shown.yaw, layout.pos[i * 3], layout.pos[i * 3 + 1], layout.pos[i * 3 + 2]);
        // A gentle turn: halfway to facing it, the zoom and pan left as they are.
        fly({ ...shown, yaw: shown.yaw + (aim.yaw - shown.yaw) * 0.85, pitch: shown.pitch + (aim.pitch - shown.pitch) * 0.6 }, TURN_MS);
      }
      // A still brain is drawn once with the rings, and once more when they are over.
      clearTimeout(recallTimer);
      recallTimer = setTimeout(() => { if (!destroyed) loop.invalidate(); }, RECALL_MS + 20);
      applyPolicy();
      loop.invalidate();
      return found.length;
    },
    /** The orbit's px-to-radians, for a caller that turns by keys. */
    get orbitPerPx() { return ORBIT; },
    get zoom() { return cam.zoom; },
    /** Where everything is and where the camera is, to come back to (setGraph's `from`). */
    snapshot() {
      return { layout: { ids: model.ids, pos: Float32Array.from(layout.pos) }, camera: { ...shown }, touched };
    },
    destroy() {
      destroyed = true;
      clearTimeout(recallTimer);
      loop.stop();
      canvas.removeEventListener?.('webglcontextlost', onLost);
      canvas.removeEventListener?.('webglcontextrestored', onRestored);
      renderer.destroy();
    },
  };
}
