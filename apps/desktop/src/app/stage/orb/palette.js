// The orb's colours: one pair per state, for each theme.
//
//   core  the dots facing you (the lit front of the sphere)
//   rim   the dots at the edge and behind it (depth shading mixes core -> rim)
//   ink   the same hue as text: the small status word under the orb
//
// The shader blends core and rim across the sphere and the engine cross-fades
// from one state's pair to the next in 400-700 ms, so the orb changes colour
// with what is happening without a flash. Every hue comes from the app's
// tokens (tokens.css): the orb is the accent gradient, teal (`--orb-from`) to
// violet (`--orb-to`), and each state leans along it, so states differ in a
// way the eye reads at a glance (tests/stagePalette.test.mjs).
//
//   idle       the gradient itself: teal face, violet edge
//   listening  light teal, your voice brightens it
//   thinking   violet
//   working    the blue between the two; the orbiting streams share it
//   speaking   near-white at the face, violet at the edge
//   needs-you  the warning amber (`--warning`), the band pulses in it
//   error      the danger red (`--danger-text`), dim, sagging
//   asleep     dim slate: quiet hours, or the core is not connected
//
// Light theme: the same hues, deeper, on paper; the face is the darker end.
// `--orb-from`, `--orb-to`, `--warning` and `--danger-text` are read from the
// page when there is one, so a change to the tokens recolours the orb; the
// values below are the same tokens, for node tests and for a page without CSS.

export const PALETTE_STATES = Object.freeze([
  'idle', 'listening', 'thinking', 'working', 'speaking', 'needs-you', 'error', 'asleep',
]);

/** The token values tokens.css gives each theme (the fallbacks when there is no page to read). */
export const TOKENS = Object.freeze({
  dark: Object.freeze({ from: '#2DD4BF', to: '#8B5CF6', bg: '#0B1020', warning: '#FBBF24', danger: '#FB7185' }),
  light: Object.freeze({ from: '#14B8A6', to: '#7C3AED', bg: '#F7F9FC', warning: '#B45309', danger: '#BE123C' }),
});

const HEX6 = /^#[0-9A-F]{6}$/i;

/** '#RRGGBB' -> [r, g, b] in 0..1. */
export function rgb(hex) {
  const n = parseInt(String(hex).slice(1), 16);
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}

const hex2 = v => Math.round(Math.max(0, Math.min(1, v)) * 255).toString(16).padStart(2, '0').toUpperCase();

/** `a` moved toward `b` by `k` (0..1), as '#RRGGBB'. */
export function mixHex(a, b, k) {
  const x = rgb(a);
  const y = rgb(b);
  return `#${hex2(x[0] + (y[0] - x[0]) * k)}${hex2(x[1] + (y[1] - x[1]) * k)}${hex2(x[2] + (y[2] - x[2]) * k)}`;
}

// The pairs that come straight from tokens: idle is the gradient, needs-you and error are the warning and danger
// roles. Dark: the teal face, the violet edge sunk a little into the background so the sphere has depth.
// Light: the violet face (the darker end reads as the near side on paper), the teal edge.
function tokenPairs(theme, t) {
  if (theme === 'light') {
    return {
      idle: { core: t.to, rim: t.from, ink: t.to },
      'needs-you': { core: t.warning, ink: t.warning },
      error: { core: t.danger, ink: t.danger },
    };
  }
  return {
    idle: { core: t.from, rim: mixHex(t.to, t.bg, 0.3), ink: t.from },
    'needs-you': { core: t.warning, ink: t.warning },
    error: { core: t.danger, ink: t.danger },
  };
}

const BASE = {
  dark: {
    listening: { core: '#99F6E4', rim: '#0F766E', ink: '#5EEAD4' },
    thinking: { core: '#C4B5FD', rim: '#4C1D95', ink: '#C4B5FD' },
    working: { core: '#7DD3FC', rim: '#1E3A8A', ink: '#7DD3FC' },
    speaking: { core: '#E6FFFB', rim: '#6D28D9', ink: '#CCFBF1' },
    'needs-you': { rim: '#78350F' },
    error: { rim: '#881337' },
    asleep: { core: '#6B78A0', rim: '#1A2440', ink: '#8C97B2' },
  },
  light: {
    listening: { core: '#0F766E', rim: '#5EEAD4', ink: '#0F766E' },
    thinking: { core: '#5B21B6', rim: '#C4B5FD', ink: '#5B21B6' },
    working: { core: '#075985', rim: '#7DD3FC', ink: '#075985' },
    speaking: { core: '#134E4A', rim: '#A78BFA', ink: '#134E4A' },
    'needs-you': { rim: '#FCD34D' },
    error: { rim: '#FDA4AF' },
    asleep: { core: '#5F6A80', rim: '#A3AEC2', ink: '#5F6A80' },
  },
};

function build(theme, tokens) {
  const own = tokenPairs(theme, tokens);
  const out = {};
  for (const state of PALETTE_STATES) out[state] = Object.freeze({ ...BASE[theme][state], ...own[state] });
  return Object.freeze(out);
}

export const PALETTE = Object.freeze({ dark: build('dark', TOKENS.dark), light: build('light', TOKENS.light) });

// The page's own token values, read once per theme the page is showing (a theme switch reads again).
const live = { dark: null, light: null };

function readTokens(theme) {
  const doc = globalThis.document;
  if (!doc?.documentElement || typeof globalThis.getComputedStyle !== 'function') return null;
  const shown = doc.documentElement.dataset?.theme === 'light' ? 'light' : 'dark';
  if (shown !== theme) return null;
  if (live[theme]) return live[theme];
  const css = globalThis.getComputedStyle(doc.documentElement);
  const pick = (name, fallback) => {
    const v = String(css.getPropertyValue(name) || '').trim();
    return HEX6.test(v) ? v.toUpperCase() : fallback;
  };
  const t = TOKENS[theme];
  const read = { from: pick('--orb-from', t.from), to: pick('--orb-to', t.to), bg: pick('--bg-0', t.bg), warning: pick('--warning', t.warning), danger: pick('--danger-text', t.danger) };
  live[theme] = build(theme, read);
  return live[theme];
}

/** Forget what was read from the page (the tokens or the theme changed). */
export function refreshTokens() {
  live.dark = null;
  live.light = null;
}

/** The pairs for a theme: the page's tokens when it has them, else the built-in copy. */
export function paletteFor(theme = 'dark') {
  const t = theme === 'light' ? 'light' : 'dark';
  return readTokens(t) || PALETTE[t];
}

// The states that follow one another in a real turn or a real day. These must
// differ more than any two states must.
export const ADJACENT = Object.freeze([
  ['idle', 'listening'], ['listening', 'thinking'], ['thinking', 'working'], ['working', 'speaking'],
  ['thinking', 'speaking'], ['speaking', 'idle'], ['speaking', 'listening'], ['idle', 'needs-you'],
  ['idle', 'working'], ['idle', 'thinking'], ['idle', 'error'], ['idle', 'asleep'], ['asleep', 'error'],
  ['needs-you', 'listening'], ['needs-you', 'working'],
]);

/** Which palette a moment uses: the orb's state (anything unknown reads as idle). */
export function paletteState(orbState, _tone = '') {
  return PALETTE_STATES.includes(orbState) ? orbState : 'idle';
}

/** The colour cross-fade, ms: quick to your voice, slow into trouble and sleep, always 400-700. */
export const COLOR_MIN = 400;
export const COLOR_MAX = 700;
export function colorMs(from, to) {
  if (to === 'listening') return 420;
  if (to === 'error' || to === 'asleep') return 680;
  if (from === 'asleep' || from === 'error') return 600;
  return 540;
}

/**
 * What the shader is given for a state: core, rim and the signal colour (the
 * ripples, the band, the streams), as nine numbers. The signal is the core
 * pushed toward the light (dark theme) or deepened (light theme), so a state's
 * active signal is always its own hue.
 */
export function colorsOf(state, theme = 'dark', out = new Float32Array(9)) {
  const set = paletteFor(theme);
  const p = set[state] || set.idle;
  const core = rgb(p.core);
  const rim = rgb(p.rim);
  for (let i = 0; i < 3; i += 1) {
    out[i] = core[i];
    out[3 + i] = rim[i];
    out[6 + i] = theme === 'light' ? core[i] * 0.86 : core[i] + (1 - core[i]) * 0.3;
  }
  return out;
}

/** The status word's colour for a state, as CSS. */
export const inkOf = (state, theme = 'dark') => {
  const set = paletteFor(theme);
  return (set[state] || set.idle).ink;
};

/**
 * The cross-fade itself: from what is on screen to the next state's colours,
 * smoothstep over colorMs. A change in the middle of a change starts from the
 * colour on screen. No clock inside: `now` is passed in.
 */
export function createColorFade(state = 'idle', theme = 'dark') {
  let key = state;
  let to = colorsOf(state, theme);
  const from = Float32Array.from(to);
  const cur = Float32Array.from(to);
  let t0 = 0;
  let ms = 0;
  function sample(now) {
    const k = ms > 0 ? Math.max(0, Math.min(1, (now - t0) / ms)) : 1;
    const e = k * k * (3 - 2 * k);
    for (let i = 0; i < 9; i += 1) cur[i] = from[i] + (to[i] - from[i]) * e;
    return cur;
  }
  return {
    get state() { return key; },
    sample,
    /** True when the target changed. `instant` for a theme switch and the first frame. */
    set(next, nextTheme, now, instant = false) {
      const target = colorsOf(next, nextTheme);
      if (next === key && target.every((v, i) => v === to[i])) return false;
      from.set(sample(now));
      ms = instant ? 0 : colorMs(key, next);
      to = target;
      key = next;
      t0 = now;
      return true;
    },
    blending: now => ms > 0 && now - t0 < ms,
    blendEnds: () => t0 + ms,
  };
}
