// The Memory view's Brain mode: what the core's `memory_graph` becomes on
// screen (src/app/views/brain/model.js). Pure: no React, no GL.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  KINDS, KIND_LABELS, kindColor, toModel, openTarget, matchQuery, highlight, nodeRadius, describe, counts,
} from '../src/app/views/brain/model.js';
import { PALETTE } from '../src/app/stage/orb/palette.js';
import { fixtureGraph, longGraph } from '../src/app/fixtures/graph.js';

const tiny = {
  nodes: [
    { id: 'me', kind: 'me', label: 'You', weight: 9, file: 'me', date: '2026-05-10' },
    { id: 'f:projects/acme-website', kind: 'project', label: 'Acme website', weight: 6, file: 'projects/acme-website' },
    { id: 'p:alex', kind: 'person', label: 'Alex Rivera', weight: 3, file: 'people', date: '2026-05-10' },
    { id: 'l:1', kind: 'lesson', label: 'Send the screenshot with the review', weight: 2 },
    { id: 'x:1', kind: 'fact', label: 'Works on the Acme website', weight: 2, file: 'me', date: '2026-05-02' },
    { id: 'q:odd', kind: 'spaceship', label: 'Unknown kind', weight: 1 },
  ],
  edges: [
    { a: 'me', b: 'x:1', why: 'in You' },
    { a: 'x:1', b: 'f:projects/acme-website', why: 'names Acme website' },
    { a: 'p:alex', b: 'f:projects/acme-website', why: 'who: runs design at Acme Corp' },
    { a: 'l:1', b: 'f:projects/acme-website', why: 'names Acme website (lesson)' },
    { a: 'f:projects/acme-website', b: 'p:alex', why: 'a duplicate pair' },
    { a: 'me', b: 'me', why: 'a self link' },
    { a: 'me', b: 'p:nobody', why: 'to a node that is not there' },
  ],
};

test('every kind has a word, a colour from the orb palette in both themes, and the legend order', () => {
  assert.deepEqual(KINDS, ['me', 'project', 'person', 'lesson', 'fact', 'file']);
  const seen = new Set();
  for (const kind of KINDS) {
    assert.ok(KIND_LABELS[kind], kind);
    const dark = kindColor(kind, 'dark');
    const light = kindColor(kind, 'light');
    assert.match(dark, /^#[0-9A-F]{6}$/);
    assert.ok(Object.values(PALETTE.dark).some(p => p.core === dark), `${kind}: not an orb colour`);
    assert.ok(Object.values(PALETTE.light).some(p => p.core === light), `${kind}: not an orb colour (light)`);
    seen.add(dark);
  }
  assert.equal(seen.size, KINDS.length, 'two kinds share a colour');
  assert.equal(kindColor('fact', 'dark'), PALETTE.dark.idle.core, 'a fact is not in the accent (idle) colour');
});

test('the core graph maps to a model: unknown kinds become files, bad edges are dropped, pairs are once', () => {
  const m = toModel(tiny);
  assert.equal(m.n, 6);
  assert.deepEqual(m.ids.slice(0, 2), ['me', 'f:projects/acme-website']);
  assert.equal(m.kind[m.index.get('q:odd')], KINDS.indexOf('file'));
  assert.equal(m.e, 4, 'self links, links to missing nodes and duplicate pairs were kept');
  assert.equal(m.edges.length, 8);
  assert.equal(m.whys.length, 4);
  const acme = m.index.get('f:projects/acme-website');
  assert.equal(m.degree[acme], 3);
  assert.deepEqual([...m.neighbours[acme]].map(i => m.ids[i]).sort(), ['l:1', 'p:alex', 'x:1']);
  assert.equal(m.me, 0);
  assert.deepEqual(counts(m), { me: 1, project: 1, person: 1, lesson: 1, fact: 1, file: 1 });
  // A line held in its file pulls and shows less than a link that names something.
  assert.deepEqual([...m.strength], [0.35, 1, 1, 1].map(v => Math.fround(v)));
});

test('an empty or broken answer is an empty model', () => {
  for (const bad of [null, undefined, {}, { nodes: 'x' }, { nodes: [], edges: null }]) {
    const m = toModel(bad);
    assert.equal(m.n, 0);
    assert.equal(m.e, 0);
    assert.equal(m.me, -1);
  }
  const m = toModel({ nodes: [{ id: 'a', kind: 'fact', label: '' }, { kind: 'fact', label: 'no id' }, { id: 'a', kind: 'fact', label: 'twice' }], edges: [] });
  assert.equal(m.n, 1, 'a node without an id, or the same id twice, was kept');
  assert.equal(m.labels[0], 'a', 'a node with no label shows its id');
});

test('size grows with weight, you largest, inside fixed bounds', () => {
  const small = nodeRadius(1, 'fact');
  const mid = nodeRadius(9, 'fact');
  const big = nodeRadius(400, 'project');
  assert.ok(small >= 2 && small < mid && mid < big);
  assert.ok(big <= 13);
  assert.ok(nodeRadius(1, 'me') > big);
});

test('a click opens what the List view opens: the memory file it lives in; a node with no file opens nothing', () => {
  const m = toModel(tiny);
  assert.deepEqual(openTarget(m, m.index.get('x:1')), { view: 'memory', sel: 'me' });
  assert.deepEqual(openTarget(m, m.index.get('f:projects/acme-website')), { view: 'memory', sel: 'projects/acme-website' });
  assert.deepEqual(openTarget(m, m.index.get('p:alex')), { view: 'memory', sel: 'people' });
  assert.equal(openTarget(m, m.index.get('l:1')), null);
  assert.equal(openTarget(m, -1), null);
});

test('search matches labels without case or Arabic letter forms, and counts', () => {
  const m = toModel({ nodes: [
    { id: 'a', kind: 'project', label: 'Garden' }, { id: 'b', kind: 'fact', label: 'The GARDEN shed' },
    { id: 'c', kind: 'project', label: 'حديقة' }, { id: 'd', kind: 'person', label: 'Sam' },
  ], edges: [] });
  const hit = matchQuery(m, '  garden ');
  assert.deepEqual([...hit.lit], [1, 1, 0, 0]);
  assert.equal(hit.count, 2);
  assert.equal(matchQuery(m, 'حديقه').count, 1);
  assert.equal(matchQuery(m, '').count, -1, 'no query should not dim anything');
  assert.equal(matchQuery(m, 'zzz').count, 0);
});

test('hover and selection light the node and its neighbours; search dims the misses; nothing is -1 without a reason', () => {
  const m = toModel(tiny);
  const acme = m.index.get('f:projects/acme-website');
  let h = highlight(m, { hover: -1, selected: -1, query: null });
  assert.ok(h.node.every(v => v === 0) && h.edge.every(v => v === 0));
  h = highlight(m, { hover: acme, selected: -1, query: null });
  assert.equal(h.node[acme], 2);
  for (const i of m.neighbours[acme]) assert.equal(h.node[i], 1);
  assert.equal(h.node[m.me], -1, 'a node that is not a neighbour stays bright while something is lit');
  const lit = [];
  for (let k = 0; k < m.e; k += 1) if (h.edge[k * 2] === 1) lit.push(m.whys[k]);
  assert.deepEqual(lit.sort(), ['names Acme website', 'names Acme website (lesson)', 'who: runs design at Acme Corp']);
  h = highlight(m, { hover: -1, selected: -1, query: matchQuery(m, 'alex') });
  assert.equal(h.node[m.index.get('p:alex')], 2);
  assert.equal(h.node[m.me], -1);
});

test('the tooltip says what it is, of what kind, and when', () => {
  const m = toModel(tiny);
  assert.deepEqual(describe(m, m.index.get('p:alex')), { label: 'Alex Rivera', kind: 'Person', date: '10 May', links: 1 });
  assert.deepEqual(describe(m, m.index.get('l:1')), { label: 'Send the screenshot with the review', kind: 'Lesson', date: '', links: 1 });
  assert.equal(describe(m, 99), null);
});

test('the fixture graphs are well formed and the long one is the 400-node cap', () => {
  for (const g of [fixtureGraph(), longGraph(400)]) {
    const ids = new Set(g.nodes.map(n => n.id));
    assert.equal(ids.size, g.nodes.length);
    for (const e of g.edges) assert.ok(ids.has(e.a) && ids.has(e.b) && e.a !== e.b && e.why);
    for (const n of g.nodes) assert.ok(KINDS.includes(n.kind) && n.label && n.weight >= 1);
  }
  const long = toModel(longGraph(400));
  assert.equal(long.n, 400);
  assert.ok(long.e > 400, 'the long graph is not dense enough to test with');
  assert.deepEqual(longGraph(400), longGraph(400), 'the long fixture is not deterministic');
});
