// The Brain's camera: an orbit camera, written twice (here and in shaders.js),
// so what the picker finds under the cursor is what the GPU drew there.
//
//   world (x, y, z), z toward the viewer
//     -> turned by yaw (about the vertical axis) and pitch (tilt, clamped short
//        of the poles, so the cloud never flips over)
//     -> k = DIST / (DIST - z)          nearer is bigger: the depth
//     -> screen = centre + (xy - pan) * k * zoom * unit   (y flipped)
//
// The pan is applied before the depth divide, so moving the view moves near
// things more than far ones: the parallax that makes it read as a volume.
// A drag orbits, a flick keeps turning and eases out (inertia), at rest it
// spins slowly by itself, and a click flies to a node along a smooth tween.
export const DIST = 3;
export const ZOOM_MIN = 0.6;
export const ZOOM_MAX = 6;
export const FIT_MAX = 2.6;            // a fit never zooms in further: a handful of things should not fill the screen
export const PITCH_MAX = 1.3;          // about 75 degrees: tilted far, never over the top
export const ORBIT = 0.0055;           // radians per px of drag
// At rest the brain is seen from the side, the front to the viewer's right, a little from above.
export const REST = Object.freeze({ yaw: 1.2, pitch: 0.3 });
export const IDLE_RATE = (4 * Math.PI) / 180;  // the slow spin at rest, radians a second
export const IDLE_AFTER = 4000;        // ms after the last touch before it spins again
const EASE_MS = 90;
const FLICK_MIN = 0.35;                // rad/s: slower than this a release is not a flick
const FLICK_MAX = 6;                   // rad/s: a wild flick is capped
const COAST_MS = 700;                  // how long a flick takes to ease out (time constant)
export const RELEASE_MS = 80;          // a flick's speed is the drag's last 80 ms
const COAST_STOP = 0.08;               // rad/s: below this it is at rest

export function createCamera() {
  return { yaw: 0, pitch: 0, panX: 0, panY: 0, zoom: 1 };
}

export function resetCamera(cam) {
  Object.assign(cam, createCamera());
  return cam;
}

/** The view in CSS px: `unit` is how many px one world unit spans at zoom 1. */
export function viewOf(w, h) {
  return { w, h, cx: w / 2, cy: h / 2, unit: Math.max(1, Math.min(w / 2.5, h / 1.95)) };
}

/** -> out[0..2] = screen x, screen y (CSS px), depth scale k. */
export function project(cam, view, x, y, z, out = [0, 0, 0]) {
  const cy = Math.cos(cam.yaw);
  const sy = Math.sin(cam.yaw);
  const x1 = cy * x + sy * z;
  const z1 = cy * z - sy * x;
  const cp = Math.cos(cam.pitch);
  const sp = Math.sin(cam.pitch);
  const y2 = cp * y - sp * z1;
  const z2 = sp * y + cp * z1;
  const k = DIST / (DIST - z2);
  const s = k * cam.zoom * view.unit;
  out[0] = view.cx + (x1 - cam.panX) * s;
  out[1] = view.cy - (y2 - cam.panY) * s;
  out[2] = k;
  return out;
}

export function projectAll(cam, view, pos, n, out = new Float32Array(n * 3)) {
  const tmp = [0, 0, 0];
  for (let i = 0; i < n; i += 1) {
    project(cam, view, pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2], tmp);
    out[i * 3] = tmp[0];
    out[i * 3 + 1] = tmp[1];
    out[i * 3 + 2] = tmp[2];
  }
  return out;
}

/** How much a node's size follows depth and zoom: it grows as you zoom in, but slower than the space. */
export function sizeScale(k, zoom) {
  return k * zoom ** 0.55;
}

/** The node under (mx, my), or -1. A hit is inside the node's core plus a few px; the nearest wins. */
export function pick(projected, radius, n, mx, my, zoom, slop = 5) {
  let best = -1;
  let bestScore = Infinity;
  for (let i = 0; i < n; i += 1) {
    const dx = projected[i * 3] - mx;
    const dy = projected[i * 3 + 1] - my;
    const k = projected[i * 3 + 2];
    const r = radius[i] * sizeScale(k, zoom);
    const d = Math.sqrt(dx * dx + dy * dy);
    if (d > r + slop) continue;
    // Inside a node beats being near one; among those, the one in front.
    const score = Math.max(0, d - r) - k * 0.5;
    if (score < bestScore) { bestScore = score; best = i; }
  }
  return best;
}

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const clampZoom = z => clamp(z, ZOOM_MIN, ZOOM_MAX);
const clampPitch = p => clamp(p, -PITCH_MAX, PITCH_MAX);

/** A drag of (dx, dy) px turns the cloud: right turns it right, down tilts its top toward you. */
export function orbit(cam, dx, dy) {
  cam.yaw += dx * ORBIT;
  cam.pitch = clampPitch(cam.pitch + dy * ORBIT);
  return cam;
}

export function createInertia() {
  return { yaw: 0, pitch: 0 };
}

/** The drag was let go at (vx, vy) px a second: a quick one keeps turning. */
export function fling(spin, vx, vy) {
  let yaw = vx * ORBIT;
  let pitch = vy * ORBIT;
  const speed = Math.hypot(yaw, pitch);
  if (speed < FLICK_MIN) { spin.yaw = 0; spin.pitch = 0; return spin; }
  if (speed > FLICK_MAX) { yaw *= FLICK_MAX / speed; pitch *= FLICK_MAX / speed; }
  spin.yaw = yaw;
  spin.pitch = pitch;
  return spin;
}

/** One frame of a flick easing out. -> true while it is still turning. */
export function coast(cam, spin, dt) {
  if (Math.hypot(spin.yaw, spin.pitch) < COAST_STOP) { spin.yaw = 0; spin.pitch = 0; return false; }
  const s = Math.max(0, dt) / 1000;
  cam.yaw += spin.yaw * s;
  const pitch = cam.pitch + spin.pitch * s;
  cam.pitch = clampPitch(pitch);
  if (cam.pitch !== pitch) spin.pitch = 0;       // at the clamp the tilt stops, the turn goes on
  const decay = Math.exp(-Math.max(0, dt) / COAST_MS);
  spin.yaw *= decay;
  spin.pitch *= decay;
  return true;
}

/** Zoom by `factor` about the cursor: the point under it stays under it. */
export function zoomAt(cam, view, factor, mx, my) {
  return zoomToward(cam, view, clampZoom(cam.zoom * factor), mx, my);
}

/** Zoom to `next` (unclamped: a rubber band may hold it past a limit) about (mx, my). */
export function zoomToward(cam, view, next, mx, my) {
  const wx = cam.panX + (mx - view.cx) / (view.unit * cam.zoom);
  const wy = cam.panY + (view.cy - my) / (view.unit * cam.zoom);
  cam.panX = wx - (mx - view.cx) / (view.unit * next);
  cam.panY = wy - (view.cy - my) / (view.unit * next);
  cam.zoom = next;
  return cam;
}

/** Move the view by (dx, dy) CSS px: the middle of the cloud follows the pointer exactly. */
export function panBy(cam, view, dx, dy) {
  cam.panX -= dx / (view.unit * cam.zoom);
  cam.panY += dy / (view.unit * cam.zoom);
  return cam;
}

// The space a fit fills: inside the search above, the legend and zoom below, and a little at the sides.
const INSET = Object.freeze({ y: 50, x: 32 });

/**
 * Frame what is there for every angle it can be turned to: the sphere about the centre that holds it all,
 * centred, as close as fits between the controls. The turn and tilt are left as they are.
 */
export function fitSphere(cam, pos, n, view, margin = 1.04) {
  cam.panX = 0;
  cam.panY = 0;
  if (!n) { cam.zoom = 1; return cam; }
  let r = 0;
  for (let i = 0; i < n; i += 1) r = Math.max(r, Math.hypot(pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]));
  r = Math.max(0.12, r);
  // A sphere seen in perspective looks as wide as its tangent: r * DIST / sqrt(DIST^2 - r^2).
  const seen = (r * DIST) / Math.sqrt(Math.max(0.01, DIST * DIST - r * r)) * margin;
  const w = Math.max(view.w * 0.5, view.w - 2 * INSET.x);
  const h = Math.max(view.h * 0.5, view.h - 2 * INSET.y);
  cam.zoom = clamp(Math.min(w, h) / (2 * view.unit * seen), ZOOM_MIN, FIT_MAX);
  return cam;
}

const wrap = a => a - Math.PI * 2 * Math.round(a / (Math.PI * 2));

/** The turn and tilt that bring the point (x, y, z) round to face you, the turn nearest to `yaw`. */
export function aimAt(yaw, x, y, z) {
  const flat = Math.hypot(x, z);
  const want = flat < 1e-6 ? yaw : Math.atan2(-x, z);
  return { yaw: yaw + wrap(want - yaw), pitch: clampPitch(Math.atan2(y, Math.max(1e-6, flat))) };
}

/** Where the camera ends when it flies to the point: turned to face it, it in the middle, at least `zoom`. */
export function flyTarget(from, x, y, z, zoom = 2.2) {
  const aim = aimAt(from.yaw, x, y, z);
  const to = { ...from, yaw: aim.yaw, pitch: aim.pitch, zoom: clampZoom(Math.max(from.zoom, zoom)) };
  // Where the point is once turned (before the pan): the pan that puts it in the middle.
  const cy = Math.cos(to.yaw);
  const sy = Math.sin(to.yaw);
  const x1 = cy * x + sy * z;
  const z1 = cy * z - sy * x;
  to.panX = x1;
  to.panY = Math.cos(to.pitch) * y - Math.sin(to.pitch) * z1;
  return to;
}

// A flight's ease: a critically damped spring from rest, scaled to land exactly on 1. It leaves gently, travels
// most of the way early and comes in slowly, the way a hand would set something down.
const SETTLE = 7;
const SETTLE_END = 1 - Math.exp(-SETTLE) * (1 + SETTLE);
export function settleEase(t) {
  if (t <= 0) return 0;
  if (t >= 1) return 1;
  return (1 - Math.exp(-SETTLE * t) * (1 + SETTLE * t)) / SETTLE_END;
}

/** The drag's recent moves; its velocity is what the last RELEASE_MS of them add up to, so a pause before letting
 *  go is no flick, and an early burst does not count. */
export function createDragTracker() {
  const samples = [];
  return {
    add(t, dx, dy) {
      samples.push({ t, dx, dy });
      while (samples.length > 24) samples.shift();
    },
    /** px a second at `now`; zero when nothing moved in the last RELEASE_MS. */
    velocity(now) {
      let x = 0;
      let y = 0;
      let any = false;
      for (const sample of samples) {
        if (sample.t <= now - RELEASE_MS || sample.t > now) continue;
        x += sample.dx;
        y += sample.dy;
        any = true;
      }
      if (!any) return { x: 0, y: 0 };
      return { x: (x * 1000) / RELEASE_MS, y: (y * 1000) / RELEASE_MS };
    },
  };
}

// How far past a zoom limit it can be pushed: at most 30 % more (or less), harder the further it goes.
const BAND = Math.log(1.3);

/** The zoom a push asks for, held by a rubber band at the limits: inside them it is itself. */
export function rubber(z, lo = ZOOM_MIN, hi = ZOOM_MAX) {
  const l = Math.log(Math.max(1e-6, z));
  const band = e => BAND * (1 - 1 / (1 + e / BAND));
  if (l > Math.log(hi)) return Math.exp(Math.log(hi) + band(l - Math.log(hi)));
  if (l < Math.log(lo)) return Math.exp(Math.log(lo) - band(Math.log(lo) - l));
  return z;
}

// The zoom's spring: a little under critical damping, so a zoom lands with a soft overshoot and no wobble.
const SPRING_W = 18;
const SPRING_Z = 0.72;

export function createSpring(value) {
  return {
    value,
    velocity: 0,
    target: value,
    /** One frame. -> true while it is still moving. */
    step(dt) {
      let left = Math.min(100, Math.max(0, dt));
      while (left > 0) {
        const h = Math.min(8, left) / 1000;
        const a = -SPRING_W * SPRING_W * (this.value - this.target) - 2 * SPRING_Z * SPRING_W * this.velocity;
        this.velocity += a * h;
        this.value += this.velocity * h;
        left -= 8;
      }
      if (Math.abs(this.value - this.target) < 1e-4 * Math.max(1, Math.abs(this.target)) && Math.abs(this.velocity) < 1e-3) {
        this.value = this.target;
        this.velocity = 0;
        return false;
      }
      return true;
    },
  };
}

export function springTo(spring, target) {
  spring.target = target;
  return spring;
}

/** A camera flight from `from` to `to` over `ms`, the short way round. step(cam, dt) -> true while flying. */
export function tween(from, to, ms) {
  const a = { ...from };
  const turn = wrap(to.yaw - from.yaw);
  let t = 0;
  return {
    step(cam, dt) {
      t += Math.max(0, dt);
      const k = ms > 0 ? Math.min(1, t / ms) : 1;
      if (k >= 1) { Object.assign(cam, { yaw: to.yaw, pitch: to.pitch, panX: to.panX, panY: to.panY, zoom: to.zoom }); return false; }
      const e = settleEase(k);
      cam.yaw = a.yaw + turn * e;
      cam.pitch = a.pitch + (to.pitch - a.pitch) * e;
      cam.panX = a.panX + (to.panX - a.panX) * e;
      cam.panY = a.panY + (to.panY - a.panY) * e;
      // Zoom in log space, so the flight in feels even.
      cam.zoom = Math.exp(Math.log(a.zoom) + (Math.log(to.zoom) - Math.log(a.zoom)) * e);
      return true;
    },
  };
}

const KEYS = Object.freeze(['yaw', 'pitch', 'panX', 'panY', 'zoom']);

/** One frame of easing toward `target` (on `keys`). -> true while it is still on its way. */
export function easeCamera(cam, target, dt, keys = KEYS) {
  const k = 1 - Math.exp(-Math.max(0, dt) / EASE_MS);
  let moving = false;
  for (const key of keys) {
    const d = target[key] - cam[key];
    const eps = key === 'zoom' ? 0.0005 : 0.0002;
    if (Math.abs(d) <= eps) { cam[key] = target[key]; continue; }
    cam[key] += d * k;
    moving = true;
  }
  return moving;
}

// How often the brain draws, after the orb's policy (stage/orb/policy.js):
//   hidden, minimised, or the view is not up         stopped
//   prefers-reduced-motion                           one frame per change
//   settling, a drag, a flick, a zoom, a flight      60 fps
//   at rest (the slow spin, the rare signal)         30 fps
//   the window is not focused                        20 fps at rest, 30 busy
export function brainPolicy({ visible = true, shown = true, focused = true, reducedMotion = false, busy = false } = {}) {
  if (!visible || !shown) return { mode: 'stopped', fps: 0 };
  if (reducedMotion) return { mode: 'static', fps: 0 };
  let fps = busy ? 60 : 30;
  if (!focused) fps = busy ? 30 : 20;
  return { mode: 'live', fps };
}
