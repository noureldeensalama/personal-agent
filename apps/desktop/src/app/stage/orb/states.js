// The orb's states and the small machine that blends between them.
//
// A state is a "look": fourteen numbers the engine turns into uniforms. The
// machine never jumps: a change starts from whatever is on screen right now
// (so a change in the middle of a change is smooth) and eases to the new look
// in 300-600 ms. Nothing here touches the DOM or the clock.
import { assistantName } from '../../assistant.js';
import { isCoreCheck } from '../../health.js';

export const ORB_STATES = Object.freeze([
  'idle', 'listening', 'thinking', 'working', 'speaking', 'needs-you', 'error', 'asleep',
]);

export const KEYS = Object.freeze([
  'radius', // the sphere's size, 1 = full
  'breath', // how far it breathes in and out
  'noise', //  per-dot drift along the normal
  'spin', //   rotation, rad/s
  'flow', //   how fast the drift itself moves
  'swirl', //  thinking: latitudes slide against each other
  'listen', // gate on the live mic level
  'speak', //  gate on the agent's voice level
  'work', //   gate on the orbiting streams
  'needs', //  gate on the band in the warning hue
  'dim', //    brightness, 1 = full
  'squash', // error: the sphere sags
  'lean', //   listening: it tips toward your words
]);

// Rest: breathing you can see from your chair (2.6% of the radius, about 7 s a breath)
// and a drift slow enough to ignore.
const base = { radius: 1, breath: 0.026, noise: 0.026, spin: 0.1, flow: 0.35, swirl: 0, listen: 0, speak: 0, work: 0, needs: 0, dim: 1, squash: 0, lean: 0 };

export const LOOKS = Object.freeze({
  idle: base,
  // Listening: it grows toward you and holds almost still, so the only thing moving is your voice.
  listening: { ...base, radius: 1.06, breath: 0.004, noise: 0.008, spin: 0.025, flow: 0.55, listen: 1, lean: 1 },
  thinking: { ...base, radius: 0.92, breath: 0.004, noise: 0.005, spin: 0.16, flow: 0.25, swirl: 1 },
  working: { ...base, radius: 0.96, breath: 0.008, noise: 0.012, spin: 0.2, flow: 0.5, work: 1 },
  // Speaking: a touch smaller than rest and turning, so the rings opening from its face are the event.
  speaking: { ...base, radius: 0.97, breath: 0.004, noise: 0.008, spin: 0.14, flow: 0.45, speak: 1 },
  'needs-you': { ...base, needs: 1 },
  error: { ...base, radius: 0.9, breath: 0.006, noise: 0.008, spin: 0.025, flow: 0.1, dim: 0.42, squash: 1 },
  asleep: { ...base, radius: 0.95, breath: 0.008, noise: 0.004, spin: 0.012, flow: 0.05, dim: 0.26 },
});

const ALIAS = { 'hearing-done': 'thinking', transcribing: 'thinking', 'brain-down': 'error', 'brain down': 'error', needs: 'needs-you' };

export function normalizeState(name) {
  const key = ALIAS[name] || name;
  return LOOKS[key] ? key : 'idle';
}

export const BLEND_MIN = 300;
export const BLEND_MAX = 600;

/** You should feel heard at once; falling asleep or failing is slow. */
export function blendMs(from, to) {
  if (to === 'listening') return 300;
  if (to === 'error' || to === 'asleep') return 600;
  if (from === 'asleep' || from === 'error') return 520;
  if (to === 'idle' || to === 'needs-you') return 480;
  return 400;
}

function lookArray(name, out = new Float32Array(KEYS.length)) {
  const look = LOOKS[name];
  for (let i = 0; i < KEYS.length; i += 1) out[i] = look[KEYS[i]];
  return out;
}

const ARRAYS = Object.fromEntries(ORB_STATES.map(name => [name, lookArray(name)]));
export const lookOf = name => ARRAYS[normalizeState(name)];

export function createOrbMachine(initial = 'idle') {
  let state = normalizeState(initial);
  let to = ARRAYS[state];
  const from = Float32Array.from(to);
  const cur = Float32Array.from(to);
  let t0 = 0;
  let ms = 0;

  function sample(now, out = cur) {
    const k = ms > 0 ? Math.max(0, Math.min(1, (now - t0) / ms)) : 1;
    const e = k * k * (3 - 2 * k);
    for (let i = 0; i < out.length; i += 1) out[i] = from[i] + (to[i] - from[i]) * e;
    return out;
  }

  return {
    get state() { return state; },
    get target() { return to; },
    /** True when the state changed. `instant` is for the first frame and for tests. */
    set(next, now, instant = false) {
      const name = normalizeState(next);
      if (name === state) return false;
      from.set(sample(now));
      ms = instant ? 0 : blendMs(state, name);
      to = ARRAYS[name];
      t0 = now;
      state = name;
      return true;
    },
    sample,
    blending: now => ms > 0 && now - t0 < ms,
    blendEnds: () => t0 + ms,
  };
}

// ── Which state the real world asks for ──────────────────────────────────
//
// One rule, in priority order. Your voice and the agent's voice come first
// (they are happening this second), then trouble, then work in flight, then
// what waits on you, then sleep.
export function orbStateOf(s) {
  if (s.link === 'offline') return 'asleep';
  if (s.phase === 'listening') return 'listening';
  if (s.phase === 'speaking' || s.phase === 'replying') return 'speaking';
  if (s.phase === 'transcribing' || s.phase === 'thinking') return 'thinking';
  if (s.phase === 'working') return 'working';
  if (s.phase === 'error' || s.brainDown) return 'error';
  if (s.live > 0) return 'working';
  if (s.needs > 0) return 'needs-you';
  if (s.quiet && !s.awake) return 'asleep';
  return 'idle';
}

const STATE_WORDS = Object.freeze({
  idle: 'is idle',
  listening: 'is listening',
  thinking: 'is thinking',
  working: 'is working',
  speaking: 'is speaking',
  'needs-you': 'needs you',
  error: 'has a problem',
  asleep: 'is asleep',
});

/** The text twin of the canvas, for a screen reader and for the line under the orb: "<name> is idle". */
export function stateWord(state, name = assistantName()) {
  return `${name} ${STATE_WORDS[normalizeState(state)]}`;
}

/**
 * The brain is down when the core or the model connection reports a failing health row (`core`, `brain`).
 * Other failing rows (a calendar login) are not an orb error.
 */
export function brainDown(health) {
  for (const check of health?.checks || []) {
    if (check && check.ok === false && isCoreCheck(check)) return true;
  }
  return false;
}

/** Quiet hours [from, to) in local hours; a range may cross midnight. */
export function inQuietHours(range, hour) {
  if (!Array.isArray(range) || range.length !== 2) return false;
  const [a, b] = range.map(Number);
  if (!Number.isFinite(a) || !Number.isFinite(b) || a === b) return false;
  return a < b ? hour >= a && hour < b : hour >= a || hour < b;
}
