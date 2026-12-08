// The Brain engine on a fake display (src/app/views/brain/engine.js), through
// its canvas-2D fallback: the GL path cannot run in Node; the loop, layout
// inside the brain, orbit, flick, springy zoom, idle spin, breathing, firing,
// flights, recall, policy and picking around it are the same code.
import test from 'node:test';
import assert from 'node:assert/strict';

import { createBrain, RECALL_MS } from '../src/app/views/brain/engine.js';
import { IDLE_RATE, IDLE_AFTER, PITCH_MAX, REST, ZOOM_MAX, RELEASE_MS } from '../src/app/views/brain/camera.js';
import { inside, insideAny, GAP } from '../src/app/views/brain/shape.js';
import { fixtureGraph, longGraph } from '../src/app/fixtures/graph.js';

function fakeCanvas() {
  const calls = { arc: 0, stroke: 0, clear: 0, rect: 0, curve: 0 };
  const ctx = {
    setTransform() {}, clearRect() { calls.clear += 1; }, beginPath() {}, moveTo() {}, lineTo() {},
    quadraticCurveTo() { calls.curve += 1; }, fillRect() { calls.rect += 1; },
    stroke() { calls.stroke += 1; }, arc() { calls.arc += 1; }, fill() {},
    lineWidth: 1, strokeStyle: '', fillStyle: '', globalAlpha: 1,
  };
  return { calls, width: 0, height: 0, getContext: kind => (kind === '2d' ? ctx : null), addEventListener() {}, removeEventListener() {} };
}

// A display: frames run only when the test says so; it records how many are queued at once.
function fakeDisplay() {
  let queue = [];
  let id = 0;
  let t = 1000;
  let most = 0;
  return {
    raf(fn) { id += 1; queue.push({ id, fn }); most = Math.max(most, queue.length); return id; },
    caf(handle) { queue = queue.filter(q => q.id !== handle); },
    async frame(ms = 16.7) {
      t += ms;
      const now = queue;
      queue = [];
      for (const q of now) q.fn(t);
      await Promise.resolve();
      await Promise.resolve();
    },
    async frames(n, ms = 16.7) { for (let k = 0; k < n; k += 1) await this.frame(ms); },
    get pending() { return queue.length; },
    get most() { return most; },
    get t() { return t; },
  };
}

async function brain(graph, env = {}) {
  const canvas = fakeCanvas();
  const display = fakeDisplay();
  const engine = createBrain(canvas, { raf: display.raf, caf: display.caf, now: () => display.t });
  engine.resize(900, 600, 2);
  engine.setEnv({ visible: true, focused: true, ...env });
  engine.setGraph(graph);
  return { engine, canvas, display };
}

async function settleIt(engine, display) {
  for (let k = 0; k < 900 && !engine.settled; k += 1) await display.frame();
  await display.frames(90);
}

const onScreen = (at, w = 900, h = 600) => at.x > 0 && at.x < w && at.y > 0 && at.y < h;

test('without WebGL2 it draws with the canvas fallback, at 60 fps while it settles, then 30 while it spins at rest', async () => {
  const { engine, canvas, display } = await brain(longGraph(400));
  assert.equal(engine.kind, 'canvas2d');
  assert.equal(canvas.width, 1800);
  assert.equal(engine.stats.policy, '60 fps');
  let frames = 0;
  while (!engine.settled && frames < 900) { await display.frame(); frames += 1; }
  assert.equal(engine.settled, true, 'it never settled');
  assert.ok(frames < 500, `${frames} frames to settle`);
  let after = 0;
  while (engine.stats.policy !== '30 fps' && after < 120) { await display.frame(); after += 1; }
  assert.equal(engine.stats.policy, '30 fps', 'it kept drawing at 60 after settling');
  assert.ok(canvas.calls.arc > 400 && canvas.calls.curve > 400, 'the nodes or the curved links were not drawn');
  assert.ok(display.most <= 1, `${display.most} frames were queued at once: two frame chains`);
  const L = engine.layout;
  for (let i = 0; i < engine.model.n; i += 1) {
    const [x, y, z] = [L.pos[i * 3], L.pos[i * 3 + 1], L.pos[i * 3 + 2]];
    assert.ok(inside(x, y, z, L.side[i]) && insideAny(x, y, z), `${engine.model.ids[i]} is outside the brain`);
    if (L.side[i] !== 0) assert.ok(x * L.side[i] >= GAP - 1e-6, `${engine.model.ids[i]} is in the fissure`);
  }
  engine.destroy();
  assert.equal(display.pending, 0);
});

test('at rest it spins slowly by itself; a touch stops it for a few seconds, then it spins again', async () => {
  const { engine, display } = await brain(fixtureGraph());
  await settleIt(engine, display);
  let yaw = engine.camera.yaw;
  await display.frames(60);
  const perSecond = engine.camera.yaw - yaw;
  assert.ok(Math.abs(perSecond - IDLE_RATE) < IDLE_RATE * 0.2, `it spun ${(perSecond * 180 / Math.PI).toFixed(1)}° in a second`);
  engine.dragStart();
  engine.orbitBy(1, 0, 16);
  engine.dragEnd();
  await display.frames(30);
  yaw = engine.camera.yaw;
  await display.frames(Math.round((IDLE_AFTER - 1000) / 16.7));
  assert.ok(Math.abs(engine.camera.yaw - yaw) < 1e-6, 'it spun again before it was let be');
  await display.frames(Math.round(3000 / 16.7));
  assert.ok(engine.camera.yaw > yaw + 0.02, 'it never spun again');
  // Pointing at a node holds it still.
  engine.setFocus({ hover: 2 });
  await display.frames(80);
  yaw = engine.camera.yaw;
  await display.frames(60);
  assert.ok(Math.abs(engine.camera.yaw - yaw) < 0.002, 'it kept spinning under the pointer');
  engine.destroy();
});

test('a drag orbits it, the tilt stops short of flipping, and a flick keeps it turning until it eases to rest', async () => {
  const { engine, display } = await brain(fixtureGraph());
  await settleIt(engine, display);
  const before = engine.camera;
  engine.dragStart();
  engine.orbitBy(60, 0, 16);
  assert.ok(engine.camera.yaw > before.yaw + 0.2, 'a drag right did not turn it');
  engine.orbitBy(0, 100000, 16);
  assert.equal(engine.camera.pitch, PITCH_MAX);
  engine.orbitBy(0, -200000, 16);
  assert.equal(engine.camera.pitch, -PITCH_MAX);
  engine.orbitBy(0, PITCH_MAX / 0.0055, 1000);
  engine.dragEnd();
  await display.frames(240);
  // A fast flick to the right.
  engine.dragStart();
  for (let k = 0; k < 4; k += 1) engine.orbitBy(30, 0, 16);
  const yaw = engine.camera.yaw;
  engine.dragEnd();
  assert.equal(engine.stats.policy, '60 fps');
  await display.frames(30);
  assert.ok(engine.camera.yaw > yaw + 0.3, 'the flick did not carry on');
  // About 3.2 s after the release the flick has eased out, and the idle spin has not started (4 s after a touch).
  await display.frames(162);
  const rest = engine.camera.yaw;
  await display.frames(20);
  assert.ok(Math.abs(engine.camera.yaw - rest) < 1e-6, 'it never came to rest');
  assert.equal(engine.stats.policy, '30 fps');
  engine.destroy();
});

test('picking stays right however it is turned', async () => {
  const { engine, display } = await brain(fixtureGraph(), { reducedMotion: true });
  await display.frame();
  for (const [dx, dy] of [[0, 0], [150, 40], [-400, -90], [700, 120]]) {
    engine.dragStart();
    engine.orbitBy(dx, dy, 16);
    engine.dragEnd();
    await display.frame();
    for (const id of ['f:projects/acme-website', 'p:alex', 'p:sam']) {
      const i = engine.model.index.get(id);
      const at = engine.screenOf(i);
      if (!onScreen(at)) continue;
      const hit = engine.pickAt(at.x, at.y);
      // Something nearer may cover it, but what is picked is what is drawn at that spot.
      const got = engine.screenOf(hit);
      assert.ok(hit === i || (got && Math.hypot(got.x - at.x, got.y - at.y) <= got.r + 5 && got.k >= at.k), `${id} after turning ${dx}, ${dy}`);
    }
  }
  assert.equal(engine.pickAt(2, 2), -1);
  engine.destroy();
});

test('a click flies to the node: it ends in the middle, facing you, closer; then the detail opens', async () => {
  const { engine, display } = await brain(fixtureGraph());
  await settleIt(engine, display);
  const i = engine.model.index.get('l:4');
  let opened = 0;
  const zoom = engine.camera.zoom;
  engine.flyTo(i, () => { opened += 1; });
  assert.equal(engine.stats.policy, '60 fps');
  await display.frames(10);
  assert.equal(opened, 0, 'the detail opened before the flight landed');
  await display.frames(60);
  assert.equal(opened, 1);
  const at = engine.screenOf(i);
  assert.ok(Math.hypot(at.x - 450, at.y - 300) < 2, `the node is at ${at.x.toFixed(0)}, ${at.y.toFixed(0)}`);
  assert.ok(at.k >= 1, 'it flew round to the back of the node');
  assert.ok(engine.camera.zoom > zoom);
  engine.destroy();
});

test('reset puts it back: the first angle, the whole cloud framed at any turn', async () => {
  const { engine, display } = await brain(longGraph(270));
  await settleIt(engine, display);
  engine.dragStart();
  engine.orbitBy(300, 80, 16);
  engine.dragEnd();
  engine.zoomBy(2.4);
  await display.frames(60);
  engine.reset();
  await display.frames(60);
  const cam = engine.camera;
  assert.ok(Math.abs(cam.pitch - REST.pitch) < 1e-6);
  assert.ok(Math.abs(Math.sin(cam.yaw - REST.yaw)) < 0.2, 'reset did not turn it back');
  for (let i = 0; i < engine.model.n; i += 1) assert.ok(onScreen(engine.screenOf(i)), `${engine.model.ids[i]} is off screen after a reset`);
  engine.destroy();
});

test('recall: the nodes the agent used ring, signals run out from them, and it turns toward the first when it is not being touched', async () => {
  const { engine, display } = await brain(fixtureGraph());
  await settleIt(engine, display);
  const i = engine.model.index.get('f:projects/acme-website');
  const signals = engine.stats.signals;
  const before = engine.screenOf(i).k;
  assert.equal(engine.recall(['f:projects/acme-website', 'p:nobody', 'x:not-on-the-map']), 1);
  assert.equal(engine.stats.recalls, 1);
  assert.ok(engine.stats.signals > signals, 'no signal ran out from what was recalled');
  await display.frames(120);
  assert.ok(engine.screenOf(i).k > before || engine.screenOf(i).k > 1.1, 'it did not turn toward what was recalled');
  assert.equal(engine.recall(['nothing', 'here']), 0);
  // While it is being turned by hand, a recall rings but does not take the camera.
  engine.dragStart();
  engine.orbitBy(40, 0, 16);
  const cam = engine.camera;
  engine.recall(['p:alex']);
  await display.frames(30);
  assert.ok(Math.abs(engine.camera.yaw - cam.yaw) < 1e-6 && Math.abs(engine.camera.pitch - cam.pitch) < 1e-6, 'a recall moved the camera under the hand turning it');
  engine.dragEnd();
  engine.destroy();
});

test('reduced motion: settled before the first frame, no spin, no flick, no signals; a flight is a cut; a ring shows and goes', async () => {
  const { engine, display, canvas } = await brain(longGraph(300), { reducedMotion: true });
  assert.equal(engine.settled, true);
  assert.equal(engine.stats.policy, 'static');
  const cam = engine.camera;
  await display.frame();
  assert.equal(canvas.calls.clear, 1);
  await display.frames(3);
  assert.equal(canvas.calls.clear, 1, 'a still brain kept drawing');
  assert.deepEqual(engine.camera, cam, 'it spun with reduced motion');
  engine.dragStart();
  for (let k = 0; k < 4; k += 1) engine.orbitBy(40, 0, 16);
  const yaw = engine.camera.yaw;
  engine.dragEnd();
  await display.frames(10);
  assert.equal(engine.camera.yaw, yaw, 'it coasted with reduced motion');
  let opened = 0;
  engine.flyTo(5, () => { opened += 1; });
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(opened, 1, 'the flight was not a cut');
  assert.equal(engine.recall([engine.model.ids[7]]), 1);
  assert.equal(engine.stats.signals, 0, 'a signal ran with reduced motion');
  engine.destroy();
  assert.ok(RECALL_MS >= 1500 && RECALL_MS <= 3000);
});

test('hidden, it does not draw or spin at all; shown again, it carries on', async () => {
  const { engine, display, canvas } = await brain(fixtureGraph());
  await display.frame();
  engine.setEnv({ visible: false });
  assert.equal(engine.stats.policy, 'stopped');
  assert.equal(engine.running, false);
  const before = canvas.calls.clear;
  const yaw = engine.camera.yaw;
  await display.frames(5);
  assert.equal(canvas.calls.clear, before, 'it drew while hidden');
  assert.equal(engine.camera.yaw, yaw, 'it spun while hidden');
  engine.setEnv({ visible: true });
  await display.frame();
  assert.ok(canvas.calls.clear > before);
  engine.destroy();
});

test('the stars and the brain\'s surface are drawn but are not data: an empty map has only them, and nothing to pick', async () => {
  const { engine, display, canvas } = await brain({ nodes: [], edges: [] });
  await display.frame();
  assert.equal(canvas.calls.arc, 0);
  assert.ok(canvas.calls.rect > engine.stats.surface, 'the brain or the stars were not drawn');
  assert.equal(engine.stats.nodes, 0);
  assert.ok(engine.stats.stars > 500 && engine.stats.surface > 5000);
  for (const [x, y] of [[450, 300], [100, 100], [800, 500]]) assert.equal(engine.pickAt(x, y), -1);
  assert.equal(engine.screenOf(0), null);
  engine.destroy();
});

test('a refresh keeps the selection by id and does not re-settle an unchanged graph', async () => {
  const { engine, display } = await brain(fixtureGraph(), { reducedMotion: true });
  const acme = engine.model.index.get('f:projects/acme-website');
  engine.setFocus({ selected: acme });
  engine.setGraph(fixtureGraph());
  assert.equal(engine.settled, true, 'the same graph started the layout again');
  assert.equal(engine.model.ids[engine.focus.selected], 'f:projects/acme-website');
  await display.frame();
  engine.destroy();
});

test('zoom eases to where it was asked and comes to rest', async () => {
  const { engine, display } = await brain(fixtureGraph());
  await settleIt(engine, display);
  const me = engine.screenOf(engine.model.me);
  const before = engine.zoom;
  engine.zoomBy(1.5, me.x, me.y);
  assert.ok(Math.abs(engine.zoom - Math.min(6, before * 1.5)) < 1e-6);
  assert.equal(engine.stats.policy, '60 fps');
  await display.frames(90);
  assert.equal(engine.stats.policy, '30 fps', 'the zoom never came to rest');
  engine.destroy();
});

test('a pause before letting go is no flick; a quick release is, from the drag\'s last moments only', async () => {
  const { engine, display } = await brain(fixtureGraph());
  await settleIt(engine, display);
  engine.dragStart();
  for (let k = 0; k < 4; k += 1) engine.orbitBy(30, 0);
  await display.frame(RELEASE_MS + 70);
  const yaw = engine.camera.yaw;
  engine.dragEnd();
  await display.frames(30);
  assert.ok(Math.abs(engine.camera.yaw - yaw) < 1e-6, 'it flew off after it had been held still');
  assert.equal(engine.stats.policy, '30 fps');
  engine.destroy();
});

test('zoom springs in with a soft overshoot; pushed past its limit it rubber-bands and springs back', async () => {
  const { engine, display } = await brain(fixtureGraph());
  await settleIt(engine, display);
  const from = engine.camera.zoom;
  engine.zoomBy(2);
  const to = engine.zoom;
  let top = from;
  for (let k = 0; k < 60; k += 1) { await display.frame(); top = Math.max(top, engine.camera.zoom); }
  assert.ok(Math.abs(engine.camera.zoom - to) < 1e-3, 'the zoom did not land where it was sent');
  const over = (top - to) / (to - from);
  assert.ok(over > 0.003 && over < 0.07, `overshoot ${(over * 100).toFixed(1)}%`);
  // Far past the limit: it gives, but not much, and goes back once the push stops.
  engine.zoomBy(40);
  assert.ok(engine.zoom > ZOOM_MAX && engine.zoom < ZOOM_MAX * 1.31, `held at ${engine.zoom.toFixed(2)}`);
  let most = 0;
  for (let k = 0; k < 90; k += 1) { await display.frame(); most = Math.max(most, engine.camera.zoom); }
  assert.ok(most < ZOOM_MAX * 1.32, 'the band stretched without end');
  assert.ok(Math.abs(engine.camera.zoom - ZOOM_MAX) < 1e-3 && Math.abs(engine.zoom - ZOOM_MAX) < 1e-9, 'it did not spring back to the limit');
  engine.destroy();
});

test('the hovered node brightens over a moment; the brain breathes slowly; both are still with reduced motion', async () => {
  const { engine, display } = await brain(fixtureGraph());
  await settleIt(engine, display);
  engine.setFocus({ hover: 3 });
  await display.frame();
  const first = engine.feel.hover;
  assert.ok(first > 0 && first < 0.6, `the hover snapped in (${first.toFixed(2)})`);
  await display.frames(40);
  assert.ok(engine.feel.hover > 0.98, `the hover never finished easing in (${engine.feel.hover.toFixed(2)})`);
  const breaths = [];
  for (let k = 0; k < 120; k += 1) { await display.frame(50); breaths.push(engine.feel.breath); }
  const lo = Math.min(...breaths);
  const hi = Math.max(...breaths);
  assert.ok(hi > 1.02 && lo < 0.98 && hi < 1.05 && lo > 0.95, `breath ${lo.toFixed(3)}..${hi.toFixed(3)}`);
  engine.setEnv({ reducedMotion: true });
  engine.setFocus({ hover: 5 });
  await display.frame();
  assert.equal(engine.feel.hover, 1);
  assert.equal(engine.feel.breath, 1);
  engine.destroy();
});

test('now and then a signal fires on from where it landed: short chains, like neurons', async () => {
  const { engine, display } = await brain(longGraph(270));
  await settleIt(engine, display);
  const before = { signals: engine.stats.signals, cascades: engine.stats.cascades };
  await display.frames(600);
  assert.ok(engine.stats.signals - before.signals >= 8, 'hardly any signals ran');
  assert.ok(engine.stats.cascades > before.cascades, 'no signal ever fired on');
  engine.destroy();
});
