// The Brain's silhouette, in brain coordinates: x left (-) / right (+), y up,
// z toward the face (front). Pure: no React, no GL.
//
//   two hemispheres, mirror images, each the union of three ellipsoids:
//     cerebrum   (frontal at the front, parietal on top behind it, occipital at the back)
//     temporal   (the lower side bulge)
//     cerebellum (under the occipital lobe)
//   the longitudinal fissure: a gap of 2 * GAP between the hemispheres
//   the midline: a small core deep between them (where you sit) and the stem
//
// Every node lives in one region: a hemisphere (side -1 or +1, never inside
// the fissure) or the midline (side 0: you). `contain`
// brings any point into its region; the layout calls it after every step, so
// no node is ever drawn outside the brain.
//
// The dust: a few thousand tiny points on the surface that draw the outline
// and the folds (gyri on the cerebrum, folia on the cerebellum). It is
// decoration only: never a node, never picked, never counted.
export const GAP = 0.07;

const R = (c, r) => Object.freeze({ c: Object.freeze(c), r: Object.freeze(r) });
// The right hemisphere's parts; the left ones are their mirror images.
const PARTS = Object.freeze([
  R([0.3, 0.1, 0.0], [0.52, 0.58, 1.0]),       // cerebrum (its inner side cut flat by the fissure)
  R([0.5, -0.26, 0.18], [0.3, 0.25, 0.52]),   // temporal lobe
  R([0.24, -0.5, -0.62], [0.28, 0.2, 0.3]),   // cerebellum
]);
const CORE = R([0, -0.06, 0.05], [0.16, 0.14, 0.42]);
const STEM = Object.freeze({ a: Object.freeze([0, -0.42, -0.26]), b: Object.freeze([0, -0.98, -0.18]), r: 0.11 });

/** Your place: the core, deep between the hemispheres. */
export const ME = Object.freeze([0, -0.04, 0.06]);

// Lobes for the right hemisphere (x mirrored on the left); you on the midline.
export const LOBES = Object.freeze({
  me: ME,
  project: Object.freeze([0.36, 0.18, 0.6]),     // frontal, near you
  person: Object.freeze([0.55, -0.28, 0.2]),     // temporal
  lesson: Object.freeze([0.36, 0.38, -0.3]),     // parietal
  fact: Object.freeze([0.36, 0.06, -0.68]),      // occipital
  file: Object.freeze([0.24, -0.5, -0.62]),      // cerebellum
});

const MIDLINE = new Set(['me']);

function hash(text) {
  let h = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/** The hemisphere a node lives in: 0 on the midline (you), else -1 or +1 from its id. */
export function sideOf(id, kind) {
  if (MIDLINE.has(kind)) return 0;
  return (hash(String(id)) >>> 7) & 1 ? 1 : -1;
}

/** A kind's lobe on a side (x mirrored on the left). */
export function lobeOf(kind, side) {
  const l = LOBES[kind] || LOBES.file;
  return [side < 0 ? -l[0] : l[0], l[1], l[2]];
}

function q(part, side, x, y, z) {
  const dx = (x - side * part.c[0]) / part.r[0];
  const dy = (y - part.c[1]) / part.r[1];
  const dz = (z - part.c[2]) / part.r[2];
  return Math.sqrt(dx * dx + dy * dy + dz * dz);
}

// The stem's closest point and how far out a point is, in stem radii.
function stemQ(x, y, z, near) {
  const { a, b, r } = STEM;
  const bx = b[0] - a[0];
  const by = b[1] - a[1];
  const bz = b[2] - a[2];
  let t = ((x - a[0]) * bx + (y - a[1]) * by + (z - a[2]) * bz) / (bx * bx + by * by + bz * bz);
  t = Math.max(0, Math.min(1, t));
  near[0] = a[0] + bx * t;
  near[1] = a[1] + by * t;
  near[2] = a[2] + bz * t;
  return Math.hypot(x - near[0], y - near[1], z - near[2]) / r;
}

/** The parts of a side's region (a test reads its size). */
export function regionOf(side) {
  return side === 0 ? [CORE, STEM] : PARTS;
}

const EPS = 1e-6;
const near = [0, 0, 0];

/** Inside the region of `side`: a hemisphere without the fissure, or the midline. */
export function inside(x, y, z, side) {
  if (side === 0) return q(CORE, 1, x, y, z) <= 1 + EPS || stemQ(x, y, z, near) <= 1 + EPS;
  if (x * side < GAP - EPS) return false;
  for (const part of PARTS) if (q(part, side, x, y, z) <= 1 + EPS) return true;
  return false;
}

export function insideAny(x, y, z) {
  return inside(x, y, z, 1) || inside(x, y, z, -1) || inside(x, y, z, 0);
}

/** How far out of its region a point is (< 1 inside), and toward which centre it should go. */
export function outness(x, y, z, side, toward) {
  if (side === 0) {
    const qc = q(CORE, 1, x, y, z);
    const qs = stemQ(x, y, z, near);
    if (qc <= qs) { toward[0] = CORE.c[0]; toward[1] = CORE.c[1]; toward[2] = CORE.c[2]; return qc; }
    toward[0] = near[0]; toward[1] = near[1]; toward[2] = near[2];
    return qs;
  }
  let best = Infinity;
  for (const part of PARTS) {
    const v = q(part, side, x, y, z);
    if (v < best) { best = v; toward[0] = side * part.c[0]; toward[1] = part.c[1]; toward[2] = part.c[2]; }
  }
  return best;
}

const IN = 0.985;
const toward = [0, 0, 0];

/** `out` = the point brought inside the region of `side` (left as it is when it already is). */
export function contain(x, y, z, side, out = [0, 0, 0]) {
  if (side !== 0 && x * side < GAP) x = side * GAP;
  const v = outness(x, y, z, side, toward);
  if (v > 1) {
    // Back along the line to the nearest part's centre (for the stem, its axis) until just inside.
    const k = IN / v;
    x = toward[0] + (x - toward[0]) * k;
    y = toward[1] + (y - toward[1]) * k;
    z = toward[2] + (z - toward[2]) * k;
    if (side !== 0 && x * side < GAP) x = side * GAP;
  }
  out[0] = x;
  out[1] = y;
  out[2] = z;
  return out;
}

function fibonacci(n, i) {
  const y = 1 - ((i + 0.5) / n) * 2;
  const r = Math.sqrt(1 - y * y);
  const a = i * Math.PI * (3 - Math.sqrt(5));
  return [Math.cos(a) * r, y, Math.sin(a) * r];
}

const smooth = (a, b, v) => { const t = Math.max(0, Math.min(1, (v - a) / (b - a))); return t * t * (3 - 2 * t); };

// The cerebrum's folds: a warped wave whose zero lines are the sulci. Mirror-symmetric (it reads |x|).
function gyri(x, y, z) {
  const ax = Math.abs(x);
  return Math.sin(11 * ax + 3 * Math.sin(7 * z)) + Math.sin(10 * y + 3 * Math.sin(6 * ax + 1)) + Math.sin(9 * z + 3 * Math.sin(8 * y + 2));
}

let cached = null;

/**
 * The decorative dust, made once: pos and normal (x, y, z per point), glow (0..1). `folded` is the share of the surface
 * left dark as sulci and folia, so the folds read.
 */
export function dust() {
  if (cached) return cached;
  const pos = [];
  const glow = [];
  const normal = [];
  let surface = 0;
  let sulci = 0;
  // Most specks trace the folds as glowing lines (the sulci of the cerebrum, the folia of the cerebellum); a
  // few more fill between them faintly so the surface reads as a volume. The choice is seeded, so it is the
  // same every time.
  // Sampled finely, kept thinly: a speck only on a narrow band along each fold, so the folds come out as
  // continuous lines rather than scattered dots (made once, about 90,000 candidates, under 20 ms).
  const counts = [30000, 8000, 6000];
  let seed = 977;
  const rand = () => {
    seed = (seed + 0x6D2B79F5) >>> 0;
    let t = seed;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  for (const side of [1, -1]) {
    PARTS.forEach((part, which) => {
      const n = counts[which];
      for (let i = 0; i < n; i += 1) {
        const d = fibonacci(n, i);
        let x = side * (part.c[0] + part.r[0] * d[0] * 0.995);
        const y = part.c[1] + part.r[1] * d[1] * 0.995;
        const z = part.c[2] + part.r[2] * d[2] * 0.995;
        // Hidden inside another part of the same hemisphere: not on the outline.
        if (PARTS.some((other, j) => j !== which && q(other, side, x, y, z) < 0.97)) continue;
        let g = 1;
        let medial = false;
        if (x * side < GAP) { x = side * GAP; medial = true; }
        surface += 1;
        const fill = rand();
        const v = which === 2 ? Math.abs(Math.sin(34 * y + 3 * z)) : Math.abs(gyri(x, y, z));
        const band = which === 2 ? 0.17 : 0.12;
        if (medial) {
          // The flat inner wall: sparse, but seen edge-on from above it draws the lips of the fissure.
          if (fill < 0.06) g = 0.9;
          else { sulci += 1; continue; }
        } else if (v < band) g = 0.75 + 0.25 * (1 - v / band);
        else if (fill < 0.02) g = 0.25;
        else { sulci += 1; continue; }
        pos.push(x, y, z);
        glow.push(Math.max(0.05, Math.min(1, g)));
        // Which way the surface faces: the ellipsoid's gradient; the flat medial wall faces the fissure.
        if (medial) normal.push(-side, 0, 0);
        else {
          const nx = (side * d[0]) / part.r[0];
          const ny = d[1] / part.r[1];
          const nz = d[2] / part.r[2];
          const len = Math.hypot(nx, ny, nz) || 1;
          normal.push(nx / len, ny / len, nz / len);
        }
      }
    });
  }
  // The stem: a plain surface, no folds.
  const { a, b, r } = STEM;
  for (let i = 0; i < 420; i += 1) {
    const t = (i + 0.5) / 420;
    const ang = i * 2.399963;
    const cx = a[0] + (b[0] - a[0]) * t;
    const cy = a[1] + (b[1] - a[1]) * t;
    const cz = a[2] + (b[2] - a[2]) * t;
    pos.push(cx + Math.cos(ang) * r * 0.97, cy, cz + Math.sin(ang) * r * 0.97);
    glow.push(0.8);
    normal.push(Math.cos(ang), 0, Math.sin(ang));
  }
  cached = { pos: Float32Array.from(pos), glow: Float32Array.from(glow), normal: Float32Array.from(normal), folded: sulci / Math.max(1, surface) };
  return cached;
}
