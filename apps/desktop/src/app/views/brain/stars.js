// The faint star dust behind the Brain: decoration, never data. Directions on
// a sphere far behind the cloud, each with a size and a twinkle seed. It turns
// with the camera (so turning the cloud reads as turning in space) but is never
// a node: not picked, not counted, not in any test of what the agent knows.
export const STAR_COUNT = 1100;

let cached = null;

export function stars(n = STAR_COUNT) {
  if (cached && cached.n === n) return cached;
  let seed = 4111;
  const rand = () => {
    seed = (seed + 0x6D2B79F5) >>> 0;
    let t = seed;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  const dir = new Float32Array(n * 3);
  const size = new Float32Array(n);
  const twinkle = new Float32Array(n);
  for (let i = 0; i < n; i += 1) {
    const y = rand() * 2 - 1;
    const r = Math.sqrt(1 - y * y);
    const a = rand() * Math.PI * 2;
    dir[i * 3] = Math.cos(a) * r;
    dir[i * 3 + 1] = y;
    dir[i * 3 + 2] = Math.sin(a) * r;
    // Mostly tiny and faint, a few brighter.
    size[i] = rand() ** 3;
    twinkle[i] = rand();
  }
  cached = { n, dir, size, twinkle };
  return cached;
}
