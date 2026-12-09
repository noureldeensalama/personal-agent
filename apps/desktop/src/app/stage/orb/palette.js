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
//
// The accent (src/accent.js, `data-accent` on the root) moves the orb with it:
// each accent has its own gradient (`--orb-from` / `--orb-to` in tokens.css)
// and its own listening and speaking shades. Where an accent would land on a
// state's hue (violet on thinking, blue on working) that state takes teal, the
// brand's other end, so states still tell apart (tests/accent.test.mjs).

export const PALETTE_STATES = Object.freeze([
  'idle', 'listening', 'thinking', 'working', 'speaking', 'needs-you', 'error', 'asleep',
]);

const STATUS = Object.freeze({
  dark: Object.freeze({ bg: '#0B1020', warning: '#FBBF24', danger: '#FB7185' }),
  light: Object.freeze({ bg: '#F7F9FC', warning: '#B45309', danger: '#BE123C' }),
});

// Per accent and theme: the gradient (the same values as tokens.css) and the states that follow the accent.
// Dark: the face is the bright accent, the edge its companion sunk into the background; listening is a pale tint of
// the accent on a deep edge. Light: the face is the deep end (`to`), the edge the mid accent (`from`); listening is
// the accent's strong shade on a pale edge.
const TEAL_THINK = Object.freeze({
  dark: { core: '#99F6E4', rim: '#0F766E', ink: '#5EEAD4' },
  light: { core: '#0F766E', rim: '#5EEAD4', ink: '#0F766E' },
});
export const ACCENT_ORB = Object.freeze({
  teal: {
    dark: { from: '#2DD4BF', to: '#8B5CF6', listening: { core: '#99F6E4', rim: '#0F766E', ink: '#5EEAD4' }, speaking: { core: '#E6FFFB', ink: '#CCFBF1' } },
    light: { from: '#14B8A6', to: '#7C3AED', listening: { core: '#0F766E', rim: '#5EEAD4', ink: '#0F766E' }, speaking: { core: '#134E4A', ink: '#134E4A' } },
  },
  violet: {
    dark: { from: '#A78BFA', to: '#6366F1', listening: { core: '#DDD6FE', rim: '#5B21B6', ink: '#C4B5FD' }, speaking: { core: '#F5F3FF', ink: '#EDE9FE' }, thinking: TEAL_THINK.dark },
    light: { from: '#8B5CF6', to: '#4C1D95', listening: { core: '#7C3AED', rim: '#DDD6FE', ink: '#6D28D9' }, speaking: { core: '#2E1065', ink: '#2E1065' }, thinking: TEAL_THINK.light },
  },
  blue: {
    dark: { from: '#60A5FA', to: '#8B5CF6', listening: { core: '#BFDBFE', rim: '#1E40AF', ink: '#93C5FD' }, speaking: { core: '#EFF6FF', ink: '#DBEAFE' }, working: TEAL_THINK.dark },
    light: { from: '#3B82F6', to: '#1E3A8A', listening: { core: '#2563EB', rim: '#BFDBFE', ink: '#1D4ED8' }, speaking: { core: '#172554', ink: '#172554' }, working: TEAL_THINK.light },
  },
  amber: {
    dark: { from: '#FB923C', to: '#DB2777', listening: { core: '#FED7AA', rim: '#9A3412', ink: '#FDBA74' }, speaking: { core: '#FFF7ED', ink: '#FFEDD5' } },
    light: { from: '#CA8A04', to: '#5C3A06', listening: { core: '#7D5402', rim: '#FCD9A8', ink: '#6A4602' }, speaking: { core: '#3B2604', ink: '#3B2604' } },
  },
  rose: {
    dark: { from: '#F07CC8', to: '#8B5CF6', listening: { core: '#FBCFE8', rim: '#9D174D', ink: '#F9A8D4' }, speaking: { core: '#FDF2F8', ink: '#FCE7F3' } },
    light: { from: '#D0359C', to: '#6B0F4B', listening: { core: '#B81A85', rim: '#FBCFE8', ink: '#9D1772' }, speaking: { core: '#500724', ink: '#500724' } },
  },
  lime: {
    dark: { from: '#A3E635', to: '#0D9488', listening: { core: '#D9F99D', rim: '#3F6212', ink: '#BEF264' }, speaking: { core: '#F7FEE7', ink: '#ECFCCB' } },
    light: { from: '#65A30D', to: '#2F4A0B', listening: { core: '#4D7C0F', rim: '#D9F99D', ink: '#3F6212' }, speaking: { core: '#1A2E05', ink: '#1A2E05' } },
  },
});
export const ORB_ACCENTS = Object.freeze(Object.keys(ACCENT_ORB));

/** The token values tokens.css gives each theme for an accent (the fallbacks when there is no page to read). */
export function tokensFor(theme = 'dark', accent = 'teal') {
  const t = theme === 'light' ? 'light' : 'dark';
  const a = ACCENT_ORB[accent] ? accent : 'teal';
  return { from: ACCENT_ORB[a][t].from, to: ACCENT_ORB[a][t].to, ...STATUS[t] };
}

/** The teal tokens, per theme. */
export const TOKENS = Object.freeze({
  dark: Object.freeze(tokensFor('dark')),
  light: Object.freeze(tokensFor('light')),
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
    thinking: { core: '#C4B5FD', rim: '#4C1D95', ink: '#C4B5FD' },
    working: { core: '#7DD3FC', rim: '#1E3A8A', ink: '#7DD3FC' },
    speaking: { rim: '#6D28D9' },
    'needs-you': { rim: '#78350F' },
    error: { rim: '#881337' },
    asleep: { core: '#6B78A0', rim: '#1A2440', ink: '#8C97B2' },
  },
  light: {
    thinking: { core: '#5B21B6', rim: '#C4B5FD', ink: '#5B21B6' },
    working: { core: '#075985', rim: '#7DD3FC', ink: '#075985' },
    speaking: { rim: '#A78BFA' },
    'needs-you': { rim: '#FCD34D' },
    error: { rim: '#FDA4AF' },
    asleep: { core: '#5F6A80', rim: '#A3AEC2', ink: '#5F6A80' },
  },
};

// The accent's own states: listening and speaking always, and the state it would otherwise collide with.
function accentPairs(theme, accent) {
  const own = ACCENT_ORB[accent]?.[theme] || ACCENT_ORB.teal[theme];
  const out = { listening: own.listening, speaking: own.speaking };
  if (own.thinking) out.thinking = own.thinking;
  if (own.working) out.working = own.working;
  return out;
}

function build(theme, tokens, accent = 'teal') {
  const own = tokenPairs(theme, tokens);
  const acc = accentPairs(theme, accent);
  const out = {};
  for (const state of PALETTE_STATES) out[state] = Object.freeze({ ...BASE[theme][state], ...acc[state], ...own[state] });
  return Object.freeze(out);
}

/** Every accent's palette in both themes, from the built-in token copy. */
export const PALETTES = Object.freeze(Object.fromEntries(ORB_ACCENTS.map(a => [a, Object.freeze({
  dark: build('dark', tokensFor('dark', a), a),
  light: build('light', tokensFor('light', a), a),
})])));

/** The teal palette (the default accent). */
export const PALETTE = PALETTES.teal;

// The page's own token values, read once per theme and accent the page is showing (a switch reads again).
const live = new Map();

/** The accent the page shows (`data-accent` on the root), or teal without a page. */
export function pageAccent() {
  const a = globalThis.document?.documentElement?.dataset?.accent;
  return ACCENT_ORB[a] ? a : 'teal';
}

function readTokens(theme, accent) {
  const doc = globalThis.document;
  if (!doc?.documentElement || typeof globalThis.getComputedStyle !== 'function') return null;
  const shown = doc.documentElement.dataset?.theme === 'light' ? 'light' : 'dark';
  if (shown !== theme || pageAccent() !== accent) return null;
  const key = `${theme}:${accent}`;
  if (live.has(key)) return live.get(key);
  const css = globalThis.getComputedStyle(doc.documentElement);
  const t = tokensFor(theme, accent);
  const pick = (name, fallback) => {
    const v = String(css.getPropertyValue(name) || '').trim();
    return HEX6.test(v) ? v.toUpperCase() : fallback;
  };
  const read = { from: pick('--orb-from', t.from), to: pick('--orb-to', t.to), bg: pick('--bg-0', t.bg), warning: pick('--warning', t.warning), danger: pick('--danger-text', t.danger) };
  const set = build(theme, read, accent);
  live.set(key, set);
  return set;
}

/** Forget what was read from the page (the tokens, the theme or the accent changed). */
export function refreshTokens() {
  live.clear();
}

/** The pairs for a theme and an accent (the page's own by default): the page's tokens when it has them, else the built-in copy. */
export function paletteFor(theme = 'dark', accent = pageAccent()) {
  const t = theme === 'light' ? 'light' : 'dark';
  const a = ACCENT_ORB[accent] ? accent : 'teal';
  return readTokens(t, a) || PALETTES[a][t];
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
export function colorsOf(state, theme = 'dark', out = new Float32Array(9), accent = pageAccent()) {
  const set = paletteFor(theme, accent);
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
export const inkOf = (state, theme = 'dark', accent = pageAccent()) => {
  const set = paletteFor(theme, accent);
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
