// The accent colour (src/accent.js, the `data-accent` blocks in src/tokens.css, the orb's accent palettes in
// src/app/stage/orb/palette.js): the names, where the choice comes from, and every contrast the shades must keep.
// The contrast numbers in tokens.css come from this file's measurements, read from tokens.css itself.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

import {
  ACCENTS, DEFAULT_ACCENT, ACCENT_KEY, cleanAccent, accentOfSettings, accentFromFrame, accentFromSearch, initialAccent,
  applyAccent, bootAccent, currentAccent, subscribeAccent, accentFrame, resetAccent,
} from '../src/accent.js';
import { ACCENT_ORB, ORB_ACCENTS, PALETTES, PALETTE_STATES, ADJACENT, tokensFor, rgb, inkOf } from '../src/app/stage/orb/palette.js';
import { fixtureSettings } from '../src/app/fixtures/state.js';
import { buildFixture, fixtureTransport } from '../src/app/fixtures/transport.js';

/* ---- colour arithmetic ------------------------------------------------------------------------------------------ */

const lin = c => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const luminance = hex => { const [r, g, b] = rgb(hex).map(lin); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const contrast = (x, y) => { const [a, b] = [luminance(x), luminance(y)].sort((p, q) => q - p); return (a + 0.05) / (b + 0.05); };
function oklab(hex) {
  const [r, g, b] = rgb(hex).map(lin);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}
const distance = (x, y) => { const a = oklab(x); const b = oklab(y); return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]); };
const hue = hex => { const [, a, b] = oklab(hex); return ((Math.atan2(b, a) * 180) / Math.PI + 360) % 360; };
const hueGap = (x, y) => { const d = Math.abs(hue(x) - hue(y)); return Math.min(d, 360 - d); };
const chroma = hex => { const [, a, b] = oklab(hex); return Math.hypot(a, b); };
/** `fg` at `alpha` over `bg` (what color-mix(in srgb, fg N%, transparent) on bg paints), as '#RRGGBB'. */
function over(fg, alpha, bg) {
  const f = rgb(fg);
  const b = rgb(bg);
  return `#${f.map((v, i) => Math.round((v * alpha + b[i] * (1 - alpha)) * 255).toString(16).padStart(2, '0')).join('').toUpperCase()}`;
}

/* ---- tokens.css, as the browser would resolve it for each theme and accent ---------------------------------- */

const css = await readFile(new URL('../src/tokens.css', import.meta.url), 'utf8');
function blocks(text) {
  const out = [];
  const re = /([^{}]+)\{([^{}]*)\}/g;
  let m;
  while ((m = re.exec(text.replace(/\/\*[\s\S]*?\*\//g, '')))) {
    const decl = {};
    for (const part of m[2].split(';')) {
      const at = part.indexOf(':');
      if (at > 0) decl[part.slice(0, at).trim()] = part.slice(at + 1).trim();
    }
    out.push({ selectors: m[1].split(',').map(s => s.trim()), decl });
  }
  return out;
}
const BLOCKS = blocks(css);
function block(selector) {
  const found = BLOCKS.find(b => b.selectors.includes(selector));
  assert.ok(found, `tokens.css has no ${selector} block`);
  return found.decl;
}
/** The resolved tokens for a theme and an accent, in cascade order (later and more specific win). */
function tokens(theme, accent) {
  const t = { ...block(':root[data-theme="dark"]') };
  if (theme === 'light') Object.assign(t, block(':root[data-theme="light"]'));
  if (accent !== 'teal') {
    Object.assign(t, block(':root[data-accent]'));
    Object.assign(t, block(`:root[data-accent="${accent}"]`));
    if (theme === 'light') {
      Object.assign(t, block(':root[data-theme="light"][data-accent]'));
      Object.assign(t, block(`:root[data-theme="light"][data-accent="${accent}"]`));
    }
  }
  return t;
}
const HEX = /^#[0-9A-F]{6}$/i;
/** The share of the accent in a derived tint: the color-mix percentage for an accent block, the rgba alpha for teal. */
function tintAlpha(value) {
  const mix = /color-mix\(in srgb, var\(--accent\) (\d+)%, transparent\)/.exec(value);
  if (mix) return Number(mix[1]) / 100;
  const rgba = /rgba\([^)]*,\s*([\d.]+)\)/.exec(value);
  assert.ok(rgba, `not a tint: ${value}`);
  return Number(rgba[1]);
}

const THEMES = ['dark', 'light'];
const report = [];

test('the accent names are the core\'s, teal first and the default', () => {
  assert.deepEqual(ACCENTS, ['teal', 'violet', 'blue', 'amber', 'rose', 'lime']);
  assert.equal(DEFAULT_ACCENT, 'teal');
  assert.deepEqual([...ORB_ACCENTS], [...ACCENTS], 'the orb has a palette for every accent');
  assert.deepEqual(fixtureSettings().options.accent, ACCENTS, 'design mode offers the same names');
});

test('every accent has a block in both themes, with hex values for the roles the orb reads', () => {
  for (const accent of ACCENTS) {
    for (const theme of THEMES) {
      const t = tokens(theme, accent);
      for (const key of ['--accent', '--accent-strong', '--accent-text', '--focus-ring', '--orb-from', '--orb-to', '--on-accent', '--caret']) {
        assert.match(t[key], HEX, `${theme} ${accent} ${key} is ${t[key]}`);
      }
      // The orb's built-in copy is the same as the page's.
      assert.equal(t['--orb-from'].toUpperCase(), ACCENT_ORB[accent][theme].from, `${theme} ${accent} --orb-from`);
      assert.equal(t['--orb-to'].toUpperCase(), ACCENT_ORB[accent][theme].to, `${theme} ${accent} --orb-to`);
    }
  }
});

test('a swatch paints the same shades as the page would: the scope blocks match the root blocks', () => {
  const roles = ['--accent', '--accent-strong', '--accent-text', '--focus-ring', '--caret', '--orb-from', '--orb-to'];
  for (const accent of ACCENTS) {
    const dark = block(`[data-accent-scope="${accent}"]`);
    const light = block(`:root[data-theme="light"] [data-accent-scope="${accent}"]`);
    for (const role of roles) {
      assert.equal(dark[role], tokens('dark', accent)[role], `dark ${accent} ${role}`);
      assert.equal(light[role], tokens('light', accent)[role], `light ${accent} ${role}`);
    }
  }
});

test('accent contrast, measured from tokens.css: text 4.5:1, labels on fills 4.5:1, focus ring 3:1, in both themes', () => {
  for (const theme of THEMES) {
    for (const accent of ACCENTS) {
      const t = tokens(theme, accent);
      const bg = t['--bg-0'];
      const surface = t['--bg-1'];
      const raised = t['--bg-raised'];
      const text = t['--accent-text'];
      const soft = over(t['--accent'], tintAlpha(t['--accent-soft']), surface);
      const m = {
        textBg: contrast(text, bg), textSurface: contrast(text, surface), textRaised: contrast(text, raised), textSoft: contrast(text, soft),
        onStrong: contrast(t['--on-accent'], t['--accent-strong']), onFill: contrast(t['--on-accent'], t['--accent']),
        ringBg: contrast(t['--focus-ring'], bg), ringSurface: contrast(t['--focus-ring'], surface),
        selection: contrast(t['--text'], over(t['--accent'], tintAlpha(t['--selection']), surface)),
      };
      report.push({ theme, accent, ...Object.fromEntries(Object.entries(m).map(([k, v]) => [k, Number(v.toFixed(2))])) });
      for (const k of ['textBg', 'textSurface', 'textRaised', 'textSoft', 'onStrong', 'selection']) assert.ok(m[k] >= 4.5, `${theme} ${accent} ${k} ${m[k].toFixed(2)}`);
      for (const k of ['ringBg', 'ringSurface']) assert.ok(m[k] >= 3, `${theme} ${accent} ${k} ${m[k].toFixed(2)}`);
      // The plain fill carries a label in dark (the composer's send, the wizard's step number); in light it carries
      // only icons, and labels sit on the strong fill.
      assert.ok(m.onFill >= (theme === 'dark' ? 4.5 : 3), `${theme} ${accent} on-accent on --accent ${m.onFill.toFixed(2)}`);
    }
  }
  if (process.env.PA_ACCENT_REPORT) console.log(JSON.stringify(report, null, 1));
});

test('no accent can be mistaken for a status colour: 20 degrees of hue and a clear OKLab step from each one', () => {
  const rows = [];
  for (const theme of THEMES) {
    for (const accent of ACCENTS) {
      const t = tokens(theme, accent);
      for (const role of ['--danger', '--danger-text', '--success', '--warning']) {
        for (const kind of ['--accent', '--accent-strong', '--accent-text']) {
          const ours = t[kind];
          const d = distance(ours, t[role]);
          const gap = hueGap(ours, t[role]);
          rows.push(`${theme} ${accent} ${kind} ${ours} vs ${role} ${t[role]}: ${d.toFixed(3)} / ${gap.toFixed(0)}deg`);
          // Teal is the pinned default; its closeness to success is reported, not changed here.
          if (accent !== 'teal') assert.ok(d >= 0.08 && gap >= 20, `${theme} ${accent} ${kind} ${ours} vs ${role} ${t[role]}: distance ${d.toFixed(3)}, hue gap ${gap.toFixed(0)}`);
        }
      }
    }
  }
  if (process.env.PA_ACCENT_REPORT) console.log(rows.join('\n'));
});

/* ---- the orb, for every accent ------------------------------------------------------------------------------ */

test('every accent\'s orb still reads as a sphere and its states tell apart', () => {
  for (const accent of ORB_ACCENTS) {
    for (const theme of THEMES) {
      const set = PALETTES[accent][theme];
      for (const state of PALETTE_STATES) {
        const p = set[state];
        for (const key of ['core', 'rim', 'ink']) assert.match(p[key], HEX, `${accent} ${theme}.${state}.${key}`);
        if (theme === 'dark') assert.ok(oklab(p.core)[0] - oklab(p.rim)[0] > 0.2, `${accent} dark ${state}: the face is not lighter than the edge`);
        else assert.ok(oklab(p.rim)[0] - oklab(p.core)[0] > 0.05, `${accent} light ${state}: the face is not darker than the edge`);
        for (const key of ['core', 'rim']) assert.ok(chroma(p[key]) <= 0.26, `${accent} ${theme}.${state}.${key} is too saturated`);
        assert.ok(contrast(p.ink, tokensFor(theme, accent).bg) >= 4.5, `${accent} ${theme} ${state} ink`);
      }
      for (const [a, b] of ADJACENT) {
        const d = distance(set[a].core, set[b].core);
        assert.ok(d >= 0.06, `${accent} ${theme}: ${a} -> ${b} differ by only ${d.toFixed(3)}`);
      }
      for (let i = 0; i < PALETTE_STATES.length; i += 1) {
        for (let j = i + 1; j < PALETTE_STATES.length; j += 1) {
          const [a, b] = [PALETTE_STATES[i], PALETTE_STATES[j]];
          const d = distance(set[a].core, set[b].core) + 0.5 * distance(set[a].rim, set[b].rim);
          assert.ok(d >= 0.05, `${accent} ${theme}: ${a} and ${b} look alike (${d.toFixed(3)})`);
        }
      }
    }
  }
});

test('the orb takes the accent: idle and listening are the accent\'s own hue, status states keep the status roles', () => {
  for (const accent of ORB_ACCENTS) {
    for (const theme of THEMES) {
      const set = PALETTES[accent][theme];
      const own = ACCENT_ORB[accent][theme];
      assert.equal(set.idle.core, theme === 'dark' ? own.from : own.to, `${accent} ${theme} idle face`);
      assert.ok(hueGap(set.listening.core, own.from) < 25, `${accent} ${theme} listening is not the accent's hue`);
      assert.equal(set['needs-you'].core, tokensFor(theme, accent).warning);
      assert.equal(set.error.core, tokensFor(theme, accent).danger);
    }
  }
  // The status word follows: the same state reads in another colour under another accent.
  assert.notEqual(inkOf('listening', 'dark', 'violet'), inkOf('listening', 'dark', 'teal'));
});

/* ---- where the choice comes from ---------------------------------------------------------------------------- */

function fakeRoot() { return { dataset: {} }; }
function fakeStorage(init = {}) {
  const data = { ...init };
  return { getItem: k => (k in data ? data[k] : null), setItem: (k, v) => { data[k] = String(v); }, data };
}

test('names are checked: anything unknown is teal', () => {
  assert.equal(cleanAccent('violet'), 'violet');
  assert.equal(cleanAccent(' Rose '), 'rose');
  assert.equal(cleanAccent('#ff0000'), 'teal');
  assert.equal(cleanAccent(undefined), 'teal');
  assert.equal(accentOfSettings({ accent: 'lime' }), 'lime');
  assert.equal(accentOfSettings({ accent: 'purple' }), undefined);
  assert.equal(accentOfSettings(null), undefined);
});

test('the document carries the accent in health.settings; the setup answer carries it at the top', () => {
  const doc = { role: 'app_state', data: { health: { settings: { accent: 'blue' } } } };
  assert.equal(accentFromFrame(doc), 'blue');
  assert.equal(accentFromFrame({ role: 'app_delta', data: { health: { settings: { accent: 'amber' } } } }), 'amber');
  assert.equal(accentFromFrame({ role: 'app_delta', data: { strip: {} } }), undefined, 'a delta without health says nothing');
  assert.equal(accentFromFrame({ role: 'setup', op: 'accent', accent: 'rose' }), 'rose');
  assert.equal(accentFromFrame({ role: 'setup', op: 'voices' }), undefined);
  assert.equal(accentFromFrame({ role: 'app_reply', text: 'violet' }), undefined);
});

test('before the core answers: the URL wins, then the cache, then teal', () => {
  assert.equal(accentFromSearch('?fixture=1&accent=lime'), 'lime');
  assert.equal(accentFromSearch('?accent=nope'), '');
  assert.equal(initialAccent({ search: '?accent=amber', storage: fakeStorage({ [ACCENT_KEY]: 'violet' }) }), 'amber');
  assert.equal(initialAccent({ search: '', storage: fakeStorage({ [ACCENT_KEY]: 'violet' }) }), 'violet');
  assert.equal(initialAccent({ search: '', storage: fakeStorage({ [ACCENT_KEY]: 'garbage' }) }), 'teal');
  assert.equal(initialAccent({ search: '', storage: null }), 'teal');
});

test('applying an accent sets the root attribute (none for teal), caches it, and tells the listeners once', () => {
  resetAccent();
  const root = fakeRoot();
  const storage = fakeStorage();
  const heard = [];
  const off = subscribeAccent(name => heard.push(name));
  assert.equal(applyAccent('violet', { root, storage }), true);
  assert.equal(root.dataset.accent, 'violet');
  assert.equal(storage.data[ACCENT_KEY], 'violet');
  assert.equal(currentAccent(), 'violet');
  assert.equal(applyAccent('violet', { root, storage }), false, 'the same accent again changes nothing');
  assert.equal(applyAccent('teal', { root, storage }), true);
  assert.equal('accent' in root.dataset, false, 'teal is the default and takes no attribute');
  assert.equal(applyAccent('#00ff00', { root, storage }), false, 'an unknown name is teal, already on screen');
  off();
  assert.deepEqual(heard, ['violet', 'teal']);
});

test('boot paints the cached accent; frames from the core move it; a URL accent stays pinned', () => {
  resetAccent();
  const root = fakeRoot();
  const storage = fakeStorage({ [ACCENT_KEY]: 'lime' });
  bootAccent({ search: '', storage, root });
  assert.equal(root.dataset.accent, 'lime');
  accentFrame({ role: 'app_state', data: { health: { settings: { accent: 'rose' } } } }, { root, storage });
  assert.equal(root.dataset.accent, 'rose');
  assert.equal(storage.data[ACCENT_KEY], 'rose', 'the core\'s word is cached for the next start');
  accentFrame({ role: 'app_delta', data: { today: {} } }, { root, storage });
  assert.equal(root.dataset.accent, 'rose', 'a delta without settings leaves it alone');

  resetAccent();
  const pinnedRoot = fakeRoot();
  const keep = fakeStorage({ [ACCENT_KEY]: 'violet' });
  bootAccent({ search: '?accent=blue', storage: keep, root: pinnedRoot });
  accentFrame({ role: 'app_state', data: { health: { settings: { accent: 'amber' } } } }, { root: pinnedRoot, storage: keep });
  assert.equal(pinnedRoot.dataset.accent, 'blue', '?accent= wins over the document');
  assert.equal(keep.data[ACCENT_KEY], 'violet', 'a pinned design-mode accent is not cached');
  resetAccent();
});

/* ---- design mode round-trips the setting -------------------------------------------------------------------- */

function frames(transport) {
  const seen = [];
  transport.onFrame(f => seen.push(f));
  transport.listen(f => seen.push(f));
  return seen;
}
const settle = () => new Promise(r => setTimeout(r, 260));

test('design mode: setting_set accent changes the document, and an unknown name is refused as the core does', async () => {
  assert.equal(buildFixture('1').state.health.settings.accent, 'teal');
  const t = await fixtureTransport('1');
  const seen = frames(t);
  t.send({ cmd: 'app_do', id: 'a1', action: 'setting_set', key: 'accent', value: 'violet' });
  await settle();
  const done = seen.find(f => f.role === 'app_done' && f.id === 'a1');
  assert.equal(done.ok, true);
  const delta = seen.find(f => f.role === 'app_delta');
  assert.equal(accentFromFrame(delta), 'violet');
  t.send({ cmd: 'app_do', id: 'a2', action: 'setting_set', key: 'accent', value: 'magenta' });
  await settle();
  assert.equal(seen.find(f => f.id === 'a2').ok, false);
});

test('design mode: the setup state carries the accent and the list, and the accent op keeps it', async () => {
  const t = await fixtureTransport('1');
  const seen = frames(t);
  t.send({ cmd: 'setup', op: 'state', id: 's1' });
  await settle();
  const first = seen.find(f => f.id === 's1');
  assert.equal(first.accent, 'teal');
  assert.deepEqual(first.accents, ACCENTS);
  t.send({ cmd: 'setup', op: 'accent', id: 's2', accent: 'lime' });
  t.send({ cmd: 'setup', op: 'accent', id: 's3', accent: '#123456' });
  await settle();
  assert.equal(seen.find(f => f.id === 's2').accent, 'lime');
  assert.ok(seen.find(f => f.id === 's3').error, 'an unknown colour is refused');
  t.send({ cmd: 'setup', op: 'state', id: 's4' });
  t.send({ cmd: 'app_state' });
  await settle();
  assert.equal(seen.find(f => f.id === 's4').accent, 'lime', 'the wizard\'s choice is kept');
  assert.equal(seen.filter(f => f.role === 'app_state').pop().data.health.settings.accent, 'lime', 'and Settings sees it');
});
