// The orb's colours (src/app/stage/orb/palette.js): one core + rim pair per
// state in each theme, states that tell apart at a glance, and a cross-fade
// that takes 400-700 ms and starts from what is on screen.
import test from 'node:test';
import assert from 'node:assert/strict';

import { PALETTE, PALETTE_STATES, TOKENS, ADJACENT, paletteState, colorMs, COLOR_MIN, COLOR_MAX, colorsOf, createColorFade, rgb, inkOf } from '../src/app/stage/orb/palette.js';
import { ORB_STATES } from '../src/app/stage/orb/states.js';
import { framePolicy, createLoop } from '../src/app/stage/orb/policy.js';

// sRGB -> OKLab, for a distance that follows what the eye sees.
const lin = c => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
function oklab(hex) {
  const [r, g, b] = rgb(hex).map(lin);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}
const distance = (x, y) => { const a = oklab(x); const b = oklab(y); return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]); };
const chroma = hex => { const [, a, b] = oklab(hex); return Math.hypot(a, b); };
const luminance = hex => { const [r, g, b] = rgb(hex).map(lin); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const contrast = (x, y) => { const [a, b] = [luminance(x), luminance(y)].sort((p, q) => q - p); return (a + 0.05) / (b + 0.05); };
const HEX = /^#[0-9A-F]{6}$/;

test('every orb state has a core and rim pair in dark and in light', () => {
  for (const state of ORB_STATES) assert.ok(PALETTE_STATES.includes(state), `${state} has no palette`);
  for (const theme of ['dark', 'light']) {
    for (const state of PALETTE_STATES) {
      const p = PALETTE[theme][state];
      assert.ok(p, `${theme}.${state}`);
      for (const key of ['core', 'rim', 'ink']) assert.match(p[key], HEX, `${theme}.${state}.${key}`);
    }
  }
});

test('each pair still reads as a sphere: the face and the edge differ in lightness the right way round', () => {
  for (const state of PALETTE_STATES) {
    const d = PALETTE.dark[state];
    const l = PALETTE.light[state];
    assert.ok(oklab(d.core)[0] - oklab(d.rim)[0] > 0.2, `dark ${state}: the face is not lighter than the edge`);
    assert.ok(oklab(l.rim)[0] - oklab(l.core)[0] > 0.05, `light ${state}: the face is not darker than the edge`);
  }
});

test('states that follow each other differ clearly; no two states are the same colour', () => {
  for (const theme of ['dark', 'light']) {
    const set = PALETTE[theme];
    for (const [a, b] of ADJACENT) {
      const d = distance(set[a].core, set[b].core);
      assert.ok(d >= 0.06, `${theme}: ${a} -> ${b} differ by only ${d.toFixed(3)}`);
    }
    for (let i = 0; i < PALETTE_STATES.length; i += 1) {
      for (let j = i + 1; j < PALETTE_STATES.length; j += 1) {
        const [a, b] = [PALETTE_STATES[i], PALETTE_STATES[j]];
        const d = distance(set[a].core, set[b].core) + 0.5 * distance(set[a].rim, set[b].rim);
        assert.ok(d >= 0.05, `${theme}: ${a} and ${b} look alike (${d.toFixed(3)})`);
      }
    }
  }
});

test('the orb is the accent gradient: idle is the teal and violet tokens, the other hues are the token roles', () => {
  const hue = hex => { const [, a, b] = oklab(hex); return ((Math.atan2(b, a) * 180) / Math.PI + 360) % 360; };
  const between = (h, lo, hi) => h > lo && h < hi;
  assert.equal(PALETTE.dark.idle.core, TOKENS.dark.from, 'dark idle face is --orb-from');
  assert.equal(PALETTE.light.idle.core, TOKENS.light.to, 'light idle face is --orb-to');
  assert.equal(PALETTE.light.idle.rim, TOKENS.light.from, 'light idle edge is --orb-from');
  for (const theme of ['dark', 'light']) {
    const p = PALETTE[theme];
    assert.ok(between(hue(p.idle.core), 170, 195) || between(hue(p.idle.core), 280, 305), `${theme} idle face is neither teal nor violet`);
    assert.ok(between(hue(p.idle.rim), 170, 195) || between(hue(p.idle.rim), 280, 305), `${theme} idle edge is neither teal nor violet`);
    assert.ok(between(hue(p.listening.core), 165, 200), `${theme} listening is not teal`);
    assert.ok(between(hue(p.thinking.core), 280, 310), `${theme} thinking is not violet`);
    assert.ok(between(hue(p.working.core), 200, 255), `${theme} working is not the blue between teal and violet`);
    assert.ok(between(hue(p['needs-you'].core), 40, 95), `${theme} needs-you is not amber`);
    assert.equal(p['needs-you'].core, TOKENS[theme].warning, `${theme} needs-you is --warning`);
    assert.equal(p.error.core, TOKENS[theme].danger, `${theme} error is --danger-text`);
    for (const state of PALETTE_STATES) {
      for (const key of ['core', 'rim']) assert.ok(chroma(PALETTE[theme][state][key]) <= 0.26, `${theme}.${state}.${key} is beyond the brand's own saturation`);
    }
  }
});

test('the status word can be read in every state colour, on both grounds (WCAG AA 4.5:1)', () => {
  for (const state of PALETTE_STATES) {
    assert.ok(contrast(inkOf(state, 'dark'), TOKENS.dark.bg) >= 4.5, `dark ${state} ink`);
    assert.ok(contrast(inkOf(state, 'light'), TOKENS.light.bg) >= 4.5, `light ${state} ink`);
  }
});

test('the palette follows the orb state; anything unknown is idle', () => {
  for (const state of ORB_STATES) assert.equal(paletteState(state), state);
  assert.equal(paletteState('idle', 'anything'), 'idle');
  assert.equal(paletteState('nonsense'), 'idle');
});

test('colour cross-fades take 400-700 ms, land exactly, and a change mid-fade starts from the colour on screen', () => {
  for (const from of PALETTE_STATES) {
    for (const to of PALETTE_STATES) {
      if (from === to) continue;
      const ms = colorMs(from, to);
      assert.ok(ms >= COLOR_MIN && ms <= COLOR_MAX, `${from} -> ${to}: ${ms} ms`);
      const fade = createColorFade(from, 'dark');
      assert.equal(fade.set(to, 'dark', 1000), true);
      const a = colorsOf(from, 'dark');
      const b = colorsOf(to, 'dark');
      const mid = Array.from(fade.sample(1000 + ms / 2));
      for (let i = 0; i < 9; i += 1) assert.ok(Math.abs(mid[i] - (a[i] + b[i]) / 2) < 1e-6, `${from} -> ${to} is not halfway at half time`);
      assert.deepEqual(Array.from(fade.sample(1000 + ms)), Array.from(b));
      assert.equal(fade.blending(1000 + ms), false);
    }
  }
  const fade = createColorFade('idle', 'dark');
  fade.set('listening', 'dark', 0);
  const onScreen = Array.from(fade.sample(200));
  fade.set('thinking', 'dark', 200);
  assert.deepEqual(Array.from(fade.sample(200)), onScreen, 'the colour jumped');
  assert.equal(fade.set('thinking', 'dark', 210), false, 'the same state restarted the fade');
  // A theme change is a fade too, to the same state's other pair.
  assert.equal(fade.set('thinking', 'light', 1000), true);
  assert.deepEqual(Array.from(fade.sample(1000 + colorMs('thinking', 'thinking'))), Array.from(colorsOf('thinking', 'light')));
});

test('reduced motion: the colour still cross-fades, frame by frame, and nothing else draws', () => {
  assert.equal(framePolicy({ reducedMotion: true, state: 'listening' }).mode, 'static');
  const fade = createColorFade('idle', 'dark');
  let t = 0;
  const frames = [];
  const queue = [];
  const loop = createLoop({ draw: now => frames.push(Array.from(fade.sample(now))), raf: fn => { queue.push(fn); return queue.length; }, caf: () => {}, wantsFrame: now => fade.blending(now) });
  loop.setPolicy({ mode: 'static', fps: 0 });
  queue.shift()(t);
  assert.equal(frames.length, 1, 'one still frame');
  fade.set('listening', 'dark', t);
  loop.invalidate();
  while (queue.length && t < 2000) { t += 16; queue.shift()(t); }
  assert.ok(frames.length > 20, `the cross-fade drew only ${frames.length} frames`);
  assert.deepEqual(frames[frames.length - 1], Array.from(colorsOf('listening', 'dark')), 'the fade did not land');
  assert.equal(queue.length, 0, 'the loop kept running after the fade');
});

test('the signal colour (ripples, band, streams) is the state\'s own hue', () => {
  for (const state of PALETTE_STATES) {
    const c = colorsOf(state, 'dark');
    const core = c.slice(0, 3);
    const signal = c.slice(6, 9);
    // Lighter, never a different hue: the channels keep their order.
    const order = v => [0, 1, 2].sort((i, j) => v[j] - v[i]).join('');
    if (Math.max(...core) - Math.min(...core) > 0.04) assert.equal(order(signal), order(core), state);
    assert.ok(signal.every((v, i) => v >= core[i] - 1e-6), `${state}: the signal is darker than the face`);
  }
});
