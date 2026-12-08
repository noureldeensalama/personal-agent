// The orb engine: one canvas, one draw call.
//
// PERFORMANCE BUDGET (it has to stay cheap on an 8 GB laptop that swaps):
//   - WebGL2 point sprites, ONE drawArrays per frame, no post-processing, no
//     depth buffer, no antialias buffer, no textures. About 3,500 dots.
//   - All motion is in the vertex shader. JavaScript does a fixed amount of
//     arithmetic per frame (a dozen uniforms) and never loops over dots.
//   - No allocations in the frame loop: every array below is made once.
//   - Device pixel ratio is capped at 2; the backing store follows the orb's
//     on-screen size (a small orb beside a panel costs a small canvas).
//   - Frame rate comes from policy.js: 60 fps while listening, thinking,
//     working, speaking or blending; 30 fps idle; 12 fps asleep;
//     and the loop is STOPPED (no rAF) while the window is hidden, occluded
//     or minimised, or another view is up. With prefers-reduced-motion the
//     sphere is still and only cross-fades between state looks.
//   - Canvas 2D fallback (900 dots, the same motion in plain JS) when WebGL2
//     is missing or its context is lost and cannot be restored.
//   - `?orbdebug=1` shows frame time and fps (Orb.jsx reads `engine.stats`).
//   - Colour: one core + rim pair per state (palette.js), cross-faded in
//     JavaScript (nine numbers a frame, only while a fade runs) and shaded
//     across the sphere in the shader.
//   - The inner life (../inner.js): a recall's motes are 36 more vertices,
//     drawn in the same call and only while one flies; its ripples and the
//     kind of work are a few uniforms, zero at rest. A recall raises the
//     rate to 60 fps for its two or three seconds and no longer; with
//     prefers-reduced-motion it plays no motes at all.
import { buildDots, withMotes, dotCount, DOTS_FALLBACK, STREAMS_MAX } from './lattice.js';
import { createOrbMachine, KEYS } from './states.js';
import { createLoop, framePolicy } from './policy.js';
import { createColorFade, paletteState, refreshTokens, colorsOf } from './palette.js';
import { VERT, FRAG, HIST } from './shaders.js';
import { MOTES_MAX, sampleRecall, recallEnds } from '../inner.js';

export const DPR_CAP = 2;
// The canvas is this many orb diameters across, so streams and ripples have room.
export const BOX = 1.6;
const K = Object.fromEntries(KEYS.map((k, i) => [k, i]));
const HIST_EVERY = 1000 / 30;
const PULSE_MS = 900;
const SHIMMER_MS = 2600;
const NEEDS_EVERY = 4600;
const NEEDS_MS = 2000;
// The kind of work: how fast its look comes and goes (per second), and how fast its scan and meridians turn.
const ACT_EASE = 4;
const ACT_RATE = 0.25;
// Under reduced motion the scan and the meridians are drawn still, here.
const ACT_STILL = 0.16;
const ACTIVITY = { tool: [0, 0, 1], web: [1, 0, 0], screen: [0, 1, 0] };

// How opaque the back and the front of the sphere are, per theme.
const ALPHA = { dark: [0.26, 0.96], light: [0.24, 0.94] };

function compile(gl, type, source) {
  const shader = gl.createShader(type);
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(shader);
    gl.deleteShader(shader);
    throw new Error(`orb shader: ${log}`);
  }
  return shader;
}

function glRenderer(canvas) {
  const gl = canvas.getContext('webgl2', { alpha: true, antialias: false, depth: false, stencil: false, premultipliedAlpha: true, powerPreference: 'low-power', preserveDrawingBuffer: false });
  if (!gl) return null;
  const program = gl.createProgram();
  gl.attachShader(program, compile(gl, gl.VERTEX_SHADER, VERT));
  gl.attachShader(program, compile(gl, gl.FRAGMENT_SHADER, FRAG));
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(`orb program: ${gl.getProgramInfoLog(program)}`);
  gl.useProgram(program);
  const u = {};
  for (const name of ['uPhase', 'uShape', 'uGate', 'uFx', 'uView', 'uAim', 'uPointer', 'uHist', 'uCore', 'uRim', 'uSignal', 'uAlpha', 'uAct', 'uMote', 'uLand', 'uMoteC', 'uRecall']) u[name] = gl.getUniformLocation(program, name);
  const vao = gl.createVertexArray();
  gl.bindVertexArray(vao);
  const posBuf = gl.createBuffer();
  const seedBuf = gl.createBuffer();
  gl.disable(gl.DEPTH_TEST);
  gl.enable(gl.BLEND);
  gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  gl.clearColor(0, 0, 0, 0);
  let count = 0;
  let extra = 0;
  // The moment's uniforms are sent while it plays, and once more when it ends.
  let moment = false;

  return {
    kind: 'webgl2',
    setDots(dots) {
      count = dots.n;
      extra = dots.extra || 0;
      gl.bindBuffer(gl.ARRAY_BUFFER, posBuf);
      gl.bufferData(gl.ARRAY_BUFFER, dots.pos, gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, seedBuf);
      gl.bufferData(gl.ARRAY_BUFFER, dots.seeds, gl.STATIC_DRAW);
      gl.enableVertexAttribArray(1);
      gl.vertexAttribPointer(1, 4, gl.FLOAT, false, 0, 0);
    },
    /** c: core rgb, rim rgb, signal rgb (nine numbers); alpha: [back, front]. */
    setColors(c, alpha) {
      gl.uniform3f(u.uCore, c[0], c[1], c[2]);
      gl.uniform3f(u.uRim, c[3], c[4], c[5]);
      gl.uniform3f(u.uSignal, c[6], c[7], c[8]);
      gl.uniform2f(u.uAlpha, alpha[0], alpha[1]);
    },
    resize(w, h) { gl.viewport(0, 0, w, h); },
    draw(f) {
      gl.uniform4f(u.uPhase, f.rot, f.flow, f.swirlT, f.orbit);
      gl.uniform4f(u.uShape, f.radius, f.noise, f.swirl, f.squash);
      gl.uniform3f(u.uGate, f.listen, f.speak, f.needs);
      gl.uniform4f(u.uFx, f.streams, f.pulse, f.shimmer, f.dim);
      gl.uniform3f(u.uView, f.rx, f.ry, f.dot);
      gl.uniform3f(u.uAim, 0, f.offY, f.lean);
      gl.uniform4f(u.uPointer, f.px, f.py, f.pz, f.pk);
      gl.uniform1fv(u.uHist, f.hist);
      gl.uniform4f(u.uAct, f.web, f.screen, f.scan, f.tool);
      const playing = f.motes > 0 || f.recall > 0;
      if (playing || moment) {
        gl.uniform4fv(u.uMote, f.mote);
        gl.uniform4fv(u.uLand, f.land);
        gl.uniform3fv(u.uMoteC, f.moteC);
        gl.uniform1f(u.uRecall, f.recall);
        moment = playing;
      }
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.drawArrays(gl.POINTS, 0, count + (f.motes > 0 ? extra : 0));
    },
    lost: () => gl.isContextLost(),
    destroy() {
      gl.deleteBuffer(posBuf);
      gl.deleteBuffer(seedBuf);
      gl.deleteVertexArray(vao);
      gl.deleteProgram(program);
      gl.getExtension('WEBGL_lose_context')?.loseContext();
    },
  };
}

// The same motion as the shader, per dot, in JavaScript. Only used when WebGL2
// is not there; 900 dots keeps it inside the same budget.
function canvasRenderer(canvas) {
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  let dots = null;
  let alphas = ALPHA.dark;
  let w = 0;
  let h = 0;
  const css = (c, i) => `rgb(${Math.round(c[i] * 255)},${Math.round(c[i + 1] * 255)},${Math.round(c[i + 2] * 255)})`;
  // Until the first setColors: the idle pair (palette.js).
  const idle = colorsOf('idle', 'dark');
  let near = css(idle, 0);
  let far = css(idle, 3);
  let accent = css(idle, 6);
  const histAt = (hist, d) => {
    const f = Math.max(0, Math.min(1, d)) * (HIST - 1);
    const i = Math.floor(f);
    const j = Math.min(i + 1, HIST - 1);
    return hist[i] + (hist[j] - hist[i]) * (f - i);
  };
  return {
    kind: 'canvas2d',
    setDots(next) { dots = next; },
    setColors(c, alpha) { alphas = alpha; near = css(c, 0); far = css(c, 3); accent = css(c, 6); },
    resize(nw, nh) { w = nw; h = nh; },
    draw(f) {
      ctx.clearRect(0, 0, w, h);
      if (!dots) return;
      const { pos, seeds, n } = dots;
      const sx = f.rx * w * 0.5;
      const sy = f.ry * h * 0.5;
      const cx = w * 0.5;
      const cy = h * 0.5 - f.offY * h * 0.5;
      const tilt = 0.34 + f.lean * 0.22;
      const ct = Math.cos(tilt);
      const st = Math.sin(tilt);
      for (let i = 0; i < n; i += 1) {
        const ax = pos[i * 3];
        const ay = pos[i * 3 + 1];
        const az = pos[i * 3 + 2];
        const s0 = seeds[i * 4];
        const role = seeds[i * 4 + 1];
        const sz = seeds[i * 4 + 2];
        const s3 = seeds[i * 4 + 3];
        const a = f.rot + f.swirl * 0.6 * Math.sin(ay * 3.4 - f.swirlT);
        const ca = Math.cos(a);
        const sa = Math.sin(a);
        const x1 = ca * ax + sa * az;
        const z1 = ca * az - sa * ax;
        let x = x1;
        let y = ct * ay - st * z1;
        let z = st * ay + ct * z1;
        let r = f.radius + f.noise * (Math.sin(x * 3.1 + f.flow * 1.3 + s0 * 6.283) * Math.sin(y * 2.7 - f.flow) + 0.6 * Math.sin(z * 4.3 + f.flow * 0.7 + s3 * 6.283));
        let glow = 0;
        let acc = 0;
        let fade = 1;
        if (f.listen > 0.001) {
          const dl = Math.acos(Math.max(-1, Math.min(1, -0.2425 * y + 0.9701 * z))) / Math.PI;
          const heard = histAt(f.hist, dl * 1.15);
          r += f.listen * heard * 0.22 * (1 - dl * 0.8) * (0.55 + 0.9 * s3);
          glow += f.listen * heard * 0.7 * (1 - dl * 0.8);
          acc = f.listen * heard * (1 - dl * 0.8) * 0.85;
        }
        if (f.speak > 0.001) {
          const ds = Math.acos(Math.max(-1, Math.min(1, z))) / Math.PI;
          const said = histAt(f.hist, ds * 1.7);
          r += f.speak * (0.035 * f.hist[0] + 0.16 * said * (1 - 0.6 * ds));
          glow += f.speak * said * (1 - 0.5 * ds);
          fade *= 1 - 0.5 * f.speak * (1 - said);
        }
        if (f.pulse >= 0) {
          const band = Math.max(0, 1 - Math.abs((1 - y) * 0.5 - f.pulse) / 0.11);
          r += 0.045 * band;
          glow += 0.9 * band;
        }
        if (f.needs > 0.001) {
          const belt = Math.max(0, 1 - Math.abs(0.3 * x + 0.95 * y + 0.1 * z) / 0.16);
          acc = Math.max(acc, f.needs * belt);
        }
        if (f.web > 0.001) {
          const line = Math.max(0, 1 - Math.abs(Math.sin(Math.atan2(x, z) - f.scan * 6.2832)) / 0.07) * Math.sqrt(Math.max(0, 1 - y * y));
          acc = Math.max(acc, f.web * line * 0.8);
          glow += f.web * line * 0.35;
        }
        if (f.screen > 0.001) {
          const dy = y - (1.12 - 2.24 * ((f.scan * 2) % 1));
          const line = Math.max(0, 1 - Math.abs(dy) / 0.035) + (dy > 0 ? 0.3 * Math.max(0, 1 - dy / 0.25) : 0);
          acc = Math.max(acc, f.screen * Math.min(1, line) * 0.85);
          glow += f.screen * line * 0.45;
        }
        if (f.recall > 0) {
          for (let k = 0; k < MOTES_MAX; k += 1) {
            const age = f.land[k * 4 + 3];
            if (age < 0) continue;
            const d = Math.acos(Math.max(-1, Math.min(1, x * f.land[k * 4] + y * f.land[k * 4 + 1] + z * f.land[k * 4 + 2]))) / Math.PI;
            const wave = Math.exp(-(((d - 0.015 - age * 0.3) / 0.032) ** 2)) * (1 - age) * (1 - age);
            r += 0.032 * wave;
            glow += 0.9 * wave;
            acc = Math.max(acc, wave);
          }
        }
        if (r > 1.1) r = 1.1 + 0.07 * Math.tanh((r - 1.1) / 0.07);
        x *= r; y *= r; z *= r;
        y = y * (1 - 0.045 * f.squash * (1 + y / (r || 1))) - 0.04 * f.squash;
        if (role >= 0 && role < STREAMS_MAX) {
          const k = Math.max(0, Math.min(1, f.streams - role));
          if (k > 0) {
            const an = f.orbit * (1 - 0.14 * role) + role * 2.3 - sz ** 1.6 * 3.0;
            const rr = f.radius * 1.24 + 0.045 * role;
            const ox = Math.cos(an) * rr;
            const oz0 = Math.sin(an) * rr;
            const t2 = 0.42 + role * 1.05;
            const oy = -Math.sin(t2) * oz0;
            const oz = Math.cos(t2) * oz0;
            x += (ox - x) * k; y += (oy - y) * k; z += (oz - z) * k;
            fade = 1 - 0.8 * sz * k;
            acc = Math.max(acc, k * (1 - sz) * (1 - sz));
          }
        }
        const persp = 1 / (1 - z * 0.17);
        const depth = Math.max(0, Math.min(1, z * 0.5 + 0.5));
        const lit = depth * depth * (3 - 2 * depth);
        const size = Math.max(1, f.dot * (0.42 + 0.7 * lit) * persp) * 0.5;
        const alpha = Math.min(1, (alphas[0] + (alphas[1] - alphas[0]) * lit) * fade * f.dim * (1 + 1.3 * glow));
        ctx.globalAlpha = alpha;
        ctx.fillStyle = acc > 0.4 ? accent : lit > 0.5 ? near : far;
        ctx.beginPath();
        ctx.arc(cx + x * persp * sx, cy - y * persp * sy, size, 0, 6.2832);
        ctx.fill();
      }
      // A recall's motes: a head and two fading dots behind it, on the shader's path.
      if (f.motes > 0) {
        for (let k = 0; k < MOTES_MAX; k += 1) {
          const m = k * 4;
          if (f.mote[m + 3] < 0) continue;
          ctx.fillStyle = `rgb(${Math.round(f.moteC[k * 3] * 255)},${Math.round(f.moteC[k * 3 + 1] * 255)},${Math.round(f.moteC[k * 3 + 2] * 255)})`;
          const ax = f.mote[m];
          const ay = f.mote[m + 1];
          const bx = ax * 1.08 - ay * 0.26 * ay;
          const by = ay * 1.08 + ax * 0.26 * ay;
          const lx = f.land[m] * f.radius;
          const ly = f.land[m + 1] * f.radius;
          for (let j = 0; j < 3; j += 1) {
            const t = f.mote[m + 3] - j * 0.07;
            if (t < 0) break;
            const e = t * t * (2 - t);
            const px = (1 - e) * (1 - e) * ax * 1.42 + 2 * e * (1 - e) * bx + e * e * lx;
            const py = (1 - e) * (1 - e) * ay * 1.42 + 2 * e * (1 - e) * by + e * e * ly;
            ctx.globalAlpha = Math.min(1, f.mote[m + 3] / 0.2) * (1 - j * 0.35) * f.dim;
            ctx.beginPath();
            ctx.arc(cx + px * sx, cy - py * sy, f.dot * (1.4 - j * 0.35), 0, 6.2832);
            ctx.fill();
          }
        }
      }
      ctx.globalAlpha = 1;
    },
    lost: () => false,
    destroy() {},
  };
}

export function createOrb(canvas, opts = {}) {
  const raf = opts.raf || (fn => requestAnimationFrame(fn));
  const caf = opts.caf || (id => cancelAnimationFrame(id));
  const clock = opts.now || (() => performance.now());
  const setTimer = opts.setTimer || ((fn, ms) => setTimeout(fn, ms));
  const clearTimer = opts.clearTimer || (id => clearTimeout(id));
  // A recalled memory's colour, [r, g, b] 0..1, for a Brain kind and a theme (Orb.jsx passes the Brain's legend).
  const kindColor = opts.kindColor || (() => colorsOf('idle', theme).slice(6, 9));
  let renderer = null;
  if (!opts.forceCanvas) {
    try { renderer = glRenderer(canvas); } catch (error) { console.warn(String(error)); renderer = null; }
  }
  if (!renderer) renderer = canvasRenderer(canvas);
  if (!renderer) return null;

  const machine = createOrbMachine(opts.state || 'idle');
  let theme = opts.theme === 'light' ? 'light' : 'dark';
  const colors = createColorFade(paletteState(machine.state), theme);
  let colorsDue = true;
  const blending = now => machine.blending(now) || colors.blending(now);
  const look = new Float32Array(KEYS.length);
  const hist = new Float32Array(HIST);
  // Everything a frame sends to the renderer, reused every frame.
  const f = {
    rot: 0.6, flow: 0, swirlT: 0, orbit: 0, radius: 1, noise: 0, swirl: 0, squash: 0, listen: 0, speak: 0, needs: 0, streams: 0, pulse: -1, shimmer: -1, dim: 1, rx: 0.5, ry: 0.5, dot: 4, offY: 0, lean: 0, px: 0, py: 0, pz: 1, pk: 0, hist,
    // The inner life: the kind of work (eased 0..1 each) and its phase; a recall's motes and ripples.
    web: 0, screen: 0, tool: 0, scan: ACT_STILL, motes: 0, recall: 0,
    mote: new Float32Array(MOTES_MAX * 4).fill(-1), land: new Float32Array(MOTES_MAX * 4).fill(-1), moteC: new Float32Array(MOTES_MAX * 3),
  };
  // What the world tells the orb between frames. Plain numbers, written by Orb.jsx.
  const signals = { level: 0, voice: 0, sampleVoice: null, streams: 0, pointerX: 0, pointerY: 0, pointerOn: false };
  const env = { visible: true, shown: true, focused: true, reducedMotion: false, moving: false };
  const stats = { ms: 0, fps: 0, frames: 0, kind: renderer.kind, dots: 0, policy: 'stopped', px: 0, ambients: 0, moments: 0, motes: 0, activity: '' };
  // The recall playing: its moment (inner.js, on the window's clock), the offset to this engine's clock, and when it ends here.
  let burst = null;
  let burstOffset = 0;
  let burstUntil = 0;
  // The kind of work it is doing: what web, screen and tool ease toward.
  const act = [0, 0, 0];

  let breathT = 0;
  let histAcc = 0;
  let pulseAt = -1;
  let pulseQueue = 0;
  let ambientDue = false;
  let shimmerAt = -1;
  let nextShimmer = 0;
  let needsT = 0;
  let cssSize = 0;
  let diameter = 0;
  let scale = 1;
  let dpr = 1;
  let dotsFor = 0;
  let fpsAt = 0;
  let fpsFrames = 0;
  let destroyed = false;

  function draw(now, dt) {
    if (renderer.lost()) return;
    const t0 = stats.frames % 30 === 0 ? performance.now() : 0;
    const L = machine.sample(now, look);
    // The colour moves only while a cross-fade runs (and once after it lands).
    const fading = colors.blending(now);
    if (fading || colorsDue) {
      renderer.setColors(colors.sample(now), ALPHA[theme]);
      colorsDue = fading;
    }
    const s = dt / 1000;
    f.rot += s * L[K.spin];
    f.flow += s * L[K.flow];
    f.swirlT += s * 1.5;
    // A tool sends the streams round quicker; the web and the screen calm them so their own look leads.
    f.orbit += s * 1.7 * (1 + 0.9 * f.tool - 0.3 * (f.web + f.screen));
    breathT += s * (0.5 + L[K.flow]);
    f.radius = L[K.radius] * (1 + L[K.breath] * Math.sin(breathT));
    f.noise = L[K.noise];
    f.swirl = L[K.swirl];
    f.squash = L[K.squash];
    f.listen = L[K.listen];
    f.speak = L[K.speak];
    f.dim = L[K.dim];
    f.lean = L[K.lean];
    // Listening tips the sphere toward you; it does not drop toward the words under it.
    f.offY = 0;

    // The level's recent past, 30 samples a second: the ripple is this, laid over the sphere.
    if (signals.sampleVoice) signals.voice = signals.sampleVoice(now);
    histAcc += dt;
    if (histAcc >= HIST_EVERY) {
      histAcc = histAcc > HIST_EVERY * 3 ? 0 : histAcc - HIST_EVERY;
      hist.copyWithin(1, 0, HIST - 1);
      const live = Math.max(L[K.listen] * signals.level, L[K.speak] * signals.voice);
      hist[0] = hist[1] + (live - hist[1]) * 0.7;
    }

    // Streams arrive and leave one at a time.
    const wantStreams = L[K.work] * Math.min(STREAMS_MAX, Math.max(1, signals.streams));
    f.streams += (wantStreams - f.streams) * Math.min(1, s * 4);
    if (f.streams < 0.002) f.streams = 0;

    if (pulseAt < 0 && pulseQueue > 0) { pulseQueue -= 1; pulseAt = now; }
    if (pulseAt >= 0) {
      const k = (now - pulseAt) / PULSE_MS;
      f.pulse = k >= 1 ? -1 : -0.12 + k * 1.24;
      if (k >= 1) pulseAt = -1;
    } else f.pulse = -1;

    // Idle only: a rare soft light. Never while anything else is being said.
    const calm = machine.state === 'idle' && !machine.blending(now);
    if (shimmerAt < 0 && calm && now > nextShimmer) {
      if (nextShimmer > 0) shimmerAt = now;
      nextShimmer = now + 9000 + ((now * 7) % 6000);
    }
    // The world changed: the same light, once, whatever the orb is doing (never stacked).
    if (ambientDue && shimmerAt < 0) { shimmerAt = now; ambientDue = false; nextShimmer = Math.max(nextShimmer, now + 9000); }
    if (shimmerAt >= 0) {
      const k = (now - shimmerAt) / SHIMMER_MS;
      f.shimmer = k >= 1 ? -1 : -0.2 + k * 1.4;
      if (k >= 1) shimmerAt = -1;
    } else f.shimmer = -1;

    // Needs you: swell, settle, wait. Slow enough that it is never a flash.
    needsT = L[K.needs] > 0.001 ? needsT + dt : 0;
    const beat = (needsT % NEEDS_EVERY) / NEEDS_MS;
    f.needs = L[K.needs] * (env.reducedMotion ? 0.8 : beat < 1 ? Math.sin(beat * Math.PI) ** 2 : 0);

    const want = signals.pointerOn ? 1 : 0;
    f.pk += (want - f.pk) * Math.min(1, s * 6);
    if (signals.pointerOn) {
      const px = signals.pointerX;
      const py = signals.pointerY;
      const d2 = px * px + py * py;
      f.px = px; f.py = py; f.pz = d2 < 1 ? Math.sqrt(1 - d2) : 0;
    }

    // The kind of work eases in and out; still, it is shown at once and does not move.
    const ease = env.reducedMotion ? 1 : Math.min(1, s * ACT_EASE);
    f.web += (act[0] - f.web) * ease;
    f.screen += (act[1] - f.screen) * ease;
    f.tool += (act[2] - f.tool) * ease;
    if (f.web < 0.002) f.web = 0;
    if (f.screen < 0.002) f.screen = 0;
    if (f.tool < 0.002) f.tool = 0;
    f.scan = env.reducedMotion ? ACT_STILL : (f.scan + s * ACT_RATE) % 1;

    // A recall: the motes in flight and the ripples where they landed, sampled on the window's clock.
    if (burst && now < burstUntil) {
      const got = sampleRecall(burst, now - burstOffset, f.mote, f.land);
      f.motes = got.flying ? 1 : 0;
      f.recall = got.rippling ? 1 : 0;
      if (got.flying) stats.motes += 1;
    } else if (f.motes || f.recall) {
      f.motes = 0;
      f.recall = 0;
      f.mote.fill(-1);
      f.land.fill(-1);
    }

    renderer.draw(f);
    stats.frames += 1;
    fpsFrames += 1;
    if (t0) stats.ms = performance.now() - t0;
    if (now - fpsAt >= 1000) { stats.fps = Math.round((fpsFrames * 1000) / (now - fpsAt)); fpsAt = now; fpsFrames = 0; }
  }

  const loop = createLoop({ draw, raf, caf, wantsFrame: blending });

  function applyPolicy(now = clock()) {
    const policy = framePolicy({ ...env, state: machine.state, blending: blending(now), moment: now < burstUntil });
    loop.setPolicy(policy);
    stats.policy = policy.mode === 'live' ? `${policy.fps} fps` : policy.mode;
  }

  let settle = 0;
  function settleLater() {
    clearTimer(settle);
    const wait = Math.max(0, Math.max(machine.blendEnds(), colors.blendEnds(), burstUntil) - clock()) + 30;
    settle = setTimer(() => { if (!destroyed) applyPolicy(); }, wait);
  }

  // The recalled memories' colours, in this theme.
  function moteColors() {
    if (!burst) return;
    burst.motes.forEach((m, k) => {
      if (k >= MOTES_MAX) return;
      const c = kindColor(m.kind, theme) || [1, 1, 1];
      f.moteC[k * 3] = c[0]; f.moteC[k * 3 + 1] = c[1]; f.moteC[k * 3 + 2] = c[2];
    });
  }

  // A new state or theme: the colours start their cross-fade from what is on screen.
  function recolor(now, instant = false) {
    if (!colors.set(paletteState(machine.state), theme, now, instant)) return false;
    colorsDue = true;
    stats.palette = colors.state;
    return true;
  }

  function layout() {
    const w = Math.max(2, Math.round(cssSize * scale * dpr));
    if (canvas.width !== w) { canvas.width = w; canvas.height = w; }
    renderer.resize(w, w);
    stats.px = w;
    const n = renderer.kind === 'webgl2' ? dotCount(diameter) : DOTS_FALLBACK;
    if (n !== dotsFor) { dotsFor = n; renderer.setDots(withMotes(buildDots(n), MOTES_MAX)); stats.dots = n; }
    f.rx = 1 / BOX;
    f.ry = 1 / BOX;
    // A dot is about 2% of the orb's on-screen radius: fine grain, never a blob.
    const onScreen = diameter * scale;
    f.dot = Math.max(1.9, Math.min(4.6, onScreen * 0.0066 + 0.9)) * dpr * (renderer.kind === 'webgl2' ? 1 : 0.8);
    loop.invalidate();
  }

  renderer.setColors(colors.sample(0), ALPHA[theme]);
  stats.palette = colors.state;
  const onLost = e => { e.preventDefault(); };
  const onRestored = () => { if (!destroyed) { dotsFor = 0; colorsDue = true; layout(); } };
  canvas.addEventListener?.('webglcontextlost', onLost);
  canvas.addEventListener?.('webglcontextrestored', onRestored);

  return {
    signals,
    stats,
    get state() { return machine.state; },
    get kind() { return renderer.kind; },
    /** `size` is the canvas's CSS width (a square), `diameterCss` the orb's at scale 1. */
    resize(size, diameterCss, renderScale = 1, devicePixelRatio = 1) {
      cssSize = size;
      diameter = diameterCss;
      scale = Math.max(0.3, Math.min(1, renderScale));
      dpr = Math.max(1, Math.min(DPR_CAP, devicePixelRatio || 1));
      layout();
    },
    /** The palette the orb is showing or fading to (palette.js PALETTE_STATES). */
    get palette() { return colors.state; },
    setState(name, instant = false) {
      const now = clock();
      if (!machine.set(name, now, instant)) return;
      recolor(now, instant);
      applyPolicy(now);
      loop.invalidate();
      settleLater();
    },
    /** A theme switch: the tokens are read again from the page and the colours fade to the new pair. */
    setTheme(nextTheme) {
      const now = clock();
      theme = nextTheme === 'light' ? 'light' : 'dark';
      refreshTokens();
      moteColors();
      if (recolor(now)) { applyPolicy(now); settleLater(); }
      loop.invalidate();
    },
    /** The world changed (a new need, a task moved): one soft light through the surface. */
    ambient() { ambientDue = true; stats.ambients += 1; loop.invalidate(); },
    /** visible / shown / focused / reducedMotion / moving: any subset. */
    setEnv(patch) { Object.assign(env, patch); applyPolicy(); },
    /** One finished step: one pulse through the surface. A burst is played out, capped. */
    pulse() { pulseQueue = Math.min(3, pulseQueue + 1); loop.invalidate(); },
    /**
     * The agent recalled memories (inner.js's moment; the same moment again when it grew). `offset` is this engine's
     * clock minus the window's (performance.now() - Date.now()). Under reduced motion no mote plays.
     */
    recall(next, offset = 0) {
      if (!next || !next.motes?.length) { burst = null; burstUntil = 0; return; }
      if (next.seq !== burst?.seq) stats.moments += 1;
      burst = next;
      burstOffset = offset;
      if (env.reducedMotion) { burstUntil = 0; return; }
      burstUntil = recallEnds(next) + offset;
      moteColors();
      applyPolicy();
      loop.invalidate();
      settleLater();
    },
    /** The kind of work in flight: 'tool' | 'web' | 'screen' (anything else: none beyond the state's own look). */
    setActivity(kind) {
      const want = ACTIVITY[kind] || [0, 0, 0];
      stats.activity = ACTIVITY[kind] ? kind : '';
      if (want[0] === act[0] && want[1] === act[1] && want[2] === act[2]) return;
      act[0] = want[0]; act[1] = want[1]; act[2] = want[2];
      loop.invalidate();
    },
    /** What the last frame sent the renderer (read-only; for the tests and `?orbdebug=1`). */
    get frame() { return f; },
    get running() { return loop.running; },
    destroy() {
      destroyed = true;
      clearTimer(settle);
      loop.stop();
      canvas.removeEventListener?.('webglcontextlost', onLost);
      canvas.removeEventListener?.('webglcontextrestored', onRestored);
      renderer.destroy();
    },
  };
}
