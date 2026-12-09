// What the app window works out from the core's document before drawing it.
// Pure functions only (no React, no clock, no socket) so each rule here is
// tested directly in tests/appLogic.test.mjs.
import { isCoreCheck } from './health.js';

/* ---- Needs you ----------------------------------------------------------- */

// `strip.needs_you` rows the window knows how to draw: approvals (Allow once / Deny) and the agent's open
// questions (one button per option). A kind this window does not know yet is left out rather than drawn wrong.
const NEED_KINDS = new Set(['approval', 'question']);
export function needsRows(needs) {
  return (Array.isArray(needs) ? needs : []).filter(n => n && NEED_KINDS.has(n.kind) && n.id);
}

/* ---- Live ---------------------------------------------------------------- */

// "2 running", or with `more` the rows past the shown ones: "2 more running". Every live row (a chat turn,
// a task, a routine's job) is running: the core lists nothing live that is not.
export function liveLabel(count, more = false) {
  const n = Math.max(0, Number(count) || 0);
  if (!n) return '';
  return more ? `${n} more running` : `${n} running`;
}

/* ---- While you were away ------------------------------------------------- */

const LEAD_MARKS = /^[\p{Extended_Pictographic}\u{FE0F}\u{200D}\s]+/u;
const strip = s => String(s || '').replace(/​/g, '').replace(LEAD_MARKS, '').trim();
const AWAY_PREFIX = /^while you were away:\s*/i;

// One away item as it should read: no title that repeats the body, no "Info",
// and a self-note ("Learned: …") filed as kind "learned" whatever it came as.
export function cleanAway(item) {
  let title = strip(item.title).replace(AWAY_PREFIX, '');
  let text = strip(item.text).replace(AWAY_PREFIX, '');
  let kind = item.kind;
  if (/^learned:/i.test(text) || /^learned:/i.test(title)) {
    kind = 'learned';
    text = strip(text.replace(/^learned:\s*/i, ''));
    title = strip(title.replace(/^learned:\s*/i, ''));
  }
  if (/^info$/i.test(title)) title = '';
  const head = title.replace(/…$/, '').trim().toLowerCase();
  if (head && text.toLowerCase().startsWith(head)) title = '';
  if (!text) { text = title; title = ''; }
  return { ...item, kind, title, text };
}

// The kinds the core files away items under (app_state._AWAY_KIND), alarms first.
const AWAY_ORDER = ['alarm', 'task', 'job', 'note'];
const AWAY_WORD = {
  alarm: ['alarm', 'alarms'],
  task: ['task update', 'task updates'],
  job: ['routine report', 'routine reports'],
  note: ['note', 'notes'],
  learned: ['self-note', 'self-notes'],
};

// Away items by kind with counts, alarms first; self-notes are kept apart so
// the strip can hide them behind a toggle. Exact repeats are dropped.
export function summariseAway(items) {
  const seen = new Set();
  const by = new Map();
  for (const raw of [...(items || [])].sort((a, b) => b.at - a.at)) {
    const item = cleanAway(raw);
    const key = `${item.kind}|${item.title}|${item.text}`;
    if (!item.text || seen.has(key)) continue;
    seen.add(key);
    if (!by.has(item.kind)) by.set(item.kind, []);
    by.get(item.kind).push(item);
  }
  const make = kind => {
    const list = by.get(kind) || [];
    const words = AWAY_WORD[kind] || [kind, `${kind}s`];
    return { kind, count: list.length, label: `${list.length} ${list.length === 1 ? words[0] : words[1]}`, items: list, latest: list[0]?.at || 0 };
  };
  const kinds = [...by.keys()].filter(k => k !== 'learned').sort((a, b) => {
    const ia = AWAY_ORDER.indexOf(a);
    const ib = AWAY_ORDER.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
  });
  return { groups: kinds.map(make), learned: make('learned'), total: [...by.values()].reduce((n, l) => n + l.length, 0) };
}

/* ---- Health -------------------------------------------------------------- */

// The doctor's saved run and the core's own checks can both report a name:
// one row per name, down if either says down, with the failing detail (else
// the first). Failing rows first, the agent's own (core, brain) before others.
export function mergeChecks(checks) {
  const by = new Map();
  for (const c of checks || []) {
    if (!c || typeof c !== 'object') continue;
    const name = String(c.name || '');
    const had = by.get(name);
    if (!had) by.set(name, { name, ok: c.ok !== false, detail: String(c.detail || '') });
    else if (c.ok === false && had.ok) by.set(name, { name, ok: false, detail: String(c.detail || had.detail) });
  }
  const list = [...by.values()];
  const down = list.filter(c => !c.ok);
  return [...down.filter(isCoreCheck), ...down.filter(c => !isCoreCheck(c)), ...list.filter(c => c.ok)];
}

/** The rows of `mergeChecks` that are down. */
export const downChecks = merged => (merged || []).filter(c => !c.ok);

/* ---- Today --------------------------------------------------------------- */

export function dayStart(date, fallbackSec) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date || '');
  const d = m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : new Date((fallbackSec || 0) * 1000);
  d.setHours(0, 0, 0, 0);
  return Math.floor(d.getTime() / 1000);
}

// The day as one line: where the events sit, where the reminders fall, where
// now is. The window stretches to hold now and every item, and never shrinks
// under 08:00–22:00, so an empty morning still reads as a day.
export function dayTimeline({ events: allEvents = [], reminders: allReminders = [], now, date }) {
  const start = dayStart(date, now);
  const hourOf = sec => (sec - start) / 3600;
  const clamp = h => Math.max(0, Math.min(24, h));
  // Only what falls on this day is drawn (and only that stretches the window).
  const events = allEvents.filter(e => hourOf(e.end) > 0 && hourOf(e.start) < 24);
  const reminders = allReminders.filter(r => hourOf(r.when) >= 0 && hourOf(r.when) <= 24);
  const points = [hourOf(now), ...events.flatMap(e => [hourOf(e.start), hourOf(e.end)]), ...reminders.map(r => hourOf(r.when))].map(clamp);
  const lo = Math.floor(Math.min(8, ...points));
  const hi = Math.ceil(Math.max(22, ...points));
  const pct = h => ((clamp(h) - lo) / (hi - lo)) * 100;
  const sorted = [...events].sort((a, b) => a.start - b.start);
  const next = sorted.find(e => e.start > now) || null;
  const live = sorted.find(e => e.start <= now && e.end > now) || null;
  const stepH = hi - lo > 12 ? 3 : 2;
  const hours = [];
  for (let h = Math.ceil(lo / stepH) * stepH; h <= hi; h += stepH) hours.push({ h, left: pct(h), label: `${String(h % 24).padStart(2, '0')}:00` });
  const nowH = hourOf(now);
  return {
    lo,
    hi,
    hours,
    now: nowH >= 0 && nowH <= 24 ? pct(nowH) : null,
    blocks: sorted.map(e => ({
      id: e.id,
      title: e.title,
      start: e.start,
      end: e.end,
      left: pct(hourOf(e.start)),
      width: Math.max(0.8, pct(hourOf(e.end)) - pct(hourOf(e.start))),
      past: e.end <= now,
      live: e === live,
      next: e === next,
    })),
    ticks: reminders.map(r => ({ id: r.id, text: r.text, when: r.when, state: r.state, left: pct(hourOf(r.when)) })),
    next,
    live,
    // The open stretch the user is in: until the next event, or the rest of the day.
    free: live ? 0 : next ? next.start - now : 0,
  };
}

// The names over the day's blocks. An hour of the day line is a few dozen pixels, too narrow for a name inside
// its block, so names sit in up to `lanes` rows above the line, each starting at its block (a calm day uses one
// row; the rows above are only drawn when a crowded stretch needs them). A name is drawn whole
// or not at all (the block's tooltip and the list under the line still carry it): a clipped "D…" helps nobody.
// Only a name longer than `max` px is cut, and then most of it still reads.
// The live or next event is placed first, so the one that matters always gets its name.
//   blocks  dayTimeline().blocks;  width  the line's width in px;  measure  title -> its width in px
// A name that would run past the end of the line hangs from its block's end instead of its start.
//   -> [{ id, title, x, lane, w, end }] in px; `end` when the name hangs from the block's end
export function laneLabels(blocks, width, measure, { lanes = 3, gap = 10, max = 200 } = {}) {
  if (!(width > 0) || !Array.isArray(blocks) || !blocks.length) return [];
  const first = blocks.find(b => b.live) || blocks.find(b => b.next);
  const order = first ? [first, ...blocks.filter(b => b !== first)] : [...blocks];
  const taken = Array.from({ length: lanes }, () => []);
  const out = [];
  for (const b of order) {
    const w = Math.ceil(Math.min(max, Number(measure(b.title)) || 0));
    if (!w || w > width) continue;
    const start = (b.left / 100) * width;
    const end = start + w > width;
    const x = end ? Math.max(0, Math.min(width, ((b.left + (b.width || 0)) / 100) * width) - w) : start;
    const lane = taken.findIndex(spans => spans.every(([a, z]) => x + w + gap <= a || x >= z + gap));
    if (lane < 0) continue;
    taken[lane].push([x, x + w]);
    out.push({ id: b.id, title: b.title, x, lane, w, end });
  }
  return out.sort((a, b) => a.x - b.x);
}

// How often a countdown to `target` has to re-render: each second inside the
// last hour, each minute otherwise.
export function countdownStep(target, now) {
  const left = target - now;
  return left > 0 && left < 3600 ? 1 : 60;
}

// today.next: the one line the agent thinks comes next, and why.
export function nextPick(next) {
  const line = String(next?.line || '').trim();
  const why = String(next?.why || '').trim();
  return { line, why, has: !!line };
}

// today.today3: the day's three things, numbered from 1 as the core numbers them (the `today3_done` target).
export function today3Rows(rows) {
  return (Array.isArray(rows) ? rows : [])
    .filter(r => r && String(r.text || '').trim())
    .map((r, i) => ({ n: Number.isInteger(r.n) && r.n > 0 ? r.n : i + 1, text: String(r.text).trim(), done: r.done === true }));
}

/* ---- Matching (palette) -------------------------------------------------- */

// A match of `query` in `text`: the characters in order, scored so a whole
// substring beats scattered letters and a word start beats mid-word. Null when
// the letters are not all there.
export function fuzzy(query, text) {
  const q = String(query || '').toLowerCase().trim();
  const t = String(text || '');
  const low = t.toLowerCase();
  if (!q) return { score: 0, ranges: [] };
  const at = low.indexOf(q);
  if (at >= 0) {
    const wordStart = at === 0 || /[\s@·:/(_-]/.test(low[at - 1]);
    return { score: 1000 - at * 2 + (wordStart ? 200 : 0) - (low.length - q.length) * 0.5, ranges: [[at, at + q.length]] };
  }
  const ranges = [];
  let score = 0;
  let from = 0;
  let last = -2;
  for (const ch of q) {
    if (ch === ' ') continue;
    const i = low.indexOf(ch, from);
    if (i < 0) return null;
    const wordStart = i === 0 || /[\s@·:/(_-]/.test(low[i - 1]);
    score += 10 + (wordStart ? 15 : 0) + (i === last + 1 ? 12 : 0) - Math.min(8, i - from);
    if (i === last + 1 && ranges.length) ranges[ranges.length - 1][1] = i + 1;
    else ranges.push([i, i + 1]);
    last = i;
    from = i + 1;
  }
  // Letters scattered across a long line are a coincidence, not a match.
  if (last - ranges[0][0] + 1 > q.replace(/ /g, '').length * 2.5) return null;
  return { score: score - low.length * 0.2, ranges };
}

// Text cut into plain and matched runs, for <mark>.
export function markParts(text, ranges) {
  const t = String(text || '');
  if (!ranges || ranges.length === 0) return [{ text: t, hit: false }];
  const out = [];
  let pos = 0;
  for (const [a, b] of ranges) {
    if (a > pos) out.push({ text: t.slice(pos, a), hit: false });
    out.push({ text: t.slice(a, b), hit: true });
    pos = b;
  }
  if (pos < t.length) out.push({ text: t.slice(pos), hit: false });
  return out;
}

// Commands ranked for a query: the label counts most, the hint and keywords a
// little. With no query the list is returned as it came.
export function rankCommands(commands, query) {
  const q = String(query || '').trim();
  if (!q) return commands;
  const hits = [];
  for (const c of commands) {
    const onLabel = fuzzy(q, c.label);
    const onRest = fuzzy(q, `${c.hint || ''} ${c.keywords || ''} ${c.group || ''}`);
    if (!onLabel && !onRest) continue;
    const score = Math.max(onLabel ? onLabel.score + 100 : -Infinity, onRest ? onRest.score - 150 : -Infinity);
    if (score < 0) continue;
    hits.push({ ...c, score, ranges: onLabel ? onLabel.ranges : [] });
  }
  return hits.sort((a, b) => b.score - a.score);
}

// "remind me to call Sam", "note the meeting moved": said to the agent as
// typed, named by what it will do.
const VERBS = [
  [/^remind\b/i, 'Remind'],
  [/^(note|remember)\b/i, 'Remember'],
];
export function quickVerb(query) {
  const q = String(query || '').trim();
  for (const [re, label] of VERBS) {
    if (re.test(q) && q.split(/\s+/).length > 1) return { label, text: q };
  }
  return null;
}
