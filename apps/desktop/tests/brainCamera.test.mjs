// The Brain mode's camera (src/app/views/brain/camera.js): the projection the
// shader and the picker share, orbiting (with the pitch clamped, so it never
// flips), the feel (a flick's speed from the last 80 ms of the drag, an
// exponential coast, a springy zoom that rubber-bands at its limits, a flight
// that settles), zoom about the cursor, pan with parallax, the fit that holds at
// any angle, and how often it draws.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  createCamera, viewOf, project, projectAll, pick, zoomAt, panBy, easeCamera, brainPolicy, sizeScale,
  ZOOM_MIN, ZOOM_MAX, resetCamera, fitSphere, FIT_MAX, PITCH_MAX, REST, orbit, createInertia,
  fling, coast, IDLE_RATE, IDLE_AFTER, aimAt, tween, flyTarget, createDragTracker, RELEASE_MS, rubber, createSpring,
  springTo, settleEase,
} from '../src/app/views/brain/camera.js';

const near = (a, b, eps = 1e-3) => Math.abs(a - b) < eps;

test('the centre of the brain is the centre of the view; nearer things are bigger', () => {
  const cam = createCamera();
  const view = viewOf(800, 600);
  const out = project(cam, view, 0, 0, 0);
  assert.ok(near(out[0], 400) && near(out[1], 300) && near(out[2], 1));
  assert.ok(project(cam, view, 0, 0, 0.4)[2] > 1);
  assert.ok(project(cam, view, 0, 0, -0.4)[2] < 1);
  assert.ok(project(cam, view, 0, 0.5, 0)[1] < 300, 'up in the world is not up on screen');
});

test('a drag orbits: left and right turn it, up and down tilt it, and the tilt stops before it flips', () => {
  const cam = createCamera();
  orbit(cam, 100, 0);
  assert.ok(cam.yaw > 0.3 && cam.pitch === 0, 'a drag to the right did not turn it');
  const yaw = cam.yaw;
  orbit(cam, -100, 0);
  assert.ok(near(cam.yaw, 0), 'turning back did not come back');
  orbit(cam, 0, 60);
  assert.ok(cam.pitch > 0, 'a drag down did not tilt it toward you');
  orbit(cam, 0, 100000);
  assert.equal(cam.pitch, PITCH_MAX);
  orbit(cam, 0, -200000);
  assert.equal(cam.pitch, -PITCH_MAX);
  assert.ok(PITCH_MAX < Math.PI / 2, 'the tilt can reach the pole and flip');
  // At the clamp, up in the world is still up on screen: nothing turned upside down.
  const view = viewOf(800, 600);
  for (const pitch of [PITCH_MAX, -PITCH_MAX]) {
    cam.pitch = pitch;
    for (const y of [0.3, 0.8]) assert.ok(project(cam, view, 0, y, 0)[1] < 300);
  }
  assert.ok(yaw > 0);
});

test('a flick keeps turning and eases out to rest; the tilt never passes the clamp', () => {
  const cam = createCamera();
  const spin = createInertia();
  fling(spin, 900, 300);
  let frames = 0;
  let travelled = 0;
  while (coast(cam, spin, 16) && frames < 400) { frames += 1; travelled = cam.yaw; }
  assert.ok(frames > 20 && frames < 200, `${frames} frames of coasting`);
  assert.ok(travelled > 0.3, 'a flick barely turned it');
  assert.equal(coast(cam, spin, 16), false, 'it kept coasting at rest');
  assert.ok(cam.pitch <= PITCH_MAX);
  // A slow release is no flick.
  const slow = createInertia();
  fling(slow, 20, 0);
  assert.equal(coast(createCamera(), slow, 16), false);
  // A huge flick is capped.
  const big = createInertia();
  fling(big, 1e6, 1e6);
  const c2 = createCamera();
  coast(c2, big, 16);
  assert.ok(Math.abs(c2.yaw) < 0.4, 'a wild flick spun it round in one frame');
});

test('a flick\'s speed is the drag\'s last 80 ms: a steady drag carries on, a drag that paused before release does not jump', () => {
  assert.ok(RELEASE_MS >= 60 && RELEASE_MS <= 120);
  const steady = createDragTracker();
  for (let t = 0; t <= 400; t += 16) steady.add(t, 10, -4);
  const v = steady.velocity(400);
  assert.ok(Math.abs(v.x - 625) < 40 && Math.abs(v.y + 250) < 20, `steady drag read as ${v.x.toFixed(0)}, ${v.y.toFixed(0)} px/s`);
  // A fast start, then a slow finish: only the finish counts.
  const late = createDragTracker();
  for (let t = 0; t <= 200; t += 16) late.add(t, 60, 0);
  for (let t = 216; t <= 400; t += 16) late.add(t, 2, 0);
  assert.ok(late.velocity(400).x < 200, 'the early fast part of the drag still counted');
  // A moment held still before letting go: no flick at all.
  const paused = createDragTracker();
  for (let t = 0; t <= 200; t += 16) paused.add(t, 40, 0);
  assert.deepEqual(paused.velocity(200 + RELEASE_MS + 20), { x: 0, y: 0 });
  assert.deepEqual(createDragTracker().velocity(50), { x: 0, y: 0 });
});

test('a coast decays exponentially: each frame keeps the same share of the speed, so it never stops with a jolt', () => {
  const cam = createCamera();
  const spin = createInertia();
  fling(spin, 600, 0);
  const speeds = [];
  for (let k = 0; k < 20; k += 1) { speeds.push(spin.yaw); coast(cam, spin, 16); }
  const ratios = speeds.slice(1).map((v, i) => v / speeds[i]);
  for (const r of ratios) assert.ok(Math.abs(r - ratios[0]) < 1e-9 && r < 1 && r > 0.9, `ratio ${r}`);
});

test('the zoom limits rubber-band: past a limit it gives a little, harder the further you push, and never runs away', () => {
  assert.equal(rubber(1.5, 0.6, 6), 1.5);
  assert.equal(rubber(6, 0.6, 6), 6);
  const past = [6.5, 8, 12, 50, 1e6].map(z => rubber(z, 0.6, 6));
  for (let k = 1; k < past.length; k += 1) assert.ok(past[k] > past[k - 1], 'pushing further gave less');
  assert.ok(past[0] > 6 && past[0] < 6.5, 'no give, or no resistance, just past the limit');
  assert.ok(past[4] < 6 * 1.35, 'the band stretched without end');
  const under = [0.5, 0.3, 0.01].map(z => rubber(z, 0.6, 6));
  assert.ok(under[0] < 0.6 && under[0] > 0.5 && under[2] > 0.6 / 1.35 && under[1] > under[2]);
});

test('the zoom springs: it settles where it was sent with a soft overshoot, quickly, without wobbling', () => {
  const s = createSpring(1);
  springTo(s, 2);
  let top = 1;
  let crossings = 0;
  let prev = s.value;
  let frames = 0;
  while (frames < 120 && (Math.abs(s.value - 2) > 1e-4 || Math.abs(s.velocity) > 1e-4)) {
    s.step(16);
    top = Math.max(top, s.value);
    if ((prev - 2) * (s.value - 2) < 0) crossings += 1;
    prev = s.value;
    frames += 1;
  }
  assert.ok(frames < 70, `${frames} frames to settle`);
  const overshoot = (top - 2) / (2 - 1);
  assert.ok(overshoot > 0.005 && overshoot < 0.06, `overshoot ${(overshoot * 100).toFixed(1)}%`);
  assert.ok(crossings <= 2, `it wobbled ${crossings} times`);
  assert.equal(s.step(16), false, 'a settled spring still moves');
});

test('a flight settles: it starts from rest, speeds up, and comes in slowly to exactly where it was going', () => {
  assert.equal(settleEase(0), 0);
  assert.equal(settleEase(1), 1);
  let prev = 0;
  for (let t = 0.01; t <= 1; t += 0.01) {
    const v = settleEase(t);
    assert.ok(v >= prev - 1e-12 && v <= 1, `not monotonic at ${t.toFixed(2)}`);
    prev = v;
  }
  const slope = (a, b) => (settleEase(b) - settleEase(a)) / (b - a);
  assert.ok(slope(0, 0.01) < 0.6, 'it leaves with a jump');
  assert.ok(slope(0.98, 1) < 0.3, 'it arrives at speed rather than settling');
  assert.ok(Math.abs(settleEase(0.5) - 0.5) > 0.1, 'it is a straight line');
});

test('the idle spin is slow and starts only after it has been left alone', () => {
  assert.ok(IDLE_RATE > (1 * Math.PI) / 180 && IDLE_RATE < (8 * Math.PI) / 180, 'the idle spin is not slow');
  assert.ok(IDLE_AFTER >= 3000 && IDLE_AFTER <= 6000);
});

test('picking finds the right node however the cloud is turned', () => {
  const view = viewOf(900, 600);
  const pos = Float32Array.from([0, 0, 0, 0.5, 0.2, -0.3, -0.4, -0.3, 0.6, 0.1, 0.6, 0.2]);
  const radius = Float32Array.from([10, 4, 4, 4]);
  for (const [yaw, pitch] of [[0, 0], [1.1, 0.4], [-2.5, -0.9], [3.0, PITCH_MAX]]) {
    const cam = { ...createCamera(), yaw, pitch };
    const projected = projectAll(cam, view, pos, 4, new Float32Array(12));
    for (let i = 1; i < 4; i += 1) {
      assert.equal(pick(projected, radius, 4, projected[i * 3], projected[i * 3 + 1], cam.zoom), i, `node ${i} at turn ${yaw}, tilt ${pitch}`);
    }
  }
});

test('panning moves near things more than far ones (parallax)', () => {
  const cam = createCamera();
  const view = viewOf(800, 600);
  const before = [project(cam, view, 0, 0, 0.4)[0], project(cam, view, 0, 0, -0.4)[0]];
  panBy(cam, view, 50, 0);
  const after = [project(cam, view, 0, 0, 0.4)[0], project(cam, view, 0, 0, -0.4)[0]];
  assert.ok(after[0] - before[0] > (after[1] - before[1]) * 1.1);
  assert.ok(near(project(cam, view, 0, 0, 0)[0] - 400, 50, 0.01), 'a drag of 50 px did not move the middle 50 px');
});

test('zoom keeps the point under the cursor where it is, inside its limits', () => {
  const cam = createCamera();
  const view = viewOf(900, 700);
  const mx = 620;
  const my = 240;
  const wx = (mx - view.cx) / view.unit;
  const wy = (view.cy - my) / view.unit;
  zoomAt(cam, view, 2.5, mx, my);
  assert.ok(near(cam.zoom, 2.5));
  const out = project(cam, view, wx, wy, 0);
  assert.ok(near(out[0], mx, 0.01) && near(out[1], my, 0.01));
  zoomAt(cam, view, 100, mx, my);
  assert.equal(cam.zoom, ZOOM_MAX);
  zoomAt(cam, view, 0.0001, mx, my);
  assert.equal(cam.zoom, ZOOM_MIN);
  resetCamera(cam);
  assert.deepEqual({ ...cam }, { ...createCamera() });
});

test('fit frames the whole cloud at any angle: it can be turned and nothing leaves the view', () => {
  // 400 points spread through the layout's volume (an ellipsoid 1 x 0.84 x 0.92).
  const pts = [];
  for (let i = 0; pts.length < 1200; i += 1) {
    const r = k => { const v = Math.sin(i * k) * 43758.5453; return (v - Math.floor(v)) * 2 - 1; };
    const [x, y, z] = [r(12.9898), r(78.233) * 0.84, r(39.425) * 0.92];
    if (x * x + (y / 0.84) ** 2 + (z / 0.92) ** 2 <= 1) pts.push(x, y, z);
  }
  const pos = Float32Array.from(pts);
  for (const [w, h] of [[1180, 646], [900, 520], [600, 700]]) {
    const view = viewOf(w, h);
    const cam = fitSphere({ ...createCamera(), ...REST }, pos, 400, view);
    assert.equal(cam.yaw, REST.yaw);
    assert.equal(cam.pitch, REST.pitch);
    let fill = 0;
    for (const yaw of [0, 0.8, 1.6, 2.4, 3.2, 4.0, 4.8, 5.6]) {
      for (const pitch of [-PITCH_MAX, -0.5, 0, 0.5, PITCH_MAX]) {
        const c = { ...cam, yaw, pitch };
        let [x0, x1, y0, y1] = [Infinity, -Infinity, Infinity, -Infinity];
        for (let i = 0; i < 400; i += 3) {
          const [x, y] = project(c, view, pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]);
          assert.ok(x > 0 && x < w && y > 0 && y < h, `${w}x${h}: the cloud leaves the view at ${yaw}, ${pitch}`);
          x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y);
        }
        fill = Math.max(fill, (x1 - x0) / (w - 64), (y1 - y0) / (h - 144));
      }
    }
    assert.ok(fill > 0.7, `${w}x${h}: the cloud fills only ${(fill * 100).toFixed(0)}% of its space`);
  }
  assert.deepEqual(fitSphere(createCamera(), new Float32Array(0), 0, viewOf(800, 600)).zoom, 1);
});

test('fit frames a small cluster close, but never closer than a cap', () => {
  const view = viewOf(1000, 700);
  const small = Float32Array.from([0, 0, 0, 0.2, 0.1, 0, -0.15, -0.12, 0.1, 0.05, 0.18, -0.1]);
  const cam = fitSphere(createCamera(), small, 4, view);
  assert.ok(cam.zoom > 2 && cam.zoom <= FIT_MAX);
  for (const yaw of [0, 1.5, 3]) {
    for (let i = 0; i < 4; i += 1) {
      const [x, y] = project({ ...cam, yaw }, view, small[i * 3], small[i * 3 + 1], small[i * 3 + 2]);
      assert.ok(x > 0 && x < 1000 && y > 0 && y < 700);
    }
  }
});

test('flying to a node turns it to face you, centres it and comes closer, along a smooth tween', () => {
  const view = viewOf(900, 600);
  const from = { ...createCamera(), ...REST, zoom: 1 };
  const p = [0.5, -0.3, -0.6];
  const to = flyTarget(from, p[0], p[1], p[2], 2.2);
  const [x, y] = project(to, view, ...p);
  assert.ok(near(x, 450, 0.5) && near(y, 300, 0.5), `the node is at ${x.toFixed(1)}, ${y.toFixed(1)}, not the middle`);
  assert.ok(to.zoom >= 2.2 && to.pitch <= PITCH_MAX && to.pitch >= -PITCH_MAX);
  // Facing: after the fly it is on the near side of the cloud.
  assert.ok(project(to, view, ...p)[2] >= 1, 'it flew to the back of the node');
  const aim = aimAt(0, p[0], p[1], p[2]);
  assert.ok(Math.abs(aim.pitch) <= PITCH_MAX);
  const cam = { ...from };
  const t = tween(from, to, 600);
  assert.equal(t.step(cam, 300), true);
  assert.ok(cam.zoom > from.zoom && cam.zoom < to.zoom, 'the tween jumped');
  assert.equal(t.step(cam, 300), false);
  for (const k of ['yaw', 'pitch', 'panX', 'panY', 'zoom']) assert.ok(near(cam[k], to[k], 1e-9), k);
  // The short way round: from just under a full turn to just over zero.
  const wrap = tween({ ...from, yaw: 6.2 }, { ...from, yaw: 0.1 }, 600);
  const c3 = { ...from, yaw: 6.2 };
  wrap.step(c3, 300);
  assert.ok(c3.yaw > 6.2 || c3.yaw < 0.2, 'the tween went the long way round');
});

test('the camera eases to where it was asked to go and says when it has arrived', () => {
  const cam = createCamera();
  const target = { ...createCamera(), zoom: 3, panX: 0.4 };
  let moving = true;
  let frames = 0;
  while (moving && frames < 200) { moving = easeCamera(cam, target, 16); frames += 1; }
  assert.equal(moving, false);
  assert.ok(frames > 5 && frames < 60, `${frames} frames`);
  assert.ok(near(cam.zoom, 3) && near(cam.panX, 0.4));
  assert.ok(sizeScale(1, 4) > sizeScale(1, 1) && sizeScale(1, 4) < 4, 'nodes grow with zoom, but slower');
});

test('how often the brain draws: never hidden, once per change for reduced motion, 60 busy, 30 at rest, less unfocused', () => {
  assert.deepEqual(brainPolicy({ visible: false }), { mode: 'stopped', fps: 0 });
  assert.deepEqual(brainPolicy({ shown: false, busy: true }), { mode: 'stopped', fps: 0 });
  assert.deepEqual(brainPolicy({ reducedMotion: true, busy: true }), { mode: 'static', fps: 0 });
  assert.deepEqual(brainPolicy({ busy: true }), { mode: 'live', fps: 60 });
  assert.deepEqual(brainPolicy({}), { mode: 'live', fps: 30 });
  assert.deepEqual(brainPolicy({ focused: false }), { mode: 'live', fps: 20 });
  assert.deepEqual(brainPolicy({ focused: false, busy: true }), { mode: 'live', fps: 30 });
});
