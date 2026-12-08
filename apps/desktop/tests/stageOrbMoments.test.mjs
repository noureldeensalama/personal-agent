// The orb engine playing the inner-life moments (src/app/stage/orb/engine.js),
// through its canvas-2D fallback on a fake display: the GL path cannot run in
// Node, the loop, policy and moment timing around it are the same code. The
// shader's half is checked as source: its uniforms and the mote vertices.
import test from 'node:test';
import assert from 'node:assert/strict';

import { createOrb } from '../src/app/stage/orb/engine.js';
import { framePolicy } from '../src/app/stage/orb/policy.js';
import { buildDots, withMotes, ROLE_MOTE, MOTE_TRAIL } from '../src/app/stage/orb/lattice.js';
import { VERT, FRAG } from '../src/app/stage/orb/shaders.js';
import { MOTES_MAX, MOTE_TRAVEL, reduceRecall, recallItems, recallEnds } from '../src/app/stage/inner.js';
import { fixtureGraph } from '../src/app/fixtures/graph.js';

function fakeCanvas() {
  const calls = { arc: 0, fill: 0, clear: 0, styles: new Set() };
  const ctx = {
    clearRect() { calls.clear += 1; }, beginPath() {}, arc() { calls.arc += 1; }, fill() { calls.fill += 1; },
    set fillStyle(v) { calls.styles.add(v); }, get fillStyle() { return ''; }, globalAlpha: 1,
  };
  return { calls, width: 0, height: 0, getContext: kind => (kind === '2d' ? ctx : null), addEventListener() {}, removeEventListener() {} };
}

function fakeDisplay() {
  let queue = [];
  let id = 0;
  let t = 1000;
  let most = 0;
  return {
    raf(fn) { id += 1; queue.push({ id, fn }); most = Math.max(most, queue.length); return id; },
    caf(handle) { queue = queue.filter(q => q.id !== handle); },
    frame(ms = 1000 / 60) {
      t += ms;
      const now = queue;
      queue = [];
      for (const q of now) q.fn(t);
    },
    frames(n, ms) { for (let k = 0; k < n; k += 1) this.frame(ms); },
    get pending() { return queue.length; },
    get most() { return most; },
    get t() { return t; },
  };
}

// setTimeout stands in for the engine's settle timer; the tests advance it by hand.
function orb(env = {}) {
  const canvas = fakeCanvas();
  const display = fakeDisplay();
  const timers = [];
  const engine = createOrb(canvas, {
    forceCanvas: true, raf: display.raf, caf: display.caf, now: () => display.t,
    setTimer: (fn, ms) => { timers.push({ fn, at: display.t + ms }); return timers.length; }, clearTimer: () => {},
    kindColor: kind => ({ project: [0.6, 0.96, 0.89], person: [0.49, 0.83, 0.99] }[kind] || [0.6, 0.6, 0.6]),
  });
  engine.resize(560, 350, 1, 1);
  engine.setEnv({ visible: true, focused: true, ...env });
  const settle = () => { for (const t of timers.splice(0)) if (t.at <= display.t + 1) t.fn(); else timers.push(t); };
  return { engine, canvas, display, settle };
}

const items = ids => recallItems(ids, fixtureGraph());

test('policy: a moment playing draws at 60 like a blend; hidden still stops it; reduced motion stays still', () => {
  assert.deepEqual(framePolicy({ state: 'idle', moment: true }), { mode: 'live', fps: 60 });
  assert.deepEqual(framePolicy({ state: 'asleep', moment: true }), { mode: 'live', fps: 60 });
  assert.deepEqual(framePolicy({ state: 'idle', moment: true, visible: false }), { mode: 'stopped', fps: 0 });
  assert.deepEqual(framePolicy({ state: 'idle', moment: true, reducedMotion: true }), { mode: 'static', fps: 0 });
  assert.deepEqual(framePolicy({ state: 'idle', moment: true, focused: false }), { mode: 'live', fps: 30 });
});

test('idle costs nothing extra; a recall plays at 60 fps and the orb goes back to 30 when it has landed', () => {
  const { engine, canvas, display, settle } = orb();
  assert.equal(engine.kind, 'canvas2d');
  display.frames(10);
  assert.equal(engine.stats.policy, '30 fps');
  const arcsAtRest = canvas.calls.arc;
  const drawsAtRest = engine.stats.frames;
  display.frames(10);
  const perDrawAtRest = (canvas.calls.arc - arcsAtRest) / (engine.stats.frames - drawsAtRest);
  assert.equal(perDrawAtRest, engine.stats.dots, 'a still orb draws more than its dots');

  const T = 50_000;
  const burst = reduceRecall(null, items(['f:projects/acme-website', 'p:alex']), T);
  // The moment is timed on the window's clock; the engine is told how far its own clock is from it.
  const offset = display.t - T;
  engine.recall(burst, offset);
  assert.equal(engine.stats.policy, '60 fps', 'a recall did not raise the frame rate');
  assert.equal(engine.stats.moments, 1);
  display.frames(20);
  assert.ok(engine.stats.motes > 0, 'no mote was drawn in flight');
  // Each mote in flight is a few more circles over the dots, never a second pass over them.
  const arcs0 = canvas.calls.arc;
  const draws0 = engine.stats.frames;
  display.frame();
  assert.equal(engine.stats.frames - draws0, 1);
  const extra = canvas.calls.arc - arcs0 - perDrawAtRest;
  assert.ok(extra > 0 && extra <= MOTES_MAX * 3, `${extra} extra circles a frame`);
  assert.ok(canvas.calls.styles.has('rgb(153,245,227)'), 'the project mote is not the Brain\'s project colour');
  // Through to the end of the moment, then back to rest.
  while (display.t < recallEnds(burst) + offset + 40) display.frame();
  settle();
  assert.equal(engine.stats.policy, '30 fps', 'the orb kept drawing at 60 after the moment');
  const motes = engine.stats.motes;
  display.frames(30);
  assert.equal(engine.stats.motes, motes, 'motes drawn after the moment ended');
  assert.ok(display.most <= 1, `${display.most} frames queued at once`);
});

test('a hidden window plays nothing, and reduced motion shows no motes (the name over the orb is the indicator)', () => {
  const hidden = orb({ visible: false });
  const T = 10_000;
  hidden.engine.recall(reduceRecall(null, items(['p:alex']), T), hidden.display.t - T);
  assert.equal(hidden.engine.stats.policy, 'stopped');
  assert.equal(hidden.display.pending, 0, 'a hidden orb asked for a frame');

  const still = orb({ reducedMotion: true });
  still.display.frames(3);
  still.engine.recall(reduceRecall(null, items(['p:alex']), T), still.display.t - T);
  still.display.frames(30);
  assert.equal(still.engine.stats.motes, 0);
  assert.equal(still.engine.stats.policy, 'static');
  assert.equal(still.display.pending, 0, 'a still orb kept drawing');
});

test('the kind of work: set without a frame storm, eased in, and held still under reduced motion', () => {
  const { engine, display } = orb();
  engine.setState('working', true);
  display.frames(5);
  engine.setActivity('web');
  assert.equal(engine.stats.activity, 'web');
  display.frames(2);
  assert.ok(engine.frame.web > 0 && engine.frame.web < 1, 'the web look jumped in');
  display.frames(60);
  assert.ok(engine.frame.web > 0.95);
  assert.ok(engine.frame.screen < 0.05 && engine.frame.tool < 0.05);
  engine.setActivity('screen');
  display.frames(60);
  assert.ok(engine.frame.screen > 0.95 && engine.frame.web < 0.05);
  engine.setActivity('nonsense');
  display.frames(60);
  assert.ok(engine.frame.screen < 0.05);
  // A tool turns the streams faster.
  const before = engine.frame.orbit;
  display.frames(30);
  const plain = engine.frame.orbit - before;
  engine.setActivity('tool');
  display.frames(60);
  const at = engine.frame.orbit;
  display.frames(30);
  assert.ok(engine.frame.orbit - at > plain * 1.4, 'a tool did not quicken the sparks');
  assert.ok(display.most <= 1);

  const still = orb({ reducedMotion: true });
  still.engine.setActivity('screen');
  still.display.frames(2);
  assert.equal(still.engine.frame.screen, 1, 'reduced motion eased instead of showing it at once');
});

test('the shader: mote vertices ride after the dots, drawn only while one flies; ripples and work read four uniforms', () => {
  const base = buildDots(2500);
  const dots = withMotes(base, MOTES_MAX);
  assert.equal(dots.n, 2500);
  assert.equal(dots.extra, MOTES_MAX * MOTE_TRAIL);
  assert.equal(dots.pos.length, (2500 + dots.extra) * 3);
  assert.deepEqual(dots.seeds.slice(0, 2500 * 4), base.seeds, 'the surface dots changed');
  for (let k = 0; k < MOTES_MAX; k += 1) {
    for (let j = 0; j < MOTE_TRAIL; j += 1) {
      const i = (2500 + k * MOTE_TRAIL + j) * 4;
      assert.equal(dots.seeds[i], k);
      assert.equal(dots.seeds[i + 1], ROLE_MOTE);
      assert.ok(dots.seeds[i + 2] >= 0 && dots.seeds[i + 2] <= 1);
    }
  }
  for (const name of ['uAct', 'uMote', 'uLand', 'uMoteC', 'uRecall']) assert.match(VERT, new RegExp(`uniform [^;]+ ${name}\\b`), name);
  assert.match(VERT, new RegExp(`uMote\\[${MOTES_MAX}\\]`));
  assert.match(VERT, /if \(uRecall > 0\.5\)/, 'the ripple loop runs when nothing has landed');
  assert.match(FRAG, /vSoft/);
  assert.ok(MOTE_TRAVEL > 600 && MOTE_TRAVEL < 2000);
});
