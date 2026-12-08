// The orb's dots: a Fibonacci lattice on the unit sphere (even spacing, no
// poles or seams), plus four numbers per dot that the shader reads:
//   seed.x  a random phase            seed.y  the dot's role
//   seed.z  its place along a stream  seed.w  a second random
// Roles: -1 the surface (most dots); 0..3 a dot that joins working stream k
// while that stream is live. Every dot rests on the lattice: a role only says
// where it goes when called. After the lattice come a few vertices that are not
// dots of the sphere at all: role 4, the motes of a recall (stage/inner.js),
// drawn only while one flies.

export const STREAMS_MAX = 4;
export const ROLE_MOTE = 4;
// Each mote is a head and a short trail behind it.
export const MOTE_TRAIL = 6;
const STREAM_SHARE = 0.04;

export const DOTS_BASE = 3500;
export const DOTS_MIN = 2500;
export const DOTS_MAX = 7000;
export const DOTS_FALLBACK = 900;
const BASE_DIAMETER = 350;

/** Dots for an orb `diameter` CSS px across: about 3,500 at 350 px, by area, in steps of 500. */
export function dotCount(diameter) {
  const d = Number(diameter) || BASE_DIAMETER;
  const raw = DOTS_BASE * (d / BASE_DIAMETER) ** 2;
  return Math.max(DOTS_MIN, Math.min(DOTS_MAX, Math.round(raw / 500) * 500));
}

export function fibonacciSphere(n, out = new Float32Array(n * 3)) {
  const golden = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < n; i += 1) {
    const y = 1 - ((i + 0.5) / n) * 2;
    const r = Math.sqrt(1 - y * y);
    const a = i * golden;
    out[i * 3] = Math.cos(a) * r;
    out[i * 3 + 1] = y;
    out[i * 3 + 2] = Math.sin(a) * r;
  }
  return out;
}

function mulberry(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6D2B79F5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function buildDots(n, seed = 7) {
  const pos = fibonacciSphere(n);
  const seeds = new Float32Array(n * 4);
  const rand = mulberry(seed);
  for (let i = 0; i < n; i += 1) {
    const pick = rand();
    let role = -1;
    if (pick < STREAM_SHARE * STREAMS_MAX) role = Math.floor(pick / STREAM_SHARE);
    seeds[i * 4] = rand();
    seeds[i * 4 + 1] = role;
    seeds[i * 4 + 2] = rand();
    seeds[i * 4 + 3] = rand();
  }
  return { n, pos, seeds };
}

/**
 * The lattice with the recall's motes after it: `slots` motes of MOTE_TRAIL
 * vertices each. seed.x is the mote's slot, seed.z its place along the trail
 * (0 the head, 1 the tail's end). `n` stays the lattice's count; `extra` is the
 * motes', drawn only while one flies (engine.js), so a still orb costs nothing.
 */
export function withMotes(dots, slots) {
  const extra = slots * MOTE_TRAIL;
  const pos = new Float32Array((dots.n + extra) * 3);
  const seeds = new Float32Array((dots.n + extra) * 4);
  pos.set(dots.pos);
  seeds.set(dots.seeds);
  for (let k = 0; k < slots; k += 1) {
    for (let j = 0; j < MOTE_TRAIL; j += 1) {
      const i = (dots.n + k * MOTE_TRAIL + j) * 4;
      seeds[i] = k;
      seeds[i + 1] = ROLE_MOTE;
      seeds[i + 2] = j / (MOTE_TRAIL - 1);
      seeds[i + 3] = ((k * 7 + j * 3) % 11) / 11;
    }
  }
  return { n: dots.n, extra, pos, seeds };
}
