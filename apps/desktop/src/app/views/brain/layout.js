// Where each thing the agent knows sits in the Brain: a small 3-D force layout
// inside a brain silhouette (shape.js).
//
//   - Things repel, links pull (a link that names something firmly, a line in
//     its file gently), and each kind is drawn toward its lobe: projects
//     frontal near you, people temporal, lessons parietal, facts occipital,
//     other files in the cerebellum.
//   - Each node lives in one hemisphere (from its id) or on the midline (you).
//     A soft force keeps nodes off the boundary and out of the fissure; after
//     every step `contain` puts any that strayed back, so no node is ever
//     outside the brain. You are pinned at the core.
//   - It cools: every step is weaker than the last, and when it is cold it
//     stops (`step` returns false and does nothing). It never runs forever.
//   - Deterministic: the start comes from a hash of each id, so the same
//     memory lays out the same way, and a refresh keeps every known node
//     where it was and only warms the layout as much as it changed.
//   - No allocations in `step`: everything is a typed array made once.
//
// Budget: 400 nodes is about 80,000 pairs a step (about 1 ms on a laptop);
// the view runs one step a frame, so it settles in a few seconds.
import { KINDS } from './model.js';
import { GAP, ME, contain, lobeOf, outness, sideOf } from './shape.js';

export const ALPHA_MIN = 0.005;
export const MAX_STEPS = 420;
const DECAY = 0.985;
const REPEL = 0.00014;
const CUT2 = 0.4 * 0.4;
const SPRING = 0.06;
const ANCHOR = 0.025;
const HUB = 0.25;               // a node's pull to its lobe grows with its links, so a hub holds its lobe
const BOUND = 0.05;            // the soft wall, from BOUND_AT of the way out
const BOUND_AT = 0.86;
const FISSURE = 0.05;          // the soft push out of the fissure, within FISSURE_AT * GAP of the midline
const FISSURE_AT = 1.8;
const DAMP = 0.58;
const VMAX = 0.04;
const SPREAD = 0.16;
const REHEAT = 0.3;

function hash(text) {
  let h = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

// Three numbers in -1..1 from an id, the same every time.
function jitter(id, out) {
  let h = hash(id);
  for (let k = 0; k < 3; k += 1) {
    h = Math.imul(h ^ (h >>> 15), 2246822507) >>> 0;
    h = Math.imul(h ^ (h >>> 13), 3266489909) >>> 0;
    out[k] = ((h >>> 0) / 4294967295) * 2 - 1;
  }
  return out;
}

const LEAVES = new Set(['fact', 'lesson']);

/**
 * A layout for `model`. With `prev` (an earlier layout), every node it already placed keeps its place,
 * a new node starts beside what it links to, and the layout is only warmed a little.
 */
export function createLayout(model, prev = null) {
  const n = model.n;
  const pos = new Float32Array(n * 3);
  const vel = new Float32Array(n * 3);
  const anchor = new Float32Array(n * 3);
  const side = new Int8Array(n);
  const known = new Uint8Array(n);
  const before = new Map();
  if (prev?.ids && prev.pos) prev.ids.forEach((id, i) => before.set(id, i));
  const j3 = [0, 0, 0];
  const c3 = [0, 0, 0];
  const LESSON = KINDS.indexOf('lesson');
  let fresh = 0;
  for (let i = 0; i < n; i += 1) {
    const kind = KINDS[model.kind[i]];
    side[i] = sideOf(model.ids[i], kind);
    let lobeKind = kind;
    // A file that holds lessons lives in the lessons' lobe, so its lessons gather there with it.
    if (kind === 'file') {
      let lessons = 0;
      for (const j of model.neighbours[i]) if (model.kind[j] === LESSON) lessons += 1;
      if (lessons * 2 > model.neighbours[i].length) lobeKind = 'lesson';
    }
    const lobe = lobeOf(lobeKind, side[i]);
    anchor[i * 3] = lobe[0];
    anchor[i * 3 + 1] = lobe[1];
    anchor[i * 3 + 2] = lobe[2];
    const was = before.get(model.ids[i]);
    if (was !== undefined) {
      contain(prev.pos[was * 3], prev.pos[was * 3 + 1], prev.pos[was * 3 + 2], side[i], c3);
      pos.set(c3, i * 3);
      known[i] = 1;
      continue;
    }
    fresh += 1;
    jitter(model.ids[i], j3);
    contain(lobe[0] + j3[0] * SPREAD, lobe[1] + j3[1] * SPREAD, lobe[2] + j3[2] * SPREAD * 1.6, side[i], c3);
    pos.set(c3, i * 3);
  }
  // A fact or a lesson starts partway toward what it links to.
  for (let i = 0; i < n; i += 1) {
    if (known[i] || !LEAVES.has(KINDS[model.kind[i]])) continue;
    const near = model.neighbours[i];
    if (!near.length) continue;
    let x = 0;
    let y = 0;
    let z = 0;
    for (const j of near) { x += pos[j * 3]; y += pos[j * 3 + 1]; z += pos[j * 3 + 2]; }
    const k = before.size ? 0.85 : 0.35;
    contain(pos[i * 3] * (1 - k) + (x / near.length) * k, pos[i * 3 + 1] * (1 - k) + (y / near.length) * k,
      pos[i * 3 + 2] * (1 - k) + (z / near.length) * k, side[i], c3);
    pos.set(c3, i * 3);
  }
  if (model.me >= 0) pos.set(ME, model.me * 3);
  // Rest length per link: a line hugs its file, hubs keep their distance.
  const rest = new Float32Array(model.e);
  for (let k = 0; k < model.e; k += 1) {
    rest[k] = 0.05 + 0.008 * (model.radius[model.edges[k * 2]] + model.radius[model.edges[k * 2 + 1]]);
  }
  // A first layout starts hot; a refresh warms it only as much as it changed, and not at all when it did not.
  let alpha = 1;
  if (n === 0 || (before.size > 0 && fresh === 0 && n === before.size)) alpha = 0;
  else if (before.size > 0) alpha = Math.min(1, REHEAT * Math.max(0.15, Math.sqrt(fresh / n) * 3));
  return { n, ids: model.ids, pos, vel, anchor, side, rest, force: new Float32Array(n * 3), alpha, steps: 0, settled: alpha < ALPHA_MIN, scratch: [0, 0, 0] };
}

/** One tick. False (and nothing moves) once the layout is cold. */
export function step(L, model) {
  if (L.settled || L.n === 0) { L.settled = true; return false; }
  const { pos, vel, anchor, rest, force, side, n, scratch } = L;
  const a = L.alpha;
  force.fill(0);
  // Repulsion, near pairs only.
  const rep = REPEL * a;
  for (let i = 0; i < n; i += 1) {
    const xi = pos[i * 3];
    const yi = pos[i * 3 + 1];
    const zi = pos[i * 3 + 2];
    for (let j = i + 1; j < n; j += 1) {
      const dx = xi - pos[j * 3];
      const dy = yi - pos[j * 3 + 1];
      const dz = zi - pos[j * 3 + 2];
      const d2 = dx * dx + dy * dy + dz * dz;
      if (d2 > CUT2) continue;
      const f = rep / (d2 + 0.0004);
      const inv = 1 / Math.sqrt(d2 + 1e-9);
      const fx = dx * inv * f;
      const fy = dy * inv * f;
      const fz = dz * inv * f;
      force[i * 3] += fx; force[i * 3 + 1] += fy; force[i * 3 + 2] += fz;
      force[j * 3] -= fx; force[j * 3 + 1] -= fy; force[j * 3 + 2] -= fz;
    }
  }
  // Links pull toward their rest length (a line in its file gently); the lighter end moves more.
  const { edges, degree, strength } = model;
  for (let k = 0; k < model.e; k += 1) {
    const i = edges[k * 2];
    const j = edges[k * 2 + 1];
    const dx = pos[j * 3] - pos[i * 3];
    const dy = pos[j * 3 + 1] - pos[i * 3 + 1];
    const dz = pos[j * 3 + 2] - pos[i * 3 + 2];
    const d = Math.sqrt(dx * dx + dy * dy + dz * dz) + 1e-9;
    const f = (SPRING * a * strength[k] * (d - rest[k])) / d;
    const wi = degree[j] / (degree[i] + degree[j]);
    const wj = 1 - wi;
    force[i * 3] += dx * f * wi; force[i * 3 + 1] += dy * f * wi; force[i * 3 + 2] += dz * f * wi;
    force[j * 3] -= dx * f * wj; force[j * 3 + 1] -= dy * f * wj; force[j * 3 + 2] -= dz * f * wj;
  }
  // Each kind toward its lobe, off the brain's wall and out of the fissure; then move, and stay inside.
  const pull = ANCHOR * a;
  const v2max = VMAX * VMAX;
  for (let i = 0; i < n; i += 1) {
    const o = i * 3;
    const s = side[i];
    const hold = pull * (1 + HUB * Math.min(40, degree[i]));
    let fx = force[o] + (anchor[o] - pos[o]) * hold;
    let fy = force[o + 1] + (anchor[o + 1] - pos[o + 1]) * hold;
    let fz = force[o + 2] + (anchor[o + 2] - pos[o + 2]) * hold;
    const out = outness(pos[o], pos[o + 1], pos[o + 2], s, scratch);
    if (out > BOUND_AT) {
      const k = BOUND * (out - BOUND_AT);
      fx += (scratch[0] - pos[o]) * k;
      fy += (scratch[1] - pos[o + 1]) * k;
      fz += (scratch[2] - pos[o + 2]) * k;
    }
    if (s !== 0 && pos[o] * s < GAP * FISSURE_AT) fx += s * FISSURE * (GAP * FISSURE_AT - pos[o] * s);
    let vx = (vel[o] + fx) * DAMP;
    let vy = (vel[o + 1] + fy) * DAMP;
    let vz = (vel[o + 2] + fz) * DAMP;
    const v2 = vx * vx + vy * vy + vz * vz;
    if (v2 > v2max) { const k = VMAX / Math.sqrt(v2); vx *= k; vy *= k; vz *= k; }
    vel[o] = vx; vel[o + 1] = vy; vel[o + 2] = vz;
    contain(pos[o] + vx, pos[o + 1] + vy, pos[o + 2] + vz, s, scratch);
    pos[o] = scratch[0]; pos[o + 1] = scratch[1]; pos[o + 2] = scratch[2];
  }
  if (model.me >= 0) { pos.set(ME, model.me * 3); vel.fill(0, model.me * 3, model.me * 3 + 3); }
  L.steps += 1;
  L.alpha *= DECAY;
  if (L.alpha < ALPHA_MIN || L.steps >= MAX_STEPS) { L.alpha = Math.min(L.alpha, ALPHA_MIN * 0.99); L.settled = true; }
  return true;
}

/** Run to the end at once (reduced motion, or a test). -> the steps it took. */
export function settle(L, model, budget = MAX_STEPS) {
  let k = 0;
  while (k < budget && step(L, model)) k += 1;
  return k;
}
