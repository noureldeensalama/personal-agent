// The orb's inner life (src/app/stage/inner.js): what the agent does inside a
// turn, as moments the orb plays. Recall (`memory_used`) becomes motes that
// drift in and ripple where they land; a turn's plan (`turn_plan`, held by
// turnPlan.js) becomes a thin ring of steps; the live tool step picks a kind of
// motion. All pure: the frames go in, visual intents and timers come out.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  MOTES_MAX, MOTE_STAGGER, MOTE_TRAVEL, RIPPLE_MS, LABEL_MS, REPEAT_MS,
  recallItems, stateGraph, reduceRecall, recallEnds, sampleRecall, recallLabelOf, moteAngle, motePoint, landingOf,
  stepKind, activityOf,
  PLAN_INITIAL, PLAN_MAX, PLAN_LINGER, PLAN_FADE, PLAN_STALE, newestPlan, reducePlan, planView, ringSegments, arcPath,
  innerStore, takeRecall, startRing, endPlan, resetInner,
} from '../src/app/stage/inner.js';
import { reducePlan as reducePlans, PLAN_INITIAL as PLANS_INITIAL, planStore } from '../src/app/turnPlan.js';
import { solve, glanceRect } from '../src/app/stage/layout.js';
import { createStore } from '../src/app/store.js';
import { createAppSocket } from '../src/app/socket.js';
import { fixtureGraph } from '../src/app/fixtures/graph.js';

const T = 1_000_000;

/* ---- recall ---------------------------------------------------------------- */

test('recalled ids become motes with the Brain\'s kind and a name, each once, at most six', () => {
  const graph = fixtureGraph();
  const items = recallItems(['f:projects/acme-website', 'me', 'p:alex', 'f:people', 'p:alex'], graph);
  assert.deepEqual(items.map(i => [i.id, i.kind, i.label]), [
    ['f:projects/acme-website', 'project', 'Acme website'],
    ['me', 'me', 'You'],
    ['p:alex', 'person', 'Alex'],
    ['f:people', 'file', 'People'],
  ]);
  // Without the graph (the Brain was never opened): the kind from the id, the name from its slug.
  const bare = recallItems(['f:projects/garden-notes', 'p:sam-lee', 'f:journal/may', 'me'], null);
  assert.deepEqual(bare.map(i => [i.kind, i.label]), [['project', 'Garden Notes'], ['person', 'Sam Lee'], ['file', 'May'], ['me', 'You']]);
  const many = recallItems(Array.from({ length: 10 }, (_, i) => `p:p${i}`), null);
  assert.equal(many.length, MOTES_MAX);
  assert.deepEqual(recallItems([], graph), []);
  assert.deepEqual(recallItems(['', 7, null], graph), []);
});

test('without the Brain\'s graph, the window\'s own document names what was recalled (memory titles)', () => {
  const data = {
    memory: { files: [{ id: 'me', title: 'About you' }, { id: 'projects/acme-website', title: 'Acme website' }, { id: 'lessons', title: 'Lessons' }, { id: '', title: 'x' }, null] },
  };
  const g = stateGraph(data);
  assert.deepEqual(g.nodes.map(n => [n.id, n.kind, n.label]), [
    ['me', 'me', 'About you'],
    ['f:projects/acme-website', 'project', 'Acme website'],
    ['f:lessons', 'file', 'Lessons'],
  ]);
  const items = recallItems(['f:projects/acme-website', 'p:priya-shah'], g);
  assert.deepEqual(items.map(i => i.label), ['Acme website', 'Priya Shah']);
  assert.deepEqual(stateGraph(null).nodes, []);
});

test('a recall is one moment: motes launched a beat apart from above and the sides, never from under the orb', () => {
  const items = recallItems(['f:projects/acme-website', 'p:alex', 'f:people'], fixtureGraph());
  const b = reduceRecall(null, items, T);
  assert.equal(b.seq, 1);
  assert.deepEqual(b.motes.map(m => m.at), [T, T + MOTE_STAGGER, T + 2 * MOTE_STAGGER]);
  assert.deepEqual(b.motes.map(m => m.kind), ['project', 'person', 'file']);
  // The first comes from high up, beside the name shown over the orb; none comes through the name itself
  // (straight above), and none from under the orb, where the transcript sits.
  for (const seq of [1, 2, 3, 7]) {
    const a0 = moteAngle(0, seq);
    assert.ok(Math.sin(a0) > 0.75, `the first mote comes from ${Math.round((a0 * 180) / Math.PI)}°`);
    const sides = new Set();
    for (let k = 0; k < MOTES_MAX; k += 1) {
      const a = moteAngle(k, seq);
      const deg = Math.round((a * 180) / Math.PI);
      assert.ok(Math.abs(Math.cos(a)) > 0.3, `mote ${k} comes through the name, from ${deg}°`);
      assert.ok(Math.sin(a) > -0.4, `mote ${k} comes in from under the orb, from ${deg}°`);
      sides.add(Math.cos(a) > 0 ? 'right' : 'left');
    }
    assert.equal(sides.size, 2, 'every mote comes from one side');
  }
  assert.notEqual(moteAngle(0, 1), moteAngle(0, 2), 'two moments come in exactly alike');
  assert.equal(b.motes[0].angle, moteAngle(0, b.seq));
  assert.equal(b.label, 'Acme website');
  assert.equal(b.labelKind, 'project');
  assert.equal(b.labelUntil, T + LABEL_MS);
  assert.equal(recallEnds(b), T + 2 * MOTE_STAGGER + MOTE_TRAVEL + RIPPLE_MS);
});

test('on its way in a mote never crosses the glanceables round the calm orb, at any window size', () => {
  for (const [w, h] of [[1116, 760], [1280, 760], [900, 640], [1600, 1000], [760, 900]]) {
    const L = solve({ w, h, scene: 'calm' });
    const { cx, cy, r } = L.orb;
    const rects = L.glance.map(s => glanceRect(s));
    for (let seq = 1; seq <= 13; seq += 1) {
      for (let k = 0; k < MOTES_MAX; k += 1) {
        const a = moteAngle(k, seq);
        for (const t of [0, 0.1, 0.2, 0.3, 0.45]) {
          const p = motePoint(a, t);
          const persp = 1 / (1 - p[2] * 0.17);
          const x = cx + p[0] * persp * r;
          const y = cy - p[1] * persp * r;
          for (const g of rects) {
            const hit = x > g.x - 10 && x < g.x + g.w + 10 && y > g.y - 10 && y < g.y + g.h + 10;
            assert.ok(!hit, `${w}x${h}: mote ${k} of moment ${seq} crosses a glanceable at t=${t}`);
          }
        }
      }
    }
  }
  // It ends on the surface where its ripple starts.
  const a = moteAngle(0, 1);
  const end = motePoint(a, 1);
  const land = landingOf(a);
  for (let i = 0; i < 3; i += 1) assert.ok(Math.abs(end[i] - land[i]) < 1e-9);
});

test('the name shown is the first thing recalled that is not you; you alone show no name', () => {
  const g = fixtureGraph();
  assert.equal(reduceRecall(null, recallItems(['me', 'p:sam'], g), T).label, 'Sam');
  const onlyMe = reduceRecall(null, recallItems(['me'], g), T);
  assert.equal(onlyMe.motes.length, 1);
  assert.equal(onlyMe.label, '');
  assert.equal(recallLabelOf(onlyMe, T + 10), null);
  const b = reduceRecall(null, recallItems(['p:sam'], g), T);
  assert.deepEqual(recallLabelOf(b, T + 100), { text: 'Sam', kind: 'person', seq: 1 });
  assert.equal(recallLabelOf(b, T + LABEL_MS + 1), null, 'the name outstayed its moment');
});

test('several recalls in a row merge into the moment that is playing: new things only, after the last, same name', () => {
  const g = fixtureGraph();
  const first = reduceRecall(null, recallItems(['f:projects/acme-website', 'p:alex'], g), T);
  const merged = reduceRecall(first, recallItems(['p:alex', 'f:people', 'l:3'], g), T + 300);
  assert.equal(merged.seq, first.seq, 'a second burst started on top of the first');
  assert.deepEqual(merged.motes.map(m => m.id), ['f:projects/acme-website', 'p:alex', 'f:people', 'l:3']);
  assert.equal(merged.motes[2].at, T + 300, 'a new mote waited although the last had long left');
  assert.equal(merged.motes[3].at, T + 300 + MOTE_STAGGER);
  assert.equal(merged.label, 'Acme website');
  assert.equal(merged.labelUntil, first.labelUntil, 'the name was held longer by a merge');
  // A merge never goes past six motes.
  const full = reduceRecall(merged, recallItems(['p:a', 'p:b', 'p:c', 'p:d'], null), T + 400);
  assert.equal(full.motes.length, MOTES_MAX);
  // Nothing new: the same object, no new moment.
  assert.equal(reduceRecall(full, recallItems(['p:alex'], g), T + 500), full);
  assert.equal(reduceRecall(full, [], T + 500), full);
});

test('after the moment, the same memories again soon are not played twice; something new is a new moment', () => {
  const g = fixtureGraph();
  const b = reduceRecall(null, recallItems(['f:projects/acme-website'], g), T);
  const end = recallEnds(b);
  assert.equal(reduceRecall(b, recallItems(['f:projects/acme-website'], g), end + 1000), b, 'the same recall replayed at once');
  const later = reduceRecall(b, recallItems(['f:projects/acme-website'], g), end + REPEAT_MS + 1);
  assert.equal(later.seq, 2);
  const other = reduceRecall(b, recallItems(['f:projects/acme-website', 'p:sam'], g), end + 1000);
  assert.equal(other.seq, 2);
  assert.deepEqual(other.motes.map(m => m.id), ['p:sam'], 'what was just shown came again');
  assert.equal(other.label, 'Sam');
});

test('sampling a moment: each mote flies 0..1, then its ripple ages 0..1 where it landed, on the face you see', () => {
  const b = reduceRecall(null, recallItems(['p:a', 'p:b'], null), T);
  const mote = new Float32Array(MOTES_MAX * 4);
  const land = new Float32Array(MOTES_MAX * 4);
  let s = sampleRecall(b, T - 1, mote, land);
  assert.deepEqual(s, { flying: false, rippling: false, live: true });
  assert.equal(mote[3], -1);
  s = sampleRecall(b, T + MOTE_TRAVEL / 2, mote, land);
  assert.equal(s.flying, true);
  assert.ok(Math.abs(mote[3] - 0.5) < 1e-6);
  assert.ok(mote[7] > 0 && mote[7] < 0.5, 'the second mote left with the first');
  assert.equal(land[3], -1, 'a ripple before the mote landed');
  // Its way in is the side it comes from, a unit direction.
  assert.ok(Math.abs(Math.hypot(mote[0], mote[1]) - 1) < 1e-6);
  s = sampleRecall(b, T + MOTE_TRAVEL + RIPPLE_MS / 4, mote, land);
  assert.equal(s.rippling, true);
  assert.equal(mote[3], -1, 'the first mote still flies after landing');
  assert.ok(Math.abs(land[3] - 0.25) < 1e-6);
  const L = [land[0], land[1], land[2]];
  assert.ok(Math.abs(Math.hypot(...L) - 1) < 1e-6, 'the landing point is not on the sphere');
  assert.ok(L[2] > 0.6, 'it landed round the back');
  // It lands on the side it came from.
  assert.ok(L[0] * mote[0] + L[1] * mote[1] > 0);
  s = sampleRecall(b, recallEnds(b), mote, land);
  assert.deepEqual(s, { flying: false, rippling: false, live: false });
  for (let k = 0; k < MOTES_MAX; k += 1) { assert.equal(mote[k * 4 + 3], -1); assert.equal(land[k * 4 + 3], -1); }
  assert.deepEqual(sampleRecall(null, T, mote, land), { flying: false, rippling: false, live: false });
});

test('the socket and the store: memory_used reaches the stage\'s moment through the Brain\'s recall ids', () => {
  resetInner();
  const graph = fixtureGraph();
  assert.equal(takeRecall(['f:projects/acme-website', 'p:jordan-lee'], T, graph), true);
  const r = innerStore.getState().recall;
  assert.equal(r.seq, 1);
  assert.equal(r.label, 'Acme website');
  assert.equal(takeRecall([], T, graph), false);
  assert.equal(innerStore.getState().recall, r);
});

/* ---- what kind of work ------------------------------------------------------ */

test('the live step says what kind of work it is: the web, the screen, or another tool', () => {
  // The core's own phrases (core/activity.py).
  for (const s of ['Searching the web', 'Reading a web page', 'Browsing', 'Opening a page', 'Fetching something']) assert.equal(stepKind(s), 'web', s);
  for (const s of ['Looking at your screen', 'Looking at the screen', 'Clicking', 'Typing', 'Pressing keys', 'Scrolling', 'Dragging', 'Switching apps', "Checking what's open", 'Working on the screen', 'Looking at an image', 'Controlling an app']) assert.equal(stepKind(s), 'screen', s);
  for (const s of ['Running a command', 'Checking memory', 'Reading the notes', 'Looking through files', 'Using memory', 'Updating the plan', '', undefined]) assert.equal(stepKind(s), 'tool', String(s));
});

test('thinking swirls, working moves by its step, and nothing else changes the orb\'s motion', () => {
  assert.equal(activityOf({ orbState: 'thinking', phase: 'thinking' }), 'think');
  assert.equal(activityOf({ orbState: 'working', phase: 'working', step: 'Searching the web' }), 'web');
  assert.equal(activityOf({ orbState: 'working', phase: 'working', step: 'Clicking' }), 'screen');
  assert.equal(activityOf({ orbState: 'working', phase: 'working', step: '' }), 'tool');
  // A task in the strip (no voice turn): its own step.
  const live = [{ kind: 'job', step: '' }, { kind: 'task', step: 'Looking at your screen' }];
  assert.equal(activityOf({ orbState: 'working', phase: 'idle', step: '', live }), 'screen');
  for (const orbState of ['idle', 'listening', 'speaking', 'needs-you', 'error', 'asleep']) assert.equal(activityOf({ orbState, phase: 'idle', step: 'Searching the web', live }), '', orbState);
});

/* ---- the plan --------------------------------------------------------------- */

// The plans are turnPlan.js's: the frames go through its own reducer, as socket.js feeds it, and the ring reads
// the newest plan it holds.
const frame = (items, extra = {}) => ({ role: 'turn_plan', turn: 't1', items, ...extra });
const step = (text, state) => ({ text, state });
let plans = PLANS_INITIAL;
const held = f => { plans = reducePlans(plans, f); return newestPlan(plans); };
const ringOf = (state, f, now, initial = false) => reducePlan(state, { type: 'plan', plan: held(f), initial }, now);

test('the ring reads the newest plan turnPlan.js holds: the turn that wrote last, at most thirty steps', () => {
  plans = PLANS_INITIAL;
  assert.equal(newestPlan(PLANS_INITIAL), null);
  assert.equal(newestPlan(null), null);
  held(frame([step('A', 'doing')]));
  assert.equal(held({ role: 'turn_plan', turn: 't2', items: [step('X', 'todo')] }).turn, 't2');
  assert.equal(held(frame([step('A', 'done'), step('B', 'doing')])).turn, 't1', 'an update of an older turn is not the newest');
  const big = held({ role: 'turn_plan', turn: 't3', items: Array.from({ length: 40 }, (_, i) => step(`s${i}`, 'todo')) });
  assert.equal(reducePlan(PLAN_INITIAL, { type: 'plan', plan: big }, T).items.length, PLAN_MAX);
});

test('a plan arrives, fills as its steps finish, and fades a few seconds after the turn ends', () => {
  plans = PLANS_INITIAL;
  let p = ringOf(PLAN_INITIAL, frame([step('Read', 'doing'), step('Draft', 'todo'), step('Send', 'todo')]), T);
  assert.equal(p.seq, 1);
  let v = planView(p, T + 10);
  assert.deepEqual([v.show, v.fading, v.done, v.of, v.doing], [true, false, 0, 3, 0]);
  p = ringOf(p, frame([step('Read', 'done'), step('Draft', 'doing'), step('Send', 'todo')]), T + 1000);
  assert.equal(p.seq, 1, 'the same turn\'s plan began again');
  v = planView(p, T + 1000);
  assert.deepEqual([v.done, v.doing, v.endedAt], [1, 1, 0]);
  // Nothing new in the store: the same ring, nothing redrawn.
  assert.equal(reducePlan(p, { type: 'plan', plan: newestPlan(plans) }, T + 1100), p);
  // The core's closing frame: done, with the last items.
  p = ringOf(p, frame([step('Read', 'done'), step('Draft', 'done'), step('Send', 'todo')], { done: true }), T + 2000);
  v = planView(p, T + 2000);
  assert.equal(v.show, true);
  assert.equal(v.until, T + 2000 + PLAN_LINGER);
  v = planView(p, T + 2000 + PLAN_LINGER + 1);
  assert.deepEqual([v.show, v.fading], [true, true]);
  assert.equal(v.until, T + 2000 + PLAN_LINGER + PLAN_FADE);
  v = planView(p, T + 2000 + PLAN_LINGER + PLAN_FADE);
  assert.deepEqual([v.show, v.gone], [false, true]);
});

test('every step settled ends the plan by itself; a step added after that takes it back', () => {
  plans = PLANS_INITIAL;
  let p = ringOf(PLAN_INITIAL, frame([step('A', 'done'), step('B', 'failed')]), T);
  assert.equal(p.endedAt, T);
  assert.equal(planView(p, T).failed, 1);
  p = ringOf(p, frame([step('A', 'done'), step('B', 'failed'), step('C', 'doing')]), T + 500);
  assert.equal(p.endedAt, 0, 'the brain kept going but the ring left');
});

test('the voice\'s turn ending ends its plan; another turn\'s end does not; a plan for a turn already over shows and goes', () => {
  plans = PLANS_INITIAL;
  let p = ringOf(PLAN_INITIAL, frame([step('A', 'doing')]), T);
  assert.equal(reducePlan(p, { type: 'end', turn: 'other' }, T + 10).endedAt, 0);
  p = reducePlan(p, { type: 'end', turn: 't1' }, T + 20);
  assert.equal(p.endedAt, T + 20);
  plans = PLANS_INITIAL;
  const q = reducePlan(ringOf(PLAN_INITIAL, frame([step('A', 'doing')]), T), { type: 'end', turn: '' }, T + 5);
  assert.equal(q.endedAt, T + 5, 'a turn of unknown id (the voice\'s own) did not end what is up');
  plans = PLANS_INITIAL;
  let late = reducePlan(PLAN_INITIAL, { type: 'end', turn: 't9' }, T);
  late = ringOf(late, { role: 'turn_plan', turn: 't9', items: [step('A', 'doing')] }, T + 50);
  assert.equal(late.endedAt, T + 50);
});

test('a new turn\'s plan replaces the last; one never ended goes stale; one already over when the stage came up is not drawn', () => {
  plans = PLANS_INITIAL;
  let p = ringOf(PLAN_INITIAL, frame([step('A', 'doing')]), T);
  p = ringOf(p, { role: 'turn_plan', turn: 't2', items: [step('X', 'todo'), step('Y', 'todo')] }, T + 100);
  assert.equal(p.seq, 2);
  assert.equal(p.turn, 't2');
  assert.equal(planView(p, T + 100).of, 2);
  assert.equal(planView(PLAN_INITIAL, T).show, false);
  assert.equal(planView(p, T + 100 + PLAN_STALE + PLAN_LINGER + PLAN_FADE + 1).show, false);
  assert.equal(planView(p, T + 100 + PLAN_STALE - 1).until, T + 100 + PLAN_STALE + PLAN_LINGER);
  // The stage comes up: a finished plan in the store is old news; a live one is drawn.
  plans = PLANS_INITIAL;
  const old = ringOf(PLAN_INITIAL, frame([step('A', 'done'), step('B', 'todo')], { done: true }), T, true);
  assert.equal(planView(old, T).show, false);
  plans = PLANS_INITIAL;
  const live = ringOf(PLAN_INITIAL, frame([step('A', 'doing')]), T, true);
  assert.equal(planView(live, T).show, true);
});

test('the ring: one arc per step, clockwise from twelve, equal, with a gap between each', () => {
  for (const n of [1, 2, 3, 5, 8, 12, 20, PLAN_MAX]) {
    const segs = ringSegments(n);
    assert.equal(segs.length, n);
    const span = segs[0].a1 - segs[0].a0;
    let total = 0;
    segs.forEach((s, i) => {
      assert.ok(Math.abs(s.a1 - s.a0 - span) < 1e-9, 'unequal arcs');
      total += s.a1 - s.a0;
      if (i) assert.ok(s.a0 > segs[i - 1].a1, 'arcs overlap');
    });
    const gap = n > 1 ? segs[1].a0 - segs[0].a1 : 2 * Math.PI - span;
    assert.ok(gap > 0.04 && gap < 0.2, `gap ${gap} for ${n}`);
    assert.ok(span > gap, `${n} steps are dots, not arcs`);
    assert.ok(Math.abs(total + n * gap - 2 * Math.PI) < 1e-9);
    // Centred on twelve o'clock: the first starts half a gap after it.
    assert.ok(Math.abs(segs[0].a0 - gap / 2) < 1e-9);
  }
  assert.deepEqual(ringSegments(0), []);
  // 12 o'clock is (0, -r) in SVG; a quarter turn clockwise is (r, 0).
  assert.equal(arcPath(0, Math.PI / 2, 10), 'M0 -10A10 10 0 0 1 10 0');
  assert.match(arcPath(0.1, 4, 10), /A10 10 0 1 1 /, 'a long arc must take the large sweep');
});

test('turn_plan from the socket reaches the ring through turnPlan.js; its closing frame starts the fade', () => {
  resetInner();
  planStore.replace(PLANS_INITIAL);
  startRing();
  startRing();
  const transport = { send() { return true; }, onFrame() {}, onLink() {}, start() { return true; } };
  const s = createAppSocket(transport, createStore({ link: 'loading', error: '', data: null }), { stage: false, chat: false });
  s.onFrame({ role: 'turn_plan', turn: 't7', session: 's', items: [step('Read', 'doing'), step('Draft', 'todo')], at: 1794484957.2, done: false, content: 'step 1 of 2: Read' });
  let p = innerStore.getState().plan;
  assert.equal(p.turn, 't7');
  assert.equal(p.items.length, 2);
  assert.equal(p.endedAt, 0);
  s.onFrame({ role: 'turn_plan', turn: 't7', items: [step('Read', 'done'), step('Draft', 'doing')], done: false });
  assert.equal(innerStore.getState().plan.items[1].state, 'doing');
  assert.equal(innerStore.getState().plan.endedAt, 0);
  s.onFrame({ role: 'turn_plan', turn: 't7', items: [step('Read', 'done'), step('Draft', 'done')], done: true });
  p = innerStore.getState().plan;
  assert.ok(p.endedAt > 0);
  assert.equal(planView(p, p.endedAt + PLAN_LINGER + PLAN_FADE).show, false);
  // The voice's turn ending says the same: the fade keeps its time.
  endPlan('t7', p.endedAt + 500);
  assert.equal(innerStore.getState().plan.endedAt, p.endedAt);
  planStore.replace(PLANS_INITIAL);
  resetInner();
  assert.equal(innerStore.getState().plan.items.length, 0);
});
