// The orb: its lattice, its state machine, its frame-rate policy and the
// envelope that stands in for a TTS level.
import test from 'node:test';
import assert from 'node:assert/strict';

import { buildDots, dotCount, fibonacciSphere, STREAMS_MAX, DOTS_MIN, DOTS_MAX } from '../src/app/stage/orb/lattice.js';
import {
  ORB_STATES, KEYS, LOOKS, BLEND_MIN, BLEND_MAX, blendMs, createOrbMachine, normalizeState, orbStateOf,
  stateWord, brainDown, inQuietHours, lookOf,
} from '../src/app/stage/orb/states.js';
import { framePolicy, createLoop, ACTIVE_STATES } from '../src/app/stage/orb/policy.js';
import { syllables, schedule, pulseAt, createEnvelope, SPEAK_WPM } from '../src/app/stage/orb/envelope.js';

test('the lattice is on the unit sphere and evenly spread', () => {
  const n = 3500;
  const pos = fibonacciSphere(n);
  let front = 0;
  let top = 0;
  for (let i = 0; i < n; i += 1) {
    const len = Math.hypot(pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]);
    assert.ok(Math.abs(len - 1) < 1e-5);
    if (pos[i * 3 + 2] > 0) front += 1;
    if (pos[i * 3 + 1] > 0) top += 1;
  }
  assert.ok(Math.abs(front - n / 2) < n * 0.02, 'front and back hemispheres differ');
  assert.equal(top, n / 2);
});

test('dot count follows the orb size, in steps, inside its limits', () => {
  assert.equal(dotCount(350), 3500);
  assert.equal(dotCount(276), DOTS_MIN);
  assert.equal(dotCount(400), 4500);
  assert.equal(dotCount(120), DOTS_MIN);
  assert.equal(dotCount(2000), DOTS_MAX);
  assert.equal(dotCount(460) % 500, 0);
});

test('a few dots have a role: four thin streams', () => {
  const { seeds, n } = buildDots(3500);
  const roles = new Map();
  for (let i = 0; i < n; i += 1) roles.set(seeds[i * 4 + 1], (roles.get(seeds[i * 4 + 1]) || 0) + 1);
  for (let k = 0; k < STREAMS_MAX; k += 1) assert.ok(roles.get(k) > 90 && roles.get(k) < 200, `stream ${k} has ${roles.get(k)} dots`);
  assert.equal(roles.size, STREAMS_MAX + 1, 'a role other than the surface and the streams');
  assert.ok(roles.get(-1) > n * 0.75, 'most dots stay on the surface');
  assert.deepEqual(buildDots(500).seeds, buildDots(500).seeds, 'the lattice is not deterministic');
});

test('every state has a complete look and a text equivalent', () => {
  for (const name of ORB_STATES) {
    for (const key of KEYS) assert.equal(typeof LOOKS[name][key], 'number', `${name}.${key}`);
    assert.match(stateWord(name, 'Sam'), /^Sam (is|needs|has) /);
  }
  assert.equal(normalizeState('hearing-done'), 'thinking');
  assert.equal(normalizeState('brain down'), 'error');
  assert.equal(normalizeState('nonsense'), 'idle');
  assert.equal(stateWord('needs-you', 'Sam'), 'Sam needs you');
  assert.equal(stateWord('sending', 'Sam'), 'Sam is idle', 'a state the orb no longer has reads as idle');
});

test('each state has a signature no other state shares', () => {
  const gates = ['listen', 'speak', 'work', 'needs', 'swirl', 'squash'];
  const owner = { listen: 'listening', speak: 'speaking', work: 'working', needs: 'needs-you', swirl: 'thinking', squash: 'error' };
  for (const gate of gates) {
    for (const name of ORB_STATES) assert.equal(LOOKS[name][gate], name === owner[gate] ? 1 : 0, `${name}.${gate}`);
  }
  assert.ok(LOOKS.asleep.dim < LOOKS.error.dim && LOOKS.error.dim < 0.5 && LOOKS.idle.dim === 1);
  assert.ok(LOOKS.asleep.spin < LOOKS.idle.spin / 5, 'asleep is not nearly still');
  assert.ok(LOOKS.thinking.radius < LOOKS.idle.radius, 'thinking does not tighten');
  assert.ok(LOOKS.error.radius < LOOKS.idle.radius, 'error does not deflate');
  assert.equal(LOOKS.listening.lean, 1);
});

test('every transition blends to its target in 300-600 ms', () => {
  for (const from of ORB_STATES) {
    for (const to of ORB_STATES) {
      if (from === to) continue;
      const ms = blendMs(from, to);
      assert.ok(ms >= BLEND_MIN && ms <= BLEND_MAX, `${from} -> ${to}: ${ms} ms`);
      const m = createOrbMachine(from);
      assert.equal(m.set(to, 1000), true);
      assert.equal(m.blending(1000 + ms / 2), true);
      const mid = Array.from(m.sample(1000 + ms / 2));
      const a = lookOf(from);
      const b = lookOf(to);
      for (let i = 0; i < KEYS.length; i += 1) {
        assert.ok(Math.abs(mid[i] - (a[i] + b[i]) / 2) < 1e-6, `${from} -> ${to} ${KEYS[i]} is not halfway at half time`);
      }
      assert.deepEqual(Array.from(m.sample(1000 + ms)), Array.from(b), `${from} -> ${to} did not land`);
      assert.equal(m.blending(1000 + ms), false);
    }
  }
});

test('a change in the middle of a change starts from what is on screen', () => {
  const m = createOrbMachine('idle');
  m.set('listening', 0);
  const mid = Array.from(m.sample(150));
  m.set('thinking', 150);
  assert.deepEqual(Array.from(m.sample(150)), mid, 'the orb jumped');
  assert.equal(m.set('thinking', 160), false, 'the same state restarted the blend');
  assert.deepEqual(Array.from(m.sample(150 + 400)), Array.from(lookOf('thinking')));
});

test('the world picks the state: voices first, then trouble, work, needs, sleep', () => {
  const base = { link: 'ready', phase: 'idle', live: 0, needs: 0, brainDown: false, quiet: false, awake: true };
  assert.equal(orbStateOf(base), 'idle');
  assert.equal(orbStateOf({ ...base, needs: 2 }), 'needs-you');
  assert.equal(orbStateOf({ ...base, needs: 2, live: 1 }), 'working');
  assert.equal(orbStateOf({ ...base, live: 1, brainDown: true }), 'error');
  assert.equal(orbStateOf({ ...base, phase: 'listening', brainDown: true, live: 3 }), 'listening');
  assert.equal(orbStateOf({ ...base, phase: 'transcribing' }), 'thinking');
  assert.equal(orbStateOf({ ...base, phase: 'thinking' }), 'thinking');
  assert.equal(orbStateOf({ ...base, phase: 'working' }), 'working');
  assert.equal(orbStateOf({ ...base, phase: 'speaking' }), 'speaking');
  assert.equal(orbStateOf({ ...base, phase: 'replying' }), 'speaking');
  assert.equal(orbStateOf({ ...base, phase: 'error' }), 'error');
  assert.equal(orbStateOf({ ...base, quiet: true, awake: false }), 'asleep');
  assert.equal(orbStateOf({ ...base, quiet: true, awake: true }), 'idle');
  assert.equal(orbStateOf({ ...base, link: 'offline', phase: 'speaking' }), 'asleep');
});

test('brain down and quiet hours are read from health', () => {
  assert.equal(brainDown({ checks: [{ name: 'core', ok: true }, { name: 'brain', ok: true }] }), false);
  assert.equal(brainDown({ checks: [{ name: 'brain', ok: false, detail: 'No key in the Keychain' }] }), true);
  assert.equal(brainDown({ checks: [{ name: 'core', ok: false }] }), true);
  assert.equal(brainDown({ checks: [{ name: 'calendar', ok: false }] }), false);
  assert.equal(brainDown({}), false);
  assert.equal(brainDown(undefined), false);
  assert.equal(inQuietHours([0, 8], 1), true);
  assert.equal(inQuietHours([0, 8], 8), false);
  assert.equal(inQuietHours([23, 7], 23), true);
  assert.equal(inQuietHours([23, 7], 3), true);
  assert.equal(inQuietHours([23, 7], 12), false);
  assert.equal(inQuietHours(null, 3), false);
});

test('frame-rate policy: hidden stops, idle 30, active 60, reduced motion static', () => {
  assert.deepEqual(framePolicy({ visible: false, state: 'speaking' }), { mode: 'stopped', fps: 0 });
  assert.deepEqual(framePolicy({ shown: false, state: 'listening' }), { mode: 'stopped', fps: 0 });
  assert.deepEqual(framePolicy({ state: 'idle' }), { mode: 'live', fps: 30 });
  assert.deepEqual(framePolicy({ state: 'needs-you' }), { mode: 'live', fps: 30 });
  assert.deepEqual(framePolicy({ state: 'error' }), { mode: 'live', fps: 30 });
  assert.deepEqual(framePolicy({ state: 'asleep' }), { mode: 'live', fps: 12 });
  for (const state of ACTIVE_STATES) assert.deepEqual(framePolicy({ state }), { mode: 'live', fps: 60 }, state);
  assert.deepEqual(framePolicy({ state: 'idle', blending: true }), { mode: 'live', fps: 60 });
  assert.deepEqual(framePolicy({ state: 'idle', moving: true }), { mode: 'live', fps: 60 });
  assert.deepEqual(framePolicy({ state: 'speaking', focused: false }), { mode: 'live', fps: 30 });
  assert.deepEqual(framePolicy({ state: 'speaking', reducedMotion: true }), { mode: 'static', fps: 0 });
  assert.deepEqual(framePolicy({ state: 'speaking', reducedMotion: true, visible: false }), { mode: 'stopped', fps: 0 });
});

// A 60 Hz display: each `tick()` runs the one pending rAF callback 16.67 ms later.
function display() {
  let pending = null;
  let id = 0;
  let now = 1000;
  const draws = [];
  const loopArgs = {
    draw: (t, dt) => draws.push({ t, dt }),
    raf: fn => { pending = fn; id += 1; return id; },
    caf: () => { pending = null; },
  };
  const tick = (n = 1) => {
    for (let i = 0; i < n; i += 1) {
      now += 1000 / 60;
      const fn = pending;
      pending = null;
      if (fn) fn(now);
    }
  };
  return { loopArgs, tick, draws, pending: () => pending !== null };
}

test('the loop draws at the policy rate and stops entirely when hidden', () => {
  const d = display();
  const loop = createLoop(d.loopArgs);
  assert.equal(d.pending(), false, 'the loop ran before it was given a policy');
  loop.setPolicy(framePolicy({ state: 'speaking' }));
  d.tick(60);
  assert.equal(d.draws.length, 60, 'active is not 60 fps');
  d.draws.length = 0;
  loop.setPolicy(framePolicy({ state: 'idle' }));
  d.tick(60);
  assert.ok(d.draws.length >= 29 && d.draws.length <= 31, `idle drew ${d.draws.length} frames in a second`);
  d.draws.length = 0;
  loop.setPolicy(framePolicy({ state: 'asleep' }));
  d.tick(60);
  assert.ok(d.draws.length >= 11 && d.draws.length <= 13, `asleep drew ${d.draws.length}`);
  d.draws.length = 0;
  loop.setPolicy(framePolicy({ state: 'speaking', visible: false }));
  assert.equal(d.pending(), false, 'a hidden window still has a frame requested');
  assert.equal(loop.running, false);
  d.tick(60);
  assert.equal(d.draws.length, 0, 'a hidden window drew');
  loop.invalidate();
  assert.equal(d.pending(), false, 'invalidate woke a hidden window');
  loop.setPolicy(framePolicy({ state: 'idle' }));
  d.tick(2);
  assert.ok(d.draws.length >= 1, 'it did not come back');
});

test('reduced motion: one still frame per change, and only the frames of a cross-fade', () => {
  const d = display();
  let fadeUntil = 0;
  const loop = createLoop({ ...d.loopArgs, wantsFrame: now => now < fadeUntil });
  loop.setPolicy(framePolicy({ state: 'idle', reducedMotion: true }));
  d.tick(30);
  assert.equal(d.draws.length, 1, 'a still sphere kept drawing');
  assert.equal(d.pending(), false);
  assert.equal(d.draws[0].dt, 0, 'time moved in a still frame');
  fadeUntil = 1000 + 31 * (1000 / 60) + 400;
  loop.invalidate();
  d.tick(60);
  assert.ok(d.draws.length > 15 && d.draws.length < 30, `the cross-fade drew ${d.draws.length - 1} frames`);
  assert.equal(d.pending(), false, 'it kept drawing after the cross-fade');
});

test('syllables are counted well enough to pace speech', () => {
  assert.equal(syllables('the'), 1);
  assert.equal(syllables('table'), 1);
  assert.equal(syllables('reply'), 2);
  assert.equal(syllables('available'), 3);
  assert.equal(syllables('hmm'), 1);
  assert.equal(syllables('—'), 0);
  assert.ok(syllables('مرحبا') >= 1);
});

test('the envelope paces text at the speaking rate, with pauses at punctuation', () => {
  const words = 'You have two reminders due today and one approval waiting';
  const { pulses, end } = schedule(words, 0);
  const said = words.split(' ').length;
  const wpm = said / (end / 60000);
  assert.ok(wpm > SPEAK_WPM * 0.6 && wpm < SPEAK_WPM * 1.4, `paced at ${Math.round(wpm)} wpm`);
  assert.ok(pulses.length >= said, 'fewer pulses than words');
  for (let i = 1; i < pulses.length; i += 1) assert.ok(pulses[i].t > pulses[i - 1].t);
  const plain = schedule('one two three four', 0).end;
  const paused = schedule('one, two. three four', 0).end;
  assert.ok(paused - plain > 400, 'punctuation added no pause');
  assert.equal(schedule('', 0).pulses.length, 0);
});

test('a pulse rises fast, falls slow and ends', () => {
  assert.equal(pulseAt(-5), 0);
  assert.ok(pulseAt(20) > 0.3 && pulseAt(45) === 1);
  assert.ok(pulseAt(100) > pulseAt(200));
  assert.equal(pulseAt(400), 0);
});

test('the streaming envelope moves while there are words and rests after', () => {
  const env = createEnvelope();
  assert.equal(env.sample(0), 0);
  env.push('Two reminders are du', 0);
  env.push('e this morning. ', 300);
  let peak = 0;
  let quiet = 0;
  let t = 0;
  for (; t < 6000 && !env.done(t); t += 16) {
    const v = env.sample(t);
    assert.ok(v >= 0 && v <= 1);
    peak = Math.max(peak, v);
    if (v < 0.15) quiet += 1;
  }
  assert.ok(peak > 0.8, 'the voice never rose');
  assert.ok(quiet > 3, 'the voice never dipped between syllables');
  assert.ok(t > 1200 && t < 4000, `six words took ${t} ms`);
  assert.equal(env.sample(t + 500), 0, 'the voice did not rest');
});

test('a word cut by the stream is one word, and a sentence can replace the queue', () => {
  const a = createEnvelope();
  a.push('avail', 0);
  assert.equal(a.pending, 0, 'half a word was spoken');
  a.push('able now', 10);
  a.flush(20);
  const b = createEnvelope();
  b.push('available now ', 0);
  assert.equal(a.pending, b.pending);
  b.say('Done.', 5000);
  assert.equal(b.pending, 1);
  b.reset();
  assert.equal(b.done(0), true);
});
