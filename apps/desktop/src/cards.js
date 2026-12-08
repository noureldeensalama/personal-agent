// Cards: the small live dashboards the agent can put inside a reply.
//
// The model writes them in its ordinary reply text as fenced blocks tagged
// `card`, one JSON object per fence:
//
//   ```card
//   {"type":"stats","title":"This week","items":[{"label":"Signups","value":"128"}]}
//   ```
//
// This module is the pure half: finding the fences, parsing them leniently,
// and turning whatever the model wrote into a small, capped, validated spec
// that the components can draw without defending themselves. Nothing here
// touches React, the DOM or storage, so all of it is unit-tested in Node.
//
// The rule throughout is "never crash, never blank": a fence that does not
// parse, or names a type we do not draw, is reported as `null` and the
// renderer falls back to showing it as an ordinary code block.

export const CARD_TYPES = Object.freeze([
  'stats', 'chart', 'table', 'list', 'steps', 'choices',
  'dashboard', 'timeline', 'gauge', 'image',
]);

export const CARD_CAPS = Object.freeze({
  stats: 6,
  trend: 48,
  chartSeries: 4,
  chartLabels: 24,
  tableRows: 30,
  tableCols: 8,
  list: 12,
  // One draft in a list (a message to approve): long enough for a whole message.
  draft: 600,
  steps: 12,
  choices: 5,
  actions: 3,
  widgets: 9,
  timeline: 12,
  // An image card may carry its picture inline (data:), up to this many bytes.
  imageBytes: 300 * 1024,
  // An interactive page (```html): big enough for a real page, small enough to keep in memory.
  html: 400 * 1024,
  // A card is a summary; the only thing allowed to make one large is an
  // inline image (base64 is 4/3 of its bytes).
  source: 420 * 1024,
});

// Every table indexed by model text is a Map: a plain object answers
// "constructor" or "__proto__" with something from Object.prototype.
const table = (entries) => new Map(Object.entries(entries));

const STEP_STATES = new Set(['done', 'doing', 'todo', 'failed']);
const STEP_ALIASES = table({
  complete: 'done', completed: 'done', ok: 'done', success: 'done', finished: 'done',
  running: 'doing', active: 'doing', in_progress: 'doing', 'in-progress': 'doing', working: 'doing', current: 'doing',
  pending: 'todo', queued: 'todo', waiting: 'todo', next: 'todo',
  error: 'failed', fail: 'failed', blocked: 'failed',
});
const TONES = new Set(['up', 'down', 'flat']);

// ── Small coercions ─────────────────────────────────────────────────────

const arr = (value) => (Array.isArray(value) ? value : []);

// Every text value may be a string or a number; anything else is dropped.
export function cardText(value, max = 240) {
  let s = '';
  if (typeof value === 'number') s = Number.isFinite(value) ? String(value) : '';
  else if (typeof value === 'string') s = value.replace(/\s+/g, ' ').trim();
  if (s.length > max) s = `${s.slice(0, max - 1).trimEnd()}…`;
  return s;
}

// The one number parser for model output: chart values, trends, progress.
//
// Accepts a number, or a string a person would write for one: "1,240" (a
// thousands separator), "1,5" or "1.234,5" (a decimal comma), "1e5", "$12k",
// "−8 ms". Anything it cannot read unambiguously is null rather than a guess,
// and so is anything beyond ±1e15: a number that large is a mistake, and it
// would overflow the chart's arithmetic into Infinity and NaN.
export const NUMBER_LIMIT = 1e15;
const SCALE = table({ k: 1e3, K: 1e3, M: 1e6, B: 1e9, bn: 1e9 });

export function toNumber(value) {
  let n = null;
  if (typeof value === 'number') n = value;
  else if (typeof value === 'string') n = parseNumberText(value);
  return n !== null && Number.isFinite(n) && Math.abs(n) <= NUMBER_LIMIT ? n : null;
}

function parseNumberText(raw) {
  let s = raw.trim().replace(/[\u2212\u2012\u2013]/g, '-').replace(/[\s\u00A0\u202F']/g, '');
  // A currency or other symbol in front, a unit or scale behind.
  s = s.replace(/^(US\$|[^\d+\-.,]{1,3})/, '');
  const tail = /^([+-]?[\d.,]*\d(?:[eE][+-]?\d+)?)([A-Za-z%]*)$/.exec(s);
  if (!tail) return null;
  let [, body, suffix] = tail;
  const scale = suffix ? (SCALE.get(suffix) || 1) : 1;
  if (/[eE]/.test(body)) {
    if (!/^[+-]?\d+(\.\d+)?[eE][+-]?\d+$/.test(body)) return null;
    return Number(body) * scale;
  }
  const sign = body[0] === '-' ? -1 : 1;
  body = body.replace(/^[+-]/, '');
  const commas = (body.match(/,/g) || []).length;
  const dots = (body.match(/\./g) || []).length;
  if (commas && dots) {
    // Both: whichever comes last is the decimal mark ("1,234.5", "1.234,5").
    const decimal = body.lastIndexOf(',') > body.lastIndexOf('.') ? ',' : '.';
    const group = decimal === ',' ? '.' : ',';
    const [whole, frac, extra] = body.split(decimal);
    if (extra !== undefined || !new RegExp(`^\\d{1,3}(\\${group}\\d{3})*$`).test(whole)) return null;
    body = `${whole.split(group).join('')}.${frac}`;
  } else if (commas) {
    if (/^\d{1,3}(,\d{3})+$/.test(body)) body = body.replace(/,/g, '');
    else if (commas === 1) body = body.replace(',', '.');
    else return null;
  } else if (dots > 1) {
    if (!/^\d{1,3}(\.\d{3})+$/.test(body)) return null;
    body = body.replace(/\./g, '');
  }
  if (!/^\d*\.?\d+$/.test(body)) return null;
  return sign * Number(body) * scale;
}

const num = toNumber;

// Only real web links: a card is model output, and a `javascript:` or `file:`
// URL in it must never become something a click can follow. Plain http links
// are still shown; the app opens only https ones (uiContext.openExternal) and
// copies any other link instead of opening it.
export const URL_MAX = 2000;

export function safeUrl(value) {
  if (typeof value !== 'string') return '';
  const s = value.trim();
  if (!/^https?:\/\//i.test(s) || s.length > URL_MAX || /[\s\u0000-\u001F\u007F]/.test(s)) return '';
  try {
    const url = new URL(s);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return '';
    return url.href.length <= URL_MAX ? url.href : '';
  } catch {
    return '';
  }
}

// An image card's picture: a web image over https, or an inline data: image of
// at most 300 KB. SVG is fine: inside an <img> its scripts never run.
const DATA_IMAGE = /^data:image\/(png|jpe?g|gif|webp|avif|svg\+xml);base64,([A-Za-z0-9+/]+={0,2})$/i;

export function safeImageUrl(value) {
  if (typeof value !== 'string') return '';
  const s = value.trim();
  if (/^data:/i.test(s)) {
    const m = DATA_IMAGE.exec(s);
    if (!m) return '';
    return Math.floor((m[2].length * 3) / 4) <= CARD_CAPS.imageBytes ? s : '';
  }
  const url = safeUrl(s);
  return url.startsWith('https://') ? url : '';
}

export function urlHost(url) {
  try { return new URL(url).host.replace(/^www\./, ''); } catch { return ''; }
}

// ── Lenient JSON ────────────────────────────────────────────────────────

// Models write JSON the way people do, and smaller models more so: keys
// without quotes ({choices:[...]}), single or curly quotes, a trailing comma
// after the last item, Python's True/None. This rewrites those into JSON in
// one pass that knows where strings are, so a value like "Call, time: 5pm"
// or "They said “hi”" inside a proper string is never touched.
const OPEN_CURLY = new Set(['“', '„', '‟', '″', '‶']);
const CLOSE_CURLY = new Set(['”', '“', '"']);
const OPEN_SINGLE = new Set(["'", '‘', '‚', '‛']);
const CLOSE_SINGLE = new Set(["'", '’', '‘']);
const BARE_WORDS = table({ True: 'true', False: 'false', None: 'null', undefined: 'null' });

function quoted(body) {
  return `"${body.replace(/\\?"/g, '\\"')}"`;
}

export function repairJsonish(input) {
  const src = String(input ?? '');
  const n = src.length;
  let out = '';
  let last = ''; // last significant character written outside a string
  let i = 0;
  while (i < n) {
    const c = src[i];
    if (c === '"') {
      let j = i + 1;
      while (j < n && src[j] !== '"') j += src[j] === '\\' ? 2 : 1;
      out += src.slice(i, j + 1);
      last = '"';
      i = j + 1;
      continue;
    }
    if (OPEN_CURLY.has(c) || OPEN_SINGLE.has(c)) {
      const closers = OPEN_CURLY.has(c) ? CLOSE_CURLY : CLOSE_SINGLE;
      let j = i + 1;
      let body = '';
      while (j < n && !closers.has(src[j])) {
        if (src[j] === '\\' && j + 1 < n) { body += src[j] + src[j + 1]; j += 2; continue; }
        body += src[j];
        j += 1;
      }
      out += quoted(body);
      last = '"';
      i = j + 1;
      continue;
    }
    if (c === '/' && src[i + 1] === '/') {
      while (i < n && src[i] !== '\n') i += 1;
      continue;
    }
    if (c === '/' && src[i + 1] === '*') {
      const end = src.indexOf('*/', i + 2);
      i = end < 0 ? n : end + 2;
      continue;
    }
    if (c === ',') {
      let j = i + 1;
      while (j < n && /\s/.test(src[j])) j += 1;
      if (src[j] === '}' || src[j] === ']') { i += 1; continue; }
    }
    if (/[A-Za-z_$]/.test(c)) {
      let j = i;
      while (j < n && /[\w$-]/.test(src[j])) j += 1;
      const word = src.slice(i, j);
      let k = j;
      while (k < n && /\s/.test(src[k])) k += 1;
      if (src[k] === ':' && (last === '{' || last === ',')) out += `"${word}"`;
      else out += BARE_WORDS.get(word) || word;
      last = 'w';
      i = j;
      continue;
    }
    out += c;
    if (!/\s/.test(c)) last = c;
    i += 1;
  }
  return out;
}

// Strict first, then the repair pass.
export function parseLenientJson(source) {
  const text = String(source ?? '').replace(/^﻿/, '').trim();
  if (!text || text.length > CARD_CAPS.source) return null;
  const attempt = (s) => {
    try { return JSON.parse(s); } catch { return undefined; }
  };
  let value = attempt(text);
  if (value === undefined) value = attempt(repairJsonish(text));
  return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
}

// ── Per-type normalisers ────────────────────────────────────────────────

function inferTone(delta) {
  if (!delta) return '';
  if (/^\s*[+▲↑]/.test(delta)) return 'up';
  if (/^\s*[-−▼↓]/.test(delta)) return 'down';
  return 'flat';
}

function statItem(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const label = cardText(raw.label, 60);
  const value = cardText(raw.value, 40);
  if (!label && !value) return null;
  const delta = cardText(raw.delta, 24);
  const tone = TONES.has(raw.tone) ? raw.tone : inferTone(delta);
  const trend = arr(raw.trend).slice(-CARD_CAPS.trend).map(num).filter((n) => n !== null);
  // `sub` is what the model often calls the hint line.
  const item = { label, value, delta, tone, hint: cardText(raw.hint ?? raw.sub, 80) };
  if (trend.length >= 2) item.trend = trend;
  return item;
}

const BUILDERS = {
  stats(input) {
    const items = arr(input.items).slice(0, 64).map(statItem).filter(Boolean).slice(0, CARD_CAPS.stats);
    return items.length ? { items } : null;
  },

  chart(input) {
    let rawSeries = arr(input.series);
    // A single bare `values` array is the obvious shorthand for one series.
    if (!rawSeries.length && Array.isArray(input.values)) rawSeries = [{ values: input.values }];
    const labelsIn = arr(input.labels).slice(0, CARD_CAPS.chartLabels).map((l) => cardText(l, 24));
    const series = rawSeries.slice(0, CARD_CAPS.chartSeries).map((s, i) => {
      const entry = Array.isArray(s) ? { values: s } : s;
      if (!entry || typeof entry !== 'object') return null;
      const values = arr(entry.values ?? entry.data).slice(0, CARD_CAPS.chartLabels).map(num);
      if (!values.some((v) => v !== null)) return null;
      return { name: cardText(entry.name, 40) || (rawSeries.length > 1 ? `Series ${i + 1}` : ''), values };
    }).filter(Boolean);
    if (!series.length) return null;
    const n = labelsIn.length || Math.max(...series.map((s) => s.values.length));
    if (!n) return null;
    const labels = Array.from({ length: n }, (_, i) => labelsIn[i] || '');
    for (const s of series) s.values = Array.from({ length: n }, (_, i) => (i < s.values.length ? s.values[i] : null));
    let kind = input.kind === 'line' || input.kind === 'bar' ? input.kind : (n > 12 ? 'line' : 'bar');
    if (kind === 'line' && n < 2) kind = 'bar';
    return { kind, labels, series, unit: cardText(input.unit, 16) };
  },

  table(input) {
    const columnsIn = arr(input.columns).slice(0, CARD_CAPS.tableCols).map((c) => cardText(c, 40));
    const allRows = arr(input.rows);
    const rowsIn = allRows.slice(0, CARD_CAPS.tableRows).map((r) => {
      if (Array.isArray(r)) return r;
      // Rows written as objects keyed by column name are a common slip.
      if (r && typeof r === 'object' && columnsIn.length) return columnsIn.map((c) => r[c]);
      return null;
    }).filter(Boolean);
    const width = columnsIn.length || Math.min(CARD_CAPS.tableCols, rowsIn.reduce((w, r) => Math.max(w, r.length), 0));
    if (!width) return null;
    const rows = rowsIn.map((r) => Array.from({ length: width }, (_, i) => cardText(r[i], 120)));
    if (!rows.length && !columnsIn.some(Boolean)) return null;
    const columns = Array.from({ length: width }, (_, i) => columnsIn[i] || '');
    const numeric = columns.map((_, c) => rows.some((row) => row[c] !== '')
      && rows.every((row) => row[c] === '' || parseNumberish(row[c]) !== null));
    const declared = toNumber(input.more);
    const more = Math.max(0, allRows.length - CARD_CAPS.tableRows)
      || (declared !== null && declared > 0 && declared < 1e9 ? Math.floor(declared) : 0);
    const table = { columns, rows, numeric };
    if (more) table.more = more;
    return table;
  },

  list(input) {
    const items = arr(input.items).slice(0, 64).map((it) => {
      if (typeof it === 'string' || typeof it === 'number') {
        const title = cardText(it, 120);
        return title ? { title, sub: '', meta: '', url: '' } : null;
      }
      if (!it || typeof it !== 'object') return null;
      const title = cardText(it.title ?? it.label ?? it.name, 120);
      if (!title) return null;
      const row = { title, sub: cardText(it.sub ?? it.subtitle, 160), meta: cardText(it.meta, 32), url: safeUrl(it.url) };
      // A draft: the title is where it goes ("Alex, by email"), the body is the
      // text that would be sent. Only present when given, so a plain list is unchanged.
      const body = cardText(it.body ?? it.draft, CARD_CAPS.draft);
      if (body) row.body = body;
      return row;
    }).filter(Boolean).slice(0, CARD_CAPS.list);
    return items.length ? { items } : null;
  },

  steps(input) {
    const items = arr(input.items ?? input.steps).slice(0, 64).map((it) => {
      if (typeof it === 'string' || typeof it === 'number') {
        const text = cardText(it, 140);
        return text ? { text, state: 'todo' } : null;
      }
      if (!it || typeof it !== 'object') return null;
      const text = cardText(it.text ?? it.title ?? it.label, 140);
      if (!text) return null;
      const raw = typeof it.state === 'string' ? it.state.trim().toLowerCase() : '';
      const state = STEP_STATES.has(raw) ? raw : (STEP_ALIASES.get(raw) || 'todo');
      return { text, state };
    }).filter(Boolean).slice(0, CARD_CAPS.steps);
    return items.length ? { items } : null;
  },

  // Each choice shows `label` and sends `say` -- the two differ when the
  // model wants a short button ("Go") to send a precise instruction.
  choices(input) {
    const seen = new Set();
    const items = [];
    for (const it of arr(input.items ?? input.choices ?? input.options).slice(0, 32)) {
      let label = '';
      let say = '';
      if (typeof it === 'string' || typeof it === 'number') label = cardText(it, 60);
      else if (it && typeof it === 'object' && !Array.isArray(it)) {
        label = cardText(it.label ?? it.text ?? it.title ?? it.say, 60);
        say = cardText(it.say ?? it.send ?? it.value, 500);
      }
      const key = label.toLowerCase();
      if (!label || seen.has(key)) continue;
      seen.add(key);
      items.push({ label, say: say || label });
      if (items.length >= CARD_CAPS.choices) break;
    }
    return items.length ? { items } : null;
  },

  // Several cards laid out as one view. A widget can be any card but a
  // dashboard; `span` (1-3) is how many of the dashboard grid's three columns it takes.
  dashboard(input) {
    const widgets = [];
    for (const raw of arr(input.widgets ?? input.cards).slice(0, 32)) {
      if (!isObj(raw)) continue;
      const given = typeof raw.type === 'string' ? raw.type.trim().toLowerCase() : '';
      if (given === 'dashboard' || Array.isArray(raw.widgets)) continue;
      const spec = normalizeCard(raw);
      if (!spec || spec.type === 'dashboard') continue;
      const span = toNumber(raw.span);
      widgets.push({ ...spec, span: span === 2 || span === 3 ? span : 1 });
      if (widgets.length >= CARD_CAPS.widgets) break;
    }
    return widgets.length ? { subtitle: cardText(input.subtitle, 160), widgets } : null;
  },

  timeline(input) {
    const items = arr(input.items ?? input.events).slice(0, 64).map((it) => {
      if (typeof it === 'string' || typeof it === 'number') {
        const title = cardText(it, 120);
        return title ? { time: '', title, sub: '', state: 'next' } : null;
      }
      if (!isObj(it)) return null;
      const title = cardText(it.title ?? it.text ?? it.label, 120);
      if (!title) return null;
      const raw = typeof it.state === 'string' ? it.state.trim().toLowerCase() : '';
      return {
        time: cardText(it.time ?? it.at ?? it.when, 24),
        title,
        sub: cardText(it.sub ?? it.detail, 160),
        state: TIMELINE_STATES.has(raw) ? raw : (TIMELINE_ALIASES.get(raw) || 'next'),
      };
    }).filter(Boolean).slice(0, CARD_CAPS.timeline);
    return items.length ? { items } : null;
  },

  // One number against a maximum, as a ring.
  gauge(input) {
    const value = toNumber(input.value);
    if (value === null) return null;
    const max = toNumber(input.max);
    const raw = typeof input.tone === 'string' ? input.tone.trim().toLowerCase() : '';
    return {
      value,
      max: max !== null && max > 0 ? max : 100,
      label: cardText(input.label, 60),
      unit: cardText(input.unit, 12),
      tone: GAUGE_TONES.has(raw) ? raw : (GAUGE_ALIASES.get(raw) || 'neutral'),
    };
  },

  image(input) {
    const url = safeImageUrl(input.url ?? input.src);
    if (!url) return null;
    return { url, caption: cardText(input.caption, 200), alt: cardText(input.alt, 200) };
  },
};

const TIMELINE_STATES = new Set(['done', 'now', 'next']);
const TIMELINE_ALIASES = table({
  past: 'done', complete: 'done', completed: 'done', finished: 'done',
  current: 'now', active: 'now', doing: 'now', live: 'now', ongoing: 'now',
  upcoming: 'next', future: 'next', todo: 'next', later: 'next', planned: 'next',
});
const GAUGE_TONES = new Set(['good', 'warn', 'bad', 'neutral']);
const GAUGE_ALIASES = table({
  up: 'good', ok: 'good', green: 'good', healthy: 'good',
  warning: 'warn', amber: 'warn', caution: 'warn',
  down: 'bad', red: 'bad', critical: 'bad', danger: 'bad',
});

function normalizeActions(raw) {
  return arr(raw).slice(0, 16).map((a) => {
    if (!a || typeof a !== 'object') return null;
    const label = cardText(a.label, 28);
    if (!label) return null;
    return { label, say: cardText(a.say, 500) || label };
  }).filter(Boolean).slice(0, CARD_CAPS.actions);
}

// Type names the model reaches for instead of ours.
const TYPE_ALIASES = table({
  stat: 'stats', kpi: 'stats', kpis: 'stats', metric: 'stats', metrics: 'stats',
  graph: 'chart', bar: 'chart', line: 'chart',
  grid: 'table',
  links: 'list',
  checklist: 'steps', progress: 'steps', plan: 'steps',
  choice: 'choices', options: 'choices', buttons: 'choices',
  dash: 'dashboard', overview: 'dashboard',
  agenda: 'timeline', schedule: 'timeline',
  meter: 'gauge', ring: 'gauge', progress_ring: 'gauge',
  picture: 'image', photo: 'image',
});

const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v);

// No `type`: work it out from the shape, in order of how unambiguous the
// shape is. Returns '' when nothing fits.
export function inferCardType(input) {
  if (!isObj(input)) return '';
  if (Array.isArray(input.widgets)) return 'dashboard';
  if (Array.isArray(input.choices) || Array.isArray(input.options)) return 'choices';
  if (Array.isArray(input.series) || Array.isArray(input.labels)) return 'chart';
  if (Array.isArray(input.values) && input.values.some((v) => typeof v === 'number')) return 'chart';
  if (Array.isArray(input.rows) && (Array.isArray(input.columns) || input.rows.some(Array.isArray))) return 'table';
  if (Array.isArray(input.steps)) return 'steps';
  if ('value' in input && ('max' in input || 'unit' in input) && toNumber(input.value) !== null) return 'gauge';
  if (typeof input.url === 'string' && /^(https:|data:image\/)/i.test(input.url.trim()) && !Array.isArray(input.items)) return 'image';
  const items = arr(input.items);
  if (!items.length) return '';
  const objs = items.filter(isObj);
  if (objs.length) {
    if (objs.some((o) => 'time' in o)) return 'timeline';
    if (objs.some((o) => 'label' in o && 'value' in o)) return 'stats';
    if (objs.some((o) => typeof o.state === 'string')) return 'steps';
    if (objs.some((o) => 'title' in o)) return 'list';
    if (objs.some((o) => 'say' in o || 'label' in o || 'text' in o)) return 'choices';
    return '';
  }
  return items.every((it) => typeof it === 'string') ? 'choices' : '';
}

// A table as the components draw it: square rows of words and a `numeric`
// flag per column. One normalizeCard built comes back as it is; one that
// reached a component some other way goes through the same builder, once.
// Reading `numeric` defensively is not enough on its own: a row
// that is not an array threw on `row.map` (and Copy on `row.join`), and a
// ragged row drew cells under no column. Nothing to draw: an empty table.
const rebuiltTables = new WeakMap();

export function drawableTable(spec) {
  if (!isObj(spec) || spec.type !== 'table') return spec;
  const width = Array.isArray(spec.columns) ? spec.columns.length : 0;
  const built = width > 0 && Array.isArray(spec.numeric) && spec.numeric.length === width
    && Array.isArray(spec.rows) && spec.rows.every((r) => Array.isArray(r) && r.length === width
      && r.every((cell) => typeof cell === 'string'));
  if (built) return spec;
  if (rebuiltTables.has(spec)) return rebuiltTables.get(spec);
  const table = { ...spec, more: 0, ...(BUILDERS.table(spec) || { columns: [], rows: [], numeric: [] }) };
  if (!table.more) delete table.more;
  rebuiltTables.set(spec, table);
  return table;
}

// Whatever the model wrote, reduced to exactly the fields the components
// draw. Returns null for anything that is not a card we know how to show.
// An explicit type we do not know stays unknown (it renders as code); only a
// missing type is inferred.
export function normalizeCard(input) {
  if (!isObj(input)) return null;
  const given = typeof input.type === 'string' ? input.type.trim().toLowerCase() : '';
  const type = given ? (TYPE_ALIASES.get(given) || given) : inferCardType(input);
  if (!CARD_TYPES.includes(type)) return null;
  let source = input;
  if (type === 'chart' && !input.kind && (given === 'bar' || given === 'line')) source = { ...input, kind: given };
  const body = BUILDERS[type](source);
  if (!body) return null;
  const card = { type, title: cardText(input.title, 120), ...body };
  const actions = normalizeActions(input.actions);
  if (actions.length) card.actions = actions;
  return card;
}

// ── Fences ──────────────────────────────────────────────────────────────

// Fences pair in order, non-greedily: a ``` closes the nearest open one.
export const FENCE_SPLIT = /(```[\s\S]*?```)/g;

export function fenceInfo(part) {
  const s = String(part || '');
  const match = /^```([A-Za-z0-9_+-]*)/.exec(s);
  const lang = match ? match[1].toLowerCase() : '';
  // The body starts after the tag, on the same line or the next one.
  let body = s.slice(3, s.endsWith('```') && s.length >= 6 ? -3 : undefined);
  body = body.slice(match ? match[1].length : 0).replace(/^[ \t]*\n?/, '');
  return { lang, body };
}

const parseCache = new Map();
const PARSE_CACHE_LIMIT = 64;

const stats = { parse: 0, scans: 0 };
export function cardCacheStats() {
  return { parseCache: parseCache.size, parses: stats.parse, scans: stats.scans };
}

// Parsing is cached on the source text: a streamed reply is re-rendered many
// times a second, and a stable spec object is what lets a card skip
// re-rendering while the text after it keeps arriving. Oversized sources are
// refused before they can take a cache slot.
// The cache holds at most 64 sources and 1 MB of them; a source larger than
// 128 KB (an inline image) is parsed each time rather than pinned in memory.
const PARSE_CACHE_CHARS = 1024 * 1024;
const PARSE_CACHE_ENTRY = 128 * 1024;
let parseCacheChars = 0;

export function parseCardSource(body) {
  const key = String(body ?? '');
  if (key.length > CARD_CAPS.source) return null;
  if (parseCache.has(key)) return parseCache.get(key);
  stats.parse += 1;
  const spec = normalizeCard(parseLenientJson(key));
  if (key.length <= PARSE_CACHE_ENTRY) {
    while (parseCache.size && (parseCache.size >= PARSE_CACHE_LIMIT || parseCacheChars + key.length > PARSE_CACHE_CHARS)) {
      const oldest = parseCache.keys().next().value;
      parseCacheChars -= oldest.length;
      parseCache.delete(oldest);
    }
    parseCache.set(key, spec);
    parseCacheChars += key.length;
  }
  return spec;
}

// ── Interactive views (```html) ─────────────────────────────────────────

// A page's name: its <title>, else its first heading, else a plain label.
const ENTITIES = table({ amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'", apos: "'", nbsp: ' ' });
function textOf(fragment) {
  return fragment
    .replace(/<[^>]*>/g, ' ')
    .replace(/&(#?\w+);/g, (m, name) => ENTITIES.get(name.toLowerCase()) ?? m);
}

// Only the first 16 KB is read, with plain indexOf scans: a page's name is
// near its top, and a regex over 400 KB of unclosed headings is quadratic.
const TITLE_SCAN = 16 * 1024;

function firstElement(src, lower, tag) {
  const open = `<${tag}`;
  for (let at = lower.indexOf(open); at !== -1; at = lower.indexOf(open, at + open.length)) {
    const next = lower.charAt(at + open.length);
    if (next !== '>' && next !== ' ' && next !== '\t' && next !== '\n' && next !== '\r') continue;
    const start = lower.indexOf('>', at);
    if (start === -1) return null;
    const end = lower.indexOf(`</${tag}`, start + 1);
    return end === -1 ? null : { at, text: src.slice(start + 1, end) };
  }
  return null;
}

export function htmlTitle(html) {
  const src = String(html || '').slice(0, TITLE_SCAN);
  const lower = src.toLowerCase();
  let found = firstElement(src, lower, 'title');
  if (!found) {
    for (const tag of ['h1', 'h2', 'h3']) {
      const hit = firstElement(src, lower, tag);
      if (hit && (!found || hit.at < found.at)) found = hit;
    }
  }
  return cardText(textOf(found ? found.text : ''), 80) || 'Interactive view';
}

// The view a page becomes: `{type: 'html', title, html}`. Not a card the model
// writes as JSON -- it comes from an ```html (or ```artifact) fence -- but it
// travels through the same places a card does: the transcript and the stage.
export function normalizeHtmlView(input) {
  if (!isObj(input) || input.type !== 'html' || typeof input.html !== 'string') return null;
  const html = input.html.trim();
  if (!html || html.length > CARD_CAPS.html) return null;
  return { type: 'html', title: cardText(input.title, 80) || htmlTitle(html), html };
}

// Remembered by content: a page is re-read on every render of its message
// (and by Copy), and it does not change.
const viewSpecCache = new Map();
const VIEW_SPEC_CACHE = 32;

function contentKey(text) {
  let a = 0x811c9dc5;
  let b = 0x01000193;
  for (let i = 0; i < text.length; i += 1) {
    const c = text.charCodeAt(i);
    a = Math.imul(a ^ c, 0x01000193) >>> 0;
    b = Math.imul(b ^ c, 0x5bd1e995) >>> 0;
  }
  return `${text.length}:${a.toString(36)}:${b.toString(36)}`;
}

export function htmlViewSpec(source) {
  const html = String(source || '');
  const key = contentKey(html);
  if (viewSpecCache.has(key)) return viewSpecCache.get(key);
  const spec = normalizeHtmlView({ type: 'html', title: '', html });
  if (viewSpecCache.size >= VIEW_SPEC_CACHE) viewSpecCache.delete(viewSpecCache.keys().next().value);
  viewSpecCache.set(key, spec);
  return spec;
}

// Anything a card slot may hold: a card, or an interactive view.
export function normalizeViewSpec(input) {
  return isObj(input) && input.type === 'html' ? normalizeHtmlView(input) : normalizeCard(input);
}

// A `card` fence that has opened but not closed yet, at the end of a reply
// that is still streaming. `kind` is 'card' once the tag is readable, and
// 'maybe' while the fence is so new its tag could still become `card`.
export function openCardFence(text) {
  const s = String(text || '');
  let count = 0;
  let last = -1;
  let at = s.indexOf('```');
  while (at !== -1) {
    count += 1;
    last = at;
    at = s.indexOf('```', at + 3);
  }
  if (count % 2 === 0) return null;
  const rest = s.slice(last);
  if (/^```(card|html|artifact)\b/i.test(rest)) return { index: last, kind: 'card' };
  const partial = /^```([A-Za-z]*)$/.exec(rest);
  if (partial && VIEW_FENCES.some((tag) => tag.startsWith(partial[1].toLowerCase()))) return { index: last, kind: 'maybe' };
  return null;
}
const VIEW_FENCES = ['card', 'html', 'artifact'];

// ── Bare JSON ───────────────────────────────────────────────────────────

// A model sometimes forgets the fence and writes the object as its
// own paragraph. A paragraph that is nothing but one object that parses into
// a card shape is drawn as that card; anything else stays text.
const PARA_SPLIT = /(\n[ \t]*\n)/;
const CARD_KEYS = ['type', 'choices', 'options', 'items', 'series', 'labels', 'columns', 'rows', 'kind', 'steps'];
const CARD_START = new RegExp(`^\\{\\s*["'“‘]?(${CARD_KEYS.join('|')})["'”’]?\\s*:`);

function bareCard(paragraph) {
  const t = paragraph.trim();
  if (t.length < 2 || t[0] !== '{' || t[t.length - 1] !== '}') return null;
  return parseCardSource(t);
}

// Open brackets left at the end of `s`, counting only outside strings.
function openDepth(s) {
  let depth = 0;
  let quote = '';
  for (let i = 0; i < s.length; i += 1) {
    const c = s[i];
    if (quote) {
      if (c === '\\') i += 1;
      else if (c === quote) quote = '';
      continue;
    }
    if (c === '"' || c === "'") quote = c;
    else if (c === '{' || c === '[') depth += 1;
    else if (c === '}' || c === ']') depth -= 1;
  }
  return quote ? Math.max(1, depth) : depth;
}

// While streaming: a trailing paragraph that is the start of a bare card
// object. 'card' once it reads like one ({"type": / {choices: ...) and is
// still open; 'maybe' while it is too short to tell ("{", '{"ty').
export function openBareObject(text) {
  const s = String(text || '');
  if ((s.match(/```/g) || []).length % 2) return null;
  const re = /\n[ \t]*\n/g;
  let start = 0;
  for (let m = re.exec(s); m; m = re.exec(s)) start = m.index + m[0].length;
  const para = s.slice(start);
  const body = para.trimStart();
  if (!body.startsWith('{')) return null;
  const index = start + (para.length - body.length);
  const partial = /^\{\s*["'“‘]?([A-Za-z_]*)$/.exec(body);
  if (partial) {
    const word = partial[1].toLowerCase();
    return CARD_KEYS.some((k) => k.startsWith(word)) ? { index, kind: 'maybe' } : null;
  }
  if (!CARD_START.test(body)) return null;
  return openDepth(body) > 0 ? { index, kind: 'card' } : null;
}

// ── Segments ────────────────────────────────────────────────────────────

// A reply split into what to draw: text, code, cards, and (while streaming)
// a card still being written. Everything that needs to know where the cards
// are -- the transcript, the stage's caption, Copy -- reads
// this, so they always agree.
//
//   { kind: 'text', text } | { kind: 'code', text } | { kind: 'card', spec }
//   | { kind: 'pending', state: 'card' | 'maybe' }
export function cardSegments(text, { streaming = false, cards = true } = {}) {
  let s = String(text ?? '');
  let pending = '';
  stats.scans += 1;
  if (streaming && cards) {
    const open = openCardFence(s) || openBareObject(s);
    if (open) {
      s = s.slice(0, open.index);
      pending = open.kind;
    }
  }
  const out = [];
  const pushText = (t) => {
    if (!t) return;
    const last = out[out.length - 1];
    if (last && last.kind === 'text') last.text += t;
    else out.push({ kind: 'text', text: t });
  };
  for (const part of s.split(FENCE_SPLIT)) {
    if (!part) continue;
    if (part.startsWith('```')) {
      const closed = part.length >= 6 && part.endsWith('```');
      const { lang, body } = fenceInfo(part);
      if (cards && closed && (lang === 'card' || lang === 'json' || lang === 'json5')) {
        const spec = parseCardSource(body);
        if (spec) { out.push({ kind: 'card', spec }); continue; }
      }
      if (cards && closed && (lang === 'html' || lang === 'artifact')) {
        const spec = htmlViewSpec(body);
        if (spec) { out.push({ kind: 'card', spec }); continue; }
      }
      out.push({ kind: 'code', text: part });
      continue;
    }
    if (!cards || !part.includes('{')) { pushText(part); continue; }
    for (const piece of part.split(PARA_SPLIT)) {
      const spec = piece.includes('{') ? bareCard(piece) : null;
      if (spec) out.push({ kind: 'card', spec });
      else pushText(piece);
    }
  }
  if (pending) out.push({ kind: 'pending', state: pending });
  return out;
}

// Cheap enough to call per render: most replies have neither a fence nor a brace.
export function mayHaveCards(text) {
  const s = String(text || '');
  return s.indexOf('```') !== -1 || s.indexOf('{') !== -1;
}

// The streaming scan, without rescanning on every token.
//
// A streamed reply grows at its end twenty times a second. Where the cards
// are can only change when the new text brings a backtick or a brace (a
// fence, an object opening or closing), or while a fence or object is so new
// that its first word decides what it is ('maybe'). Otherwise the previous
// segments still hold, with the new words added to the trailing text. One
// stream is remembered at a time; anything else falls back to a full scan.
let lastStream = null;

export function streamingSegments(text) {
  const s = String(text ?? '');
  const prev = lastStream;
  if (prev && s.length >= prev.text.length && s.startsWith(prev.text)) {
    const delta = s.slice(prev.text.length);
    const tail = prev.segs[prev.segs.length - 1];
    const settled = !tail || tail.kind !== 'pending' || tail.state === 'card';
    if (settled && !/[`{}]/.test(delta)) {
      if (!delta) return prev.segs;
      let segs = prev.segs;
      if (!tail || tail.kind === 'card' || tail.kind === 'code') segs = [...segs, { kind: 'text', text: delta }];
      else if (tail.kind === 'text') segs = [...segs.slice(0, -1), { kind: 'text', text: tail.text + delta }];
      // An open card ('pending') swallows the new text: it is part of the card.
      lastStream = { text: s, segs };
      return segs;
    }
  }
  // No fence and no brace anywhere: nothing to scan for.
  const segs = mayHaveCards(s) ? cardSegments(s, { streaming: true }) : (s ? [{ kind: 'text', text: s }] : []);
  lastStream = { text: s, segs };
  return segs;
}

// Every card a reply carries, in order.
export function extractCards(text, opts) {
  if (!mayHaveCards(text)) return [];
  return cardSegments(text, opts).filter((seg) => seg.kind === 'card').map((seg) => seg.spec);
}

// The reply without its cards: what a one-line surface (the stage's caption)
// should read. A half-written card is cut too, streaming or not:
// a glance surface never shows raw card JSON.
export function stripCardFences(text, { streaming = true } = {}) {
  const s = String(text || '');
  if (!mayHaveCards(s)) return s.trim();
  return cardSegments(s, { streaming })
    .filter((seg) => seg.kind === 'text' || seg.kind === 'code')
    .map((seg) => seg.text)
    .join('')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

// ── Plain text (Copy) ───────────────────────────────────────────────────

const STEP_MARK = table({ done: '[x]', doing: '[~]', todo: '[ ]', failed: '[!]' });

export function cardPlainText(spec) {
  if (!spec) return '';
  const lines = [];
  if (spec.title) lines.push(spec.title);
  if (spec.type === 'stats') {
    for (const it of spec.items) {
      const head = [it.label, it.value].filter(Boolean).join(': ');
      lines.push(`${head}${it.delta ? ` (${it.delta})` : ''}${it.hint ? ` — ${it.hint}` : ''}`);
    }
  } else if (spec.type === 'chart') {
    const unit = spec.unit ? ` ${spec.unit}` : '';
    for (const s of spec.series) {
      const values = spec.labels.map((label, i) => `${label || i + 1}: ${s.values[i] ?? '–'}`).join(', ');
      lines.push(`${s.name ? `${s.name} — ` : ''}${values}${unit}`);
    }
  } else if (spec.type === 'table') {
    const t = drawableTable(spec);
    if (t.columns.some(Boolean)) lines.push(t.columns.join(' | '));
    for (const row of t.rows) lines.push(row.join(' | '));
    if (t.more) lines.push(`(+${t.more} more)`);
  } else if (spec.type === 'list') {
    for (const it of spec.items) {
      const extra = [it.sub, it.meta].filter(Boolean).join(' · ');
      lines.push(`- ${it.title}${extra ? ` — ${extra}` : ''}${it.url ? ` ${it.url}` : ''}`);
      if (it.body) lines.push(`  ${it.body}`);
    }
  } else if (spec.type === 'steps') {
    for (const it of spec.items) lines.push(`${STEP_MARK.get(it.state) || '[ ]'} ${it.text}`);
  } else if (spec.type === 'choices') {
    lines.push(`Options: ${spec.items.map((c) => c.label).join(' / ')}`);
  } else if (spec.type === 'dashboard') {
    if (spec.subtitle) lines.push(spec.subtitle);
    for (const w of spec.widgets) lines.push('', cardPlainText(w) || `(${w.type})`);
  } else if (spec.type === 'timeline') {
    for (const it of spec.items) {
      const mark = it.state === 'now' ? ' (now)' : it.state === 'done' ? ' (done)' : '';
      lines.push(`${it.time ? `${it.time} — ` : ''}${it.title}${it.sub ? ` · ${it.sub}` : ''}${mark}`);
    }
  } else if (spec.type === 'gauge') {
    const unit = spec.unit ? ` ${spec.unit}` : '';
    lines.push(`${spec.label ? `${spec.label}: ` : ''}${spec.value}${unit} of ${spec.max}${unit}`);
  } else if (spec.type === 'image') {
    lines.push(spec.caption || spec.alt || 'Image');
    if (spec.url.startsWith('https://')) lines.push(spec.url);
  } else if (spec.type === 'html') {
    lines.push('(interactive view)');
  }
  return lines.join('\n');
}

// A whole reply as text, with each card written out instead of its JSON.
export function replyPlainText(text) {
  const s = String(text || '');
  if (!mayHaveCards(s)) return s;
  return cardSegments(s).map((seg) => (seg.kind === 'card' ? cardPlainText(seg.spec) : seg.text || '')).join('');
}

// A stable identity for a card: the same view pinned twice is one pin.
export function cardId(spec) {
  const text = JSON.stringify(spec || null);
  let hash = 0x811c9dc5;
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return `c${hash.toString(36)}`;
}

// ── Numbers ─────────────────────────────────────────────────────────────

// "$1,240", "12.5%", "+3", "−8 ms": a number with a short non-numeric prefix
// and suffix, which is what lets a stat tile count up to its value and still
// land on exactly the text the model wrote.
// The prefix is a symbol ("$", "~", "≈") or "US$", never a word: "Oct 6" is a
// date, not a number to right-align or count up to.
const NUMBERISH = /^(US\$|[^\dA-Za-z\s+\-−.]{0,3}?)([+\-−]?)(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?([^\d]{0,12})$/;

export function parseNumberish(value) {
  const s = typeof value === 'number' ? String(value) : String(value ?? '').trim();
  const m = NUMBERISH.exec(s);
  if (!m) return null;
  const [, prefix, sign, int, frac = '', suffix] = m;
  const magnitude = Number(`${int.replace(/,/g, '')}${frac ? `.${frac}` : ''}`);
  if (!Number.isFinite(magnitude) || magnitude > NUMBER_LIMIT) return null;
  return {
    prefix, sign, suffix,
    value: sign === '-' || sign === '−' ? -magnitude : magnitude,
    decimals: frac.length,
    grouped: int.includes(','),
  };
}

export function formatNumberish(parsed, n) {
  if (!parsed) return '';
  const fixed = Math.abs(Number(n) || 0).toFixed(parsed.decimals);
  let [whole, frac] = fixed.split('.');
  if (parsed.grouped) whole = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return `${parsed.prefix}${parsed.sign}${whole}${frac ? `.${frac}` : ''}${parsed.suffix}`;
}

export function compactNumber(n) {
  const v = Number(n);
  if (!Number.isFinite(v)) return '';
  const abs = Math.abs(v);
  const trim = (x, d) => String(Number(x.toFixed(d)));
  if (abs >= 1e9) return `${trim(v / 1e9, 1)}B`;
  if (abs >= 1e6) return `${trim(v / 1e6, 1)}M`;
  if (abs >= 1e4) return `${trim(v / 1e3, 0)}K`;
  if (abs >= 1e3) return `${trim(v / 1e3, 1)}K`;
  if (abs >= 100) return trim(v, 0);
  if (abs >= 1) return trim(v, 1);
  return trim(v, 2);
}

const CURRENCY = new Set(['$', '€', '£', '¥', '₹', 'US$']);

export function formatValue(n, unit = '') {
  if (n === null || n === undefined || !Number.isFinite(Number(n))) return '–';
  const body = compactNumber(n);
  if (!unit) return body;
  if (CURRENCY.has(unit)) return body.startsWith('-') ? `-${unit}${body.slice(1)}` : `${unit}${body}`;
  if (unit === '%') return `${body}%`;
  return `${body} ${unit}`;
}

function niceStep(raw) {
  if (!(raw > 0)) return 1;
  const exp = 10 ** Math.floor(Math.log10(raw));
  const f = raw / exp;
  const nice = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10;
  return nice * exp;
}

// The y range for a chart: bars always include zero, lines hug their data
// but never dip below zero when every value is positive. Rounded outward to
// clean steps so the axis labels are numbers a person would write.
export function chartDomain(series, kind = 'bar') {
  let lo = Infinity;
  let hi = -Infinity;
  for (const s of arr(series)) {
    for (const v of arr(s && s.values)) {
      if (v === null || !Number.isFinite(v)) continue;
      if (v < lo) lo = v;
      if (v > hi) hi = v;
    }
  }
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return { lo: 0, hi: 1 };
  const allPositive = lo >= 0;
  if (kind === 'bar') {
    lo = Math.min(0, lo);
    hi = Math.max(0, hi);
  }
  if (lo === hi) {
    const pad = Math.abs(lo) * 0.1 || 1;
    lo -= pad;
    hi += pad;
  } else if (kind === 'line') {
    const pad = (hi - lo) * 0.08;
    lo -= pad;
    hi += pad;
  }
  if (allPositive && lo < 0) lo = 0;
  const step = niceStep((hi - lo) / 4);
  lo = Math.floor(lo / step + 1e-9) * step;
  hi = Math.ceil(hi / step - 1e-9) * step;
  if (lo === hi) hi = lo + step;
  // Whatever went in, a chart only ever gets a finite, non-empty range.
  if (!Number.isFinite(lo) || !Number.isFinite(hi) || !(hi > lo)) return { lo: 0, hi: 1 };
  return { lo, hi };
}
