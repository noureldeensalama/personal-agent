// The Brain mode's force layout (src/app/views/brain/layout.js): it settles
// inside a brain silhouette (shape.js), two hemispheres with the fissure
// between them, each kind in its lobe; it cools, and stops.
import test from 'node:test';
import assert from 'node:assert/strict';

import { createLayout, step, settle, ALPHA_MIN, MAX_STEPS } from '../src/app/views/brain/layout.js';
import { GAP, ME, inside, insideAny } from '../src/app/views/brain/shape.js';
import { toModel, KINDS } from '../src/app/views/brain/model.js';
import { fixtureGraph, longGraph } from '../src/app/fixtures/graph.js';

const dist = (p, i, j) => Math.hypot(p[i * 3] - p[j * 3], p[i * 3 + 1] - p[j * 3 + 1], p[i * 3 + 2] - p[j * 3 + 2]);

function settled(graph) {
  const m = toModel(graph);
  const L = createLayout(m);
  const steps = settle(L, m);
  return { m, L, steps };
}

test('the same graph lays out the same way every time', () => {
  const m = toModel(fixtureGraph());
  const a = createLayout(m);
  const b = createLayout(m);
  for (let k = 0; k < 40; k += 1) { step(a, m); step(b, m); }
  assert.deepEqual(a.pos, b.pos);
});

for (const n of [400, 270]) {
  test(`${n} nodes: it cools and stops, every node inside the brain, none in the fissure, you at the core`, () => {
    const { m, L, steps } = settled(longGraph(n));
    assert.ok(steps <= MAX_STEPS, `${steps} steps`);
    assert.ok(L.alpha < ALPHA_MIN && L.settled);
    assert.equal(step(L, m), false, 'a settled layout still moves');
    for (let i = 0; i < m.n; i += 1) {
      const [x, y, z] = [L.pos[i * 3], L.pos[i * 3 + 1], L.pos[i * 3 + 2]];
      assert.ok(Number.isFinite(x) && Number.isFinite(y) && Number.isFinite(z));
      assert.ok(inside(x, y, z, L.side[i]), `${m.ids[i]} (${KINDS[m.kind[i]]}) is outside its part of the brain`);
      assert.ok(insideAny(x, y, z));
      if (L.side[i] !== 0) {
        assert.ok(x * L.side[i] >= GAP - 1e-6, `${m.ids[i]} is in the fissure`);
      }
    }
    assert.deepEqual([...L.pos.slice(m.me * 3, m.me * 3 + 3)].map(v => Math.round(v * 1e4) / 1e4), ME.map(v => Math.round(v * 1e4) / 1e4));
    // A volume, not a disc: it fills the brain across, up and through.
    const mean = [0, 1, 2].map(a => { let t = 0; for (let i = 0; i < m.n; i += 1) t += L.pos[i * 3 + a]; return t / m.n; });
    const sd = [0, 1, 2].map(a => { let t = 0; for (let i = 0; i < m.n; i += 1) t += (L.pos[i * 3 + a] - mean[a]) ** 2; return Math.sqrt(t / m.n); });
    assert.ok(Math.min(...sd) > Math.max(...sd) * 0.45, `a flat layout: spread ${sd.map(v => v.toFixed(2)).join(', ')}`);
  });
}

test('both hemispheres are used, the kinds sit in their lobes, and linked things sit close', () => {
  const { m, L } = settled(longGraph(400));
  let left = 0;
  let right = 0;
  for (let i = 0; i < m.n; i += 1) { if (L.side[i] < 0) left += 1; if (L.side[i] > 0) right += 1; }
  assert.ok(left > m.n * 0.35 && right > m.n * 0.35, `${left} left, ${right} right`);
  const mean = (kind, axis) => {
    let s = 0;
    let c = 0;
    for (let i = 0; i < m.n; i += 1) if (KINDS[m.kind[i]] === kind) { s += L.pos[i * 3 + axis]; c += 1; }
    return s / c;
  };
  // Frontal (projects) in front of occipital (facts); temporal (people) below parietal (lessons).
  assert.ok(mean('project', 2) - mean('fact', 2) > 0.5, 'the projects are not in front');
  assert.ok(mean('lesson', 1) - mean('person', 1) > 0.25, 'the people are not below the lessons');
  let linked = 0;
  let w = 0;
  for (let k = 0; k < m.e; k += 1) { if (m.strength[k] < 1) continue; linked += dist(L.pos, m.edges[k * 2], m.edges[k * 2 + 1]); w += 1; }
  linked /= w;
  let any = 0;
  let c = 0;
  for (let i = 0; i < m.n; i += 7) for (let j = 3; j < m.n; j += 11) if (i !== j) { any += dist(L.pos, i, j); c += 1; }
  any /= c;
  assert.ok(linked < any, `linked ${linked.toFixed(3)} vs any ${any.toFixed(3)}`);
});

test('a refreshed graph keeps where everything was and settles quickly', () => {
  const first = longGraph(300);
  const m1 = toModel(first);
  const L1 = createLayout(m1);
  settle(L1, m1);
  const grown = { nodes: [...first.nodes, { id: 'x:new', kind: 'fact', label: 'A new line', weight: 2, file: 'me' }], edges: [...first.edges, { a: 'me', b: 'x:new', why: 'in You' }] };
  const m2 = toModel(grown);
  const L2 = createLayout(m2, L1);
  const i = m2.index.get('f:projects/p0');
  const j = m1.index.get('f:projects/p0');
  assert.deepEqual([...L2.pos.slice(i * 3, i * 3 + 3)], [...L1.pos.slice(j * 3, j * 3 + 3)]);
  assert.ok(L2.alpha < 0.5, 'a small change reheats the whole layout');
  assert.ok(settle(L2, m2) < MAX_STEPS * 0.7);
  const k = m2.index.get('x:new');
  assert.ok(inside(L2.pos[k * 3], L2.pos[k * 3 + 1], L2.pos[k * 3 + 2], L2.side[k]));
  // The same graph again does not move at all.
  const L3 = createLayout(m2, L2);
  assert.equal(L3.settled, true);
});

test('an empty graph is settled at once', () => {
  const m = toModel({ nodes: [], edges: [] });
  const L = createLayout(m);
  assert.equal(L.settled, true);
  assert.equal(step(L, m), false);
});

test('one step of the 400-node cap fits in a frame on this machine', () => {
  const m = toModel(longGraph(400));
  const L = createLayout(m);
  for (let k = 0; k < 10; k += 1) step(L, m);
  const t0 = performance.now();
  for (let k = 0; k < 60; k += 1) step(L, m);
  const per = (performance.now() - t0) / 60;
  assert.ok(per < 4, `${per.toFixed(2)} ms a step`);
});
