// The Brain's silhouette (src/app/views/brain/shape.js): two hemispheres with
// a fissure between them, lobes, a midline core and the stem; the decorative
// dust that draws its outline and folds.
import test from 'node:test';
import assert from 'node:assert/strict';

import { GAP, LOBES, ME, regionOf, inside, insideAny, contain, sideOf, lobeOf, dust } from '../src/app/views/brain/shape.js';
import { KINDS } from '../src/app/views/brain/model.js';

test('the silhouette: two hemispheres, the fissure between them, the core and the stem on the midline', () => {
  assert.ok(insideAny(0.42, 0.1, 0) && insideAny(-0.42, 0.1, 0), 'a hemisphere is missing');
  assert.ok(!insideAny(0, 0.45, 0), 'the top of the fissure is filled');
  assert.ok(!insideAny(GAP * 0.5, 0.3, 0.4), 'a point in the fissure counts as inside a hemisphere');
  assert.ok(inside(ME[0], ME[1], ME[2], 0), 'your place is not inside the core');
  assert.ok(insideAny(0, -0.75, -0.24), 'there is no stem');
  assert.ok(insideAny(0.5, -0.3, 0.2) && insideAny(0.25, -0.5, -0.62), 'a temporal lobe or the cerebellum is missing');
  assert.ok(!insideAny(0, 0, 1.3) && !insideAny(1.2, 0, 0) && !insideAny(0, 1, 0));
  // Mirror images.
  for (const [x, y, z] of [[0.3, 0.2, 0.5], [0.6, -0.25, 0.1], [0.2, -0.5, -0.6]]) assert.equal(inside(x, y, z, 1), inside(-x, y, z, -1));
});

test('every kind has a lobe inside its own region; the hemispheres mirror each other', () => {
  for (const kind of KINDS) {
    for (const side of kind === 'me' ? [0] : [-1, 1]) {
      const [x, y, z] = lobeOf(kind, side);
      assert.ok(inside(x, y, z, side), `${kind} (${side}) has its lobe outside its region`);
    }
  }
  assert.deepEqual(lobeOf('person', -1), [-LOBES.person[0], LOBES.person[1], LOBES.person[2]]);
  // Frontal before parietal and occipital; temporal below parietal.
  assert.ok(LOBES.project[2] > LOBES.lesson[2] && LOBES.project[2] > LOBES.fact[2]);
  assert.ok(LOBES.person[1] < LOBES.lesson[1]);
});

test('sides: you on the midline, everything else in one hemisphere, stably', () => {
  assert.equal(sideOf('me', 'me'), 0);
  let left = 0;
  for (let i = 0; i < 400; i += 1) {
    const s = sideOf(`x:${i}`, 'fact');
    assert.ok(s === 1 || s === -1);
    assert.equal(s, sideOf(`x:${i}`, 'fact'));
    if (s < 0) left += 1;
  }
  assert.ok(left > 160 && left < 240, `${left} of 400 on the left: the hemispheres are lopsided`);
});

test('contain puts any point inside its region and out of the fissure, and leaves an inside point alone', () => {
  const out = [0, 0, 0];
  for (const side of [-1, 0, 1]) {
    for (let i = 0; i < 300; i += 1) {
      const p = [Math.sin(i * 1.7) * 2, Math.cos(i * 2.3) * 2, Math.sin(i * 0.9 + 1) * 2];
      contain(p[0], p[1], p[2], side, out);
      assert.ok(inside(out[0], out[1], out[2], side), `side ${side}: (${p.map(v => v.toFixed(2))}) was not brought inside`);
      if (side !== 0) assert.ok(out[0] * side >= GAP - 1e-6, 'a point was left in the fissure');
    }
  }
  contain(0.4, 0.1, 0.1, 1, out);
  assert.deepEqual(out.map(v => Math.round(v * 1e6) / 1e6), [0.4, 0.1, 0.1]);
  assert.equal(regionOf(1).length, 3);
});

test('the dust draws the outline and its folds: on the surface, never in the fissure, not every surface point', () => {
  const d = dust();
  const n = d.pos.length / 3;
  assert.ok(n > 5000 && n < 12000, `${n} dust points`);
  assert.equal(d.glow.length, n);
  assert.deepEqual(dust().pos, d.pos, 'the dust is not deterministic');
  let fissure = 0;
  for (let i = 0; i < n; i += 1) {
    const [x, y, z] = [d.pos[i * 3], d.pos[i * 3 + 1], d.pos[i * 3 + 2]];
    assert.ok(insideAny(x, y, z), `dust point ${i} is outside the brain`);
    if (Math.abs(x) < GAP * 0.99 && y > -0.3) fissure += 1;
    assert.ok(d.glow[i] > 0 && d.glow[i] <= 1);
  }
  assert.equal(fissure, 0, 'dust sits in the fissure');
  // Each speck knows which way its surface faces (the rim glow reads it): unit length, pointing outward.
  assert.equal(d.normal.length, n * 3);
  for (let i = 0; i < n; i += 13) {
    const [nx, ny, nz] = [d.normal[i * 3], d.normal[i * 3 + 1], d.normal[i * 3 + 2]];
    assert.ok(Math.abs(Math.hypot(nx, ny, nz) - 1) < 1e-3, `speck ${i} has no unit normal`);
    const [x, y, z] = [d.pos[i * 3], d.pos[i * 3 + 1], d.pos[i * 3 + 2]];
    assert.ok(insideAny(x - nx * 0.05, y - ny * 0.05, z - nz * 0.05), `speck ${i}'s normal points inward`);
  }
  assert.ok(d.folded > 0.12, `only ${(d.folded * 100).toFixed(0)}% of the surface is left as folds`);
});
