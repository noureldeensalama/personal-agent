// What the Life view works out from the core's `life` key: which life features are on, tonight's sleep
// window, the newest wins and ideas, and today's wins. Pure, like logic.js, and tested the same way
// (tests/lifeLogic.test.mjs). Every list may be empty, and nothing here invents a value the core lacks.
//
//   life = {
//     today:    {date, sleep: {bedtime, wake, asleep} | {}, wins: [win]},
//     features: [{id, name, about, on, values}],
//     wins:     [{date, kind, what, source}]      newest first
//     ideas:    [{date, source, text}]            newest first
//     days, week, patterns                        the day log; empty until the core keeps one
//   }
import { hhmm } from './format.js';

const str = v => (typeof v === 'string' ? v : v === null || v === undefined ? '' : String(v));
const MONTH = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** "2026-03-12" -> "12 Mar"; the raw text when it is not a date. */
export function shortDay(date) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(str(date));
  return m ? `${Number(m[3])} ${MONTH[Number(m[2]) - 1]}` : str(date);
}

// How each feature's settings read: "bedtime 23:30, wake 07:30", "warns 3 days ahead". A value the
// view does not know is shown as key and value.
const VALUE_WORDS = {
  bedtime: v => `bedtime ${v}`,
  wake: v => `wake ${v}`,
  warn_days: v => `warns ${v} ${Number(v) === 1 ? 'day' : 'days'} ahead`,
  every_h: v => `every ${v} h at the desk`,
  focus: v => (Array.isArray(v) && v.length === 2 ? `focus ${v[0]} to ${v[1]}` : ''),
};

export function valuesText(values) {
  if (!values || typeof values !== 'object') return '';
  return Object.entries(values)
    .map(([key, v]) => (VALUE_WORDS[key] ? VALUE_WORDS[key](v) : `${key.replace(/_/g, ' ')} ${str(v)}`))
    .filter(Boolean)
    .join(', ');
}

/** The features as rows: [{id, name, about, on, values}], in the core's order; a row with no id is dropped. */
export function featureRows(life) {
  const list = Array.isArray(life?.features) ? life.features : [];
  return list
    .filter(f => f && f.id)
    .map(f => ({
      id: str(f.id),
      name: str(f.name) || str(f.id),
      about: str(f.about),
      on: f.on === true,
      values: valuesText(f.values),
    }));
}

/** "3 of 7 on". */
export function featuresLine(rows) {
  if (!rows.length) return '';
  return `${rows.filter(r => r.on).length} of ${rows.length} on`;
}

/** The sentence the user can send to switch a feature: the agent's life_switch reads it. */
export function switchWords(row) {
  return `${row.on ? 'turn off' : 'turn on'} ${row.name.toLowerCase()}`;
}

/** Wins as rows, newest first as sent: [{key, date, day, what, kind, source}]. */
export function winRows(list) {
  return (Array.isArray(list) ? list : [])
    .filter(w => w && str(w.what).trim())
    .map((w, i) => ({
      key: `${str(w.date)}:${i}`,
      date: str(w.date),
      day: shortDay(w.date),
      what: str(w.what).trim(),
      kind: str(w.kind),
      source: str(w.source),
    }));
}

/** Ideas as rows, newest first as sent: [{key, date, day, text, source}]. */
export function ideaRows(list) {
  return (Array.isArray(list) ? list : [])
    .filter(i => i && str(i.text).trim())
    .map((idea, i) => ({
      key: `${str(idea.date)}:${i}`,
      date: str(idea.date),
      day: shortDay(idea.date),
      text: str(idea.text).trim(),
      source: str(idea.source),
    }));
}

/**
 * Tonight's sleep window in words, or null when the sleep feature is off (the core sends `{}`).
 * {bedtime: "23:30", wake: "07:30", asleep, line}
 */
export function sleepView(sleep) {
  const bedtime = Number(sleep?.bedtime) || 0;
  const wake = Number(sleep?.wake) || 0;
  if (!bedtime || !wake) return null;
  const asleep = sleep.asleep === true;
  const line = asleep
    ? `Sleep hours until ${hhmm(wake)}: non-urgent messages wait until then.`
    : `Sleep hours from ${hhmm(bedtime)} to ${hhmm(wake)}: non-urgent messages wait until morning.`;
  return { bedtime: hhmm(bedtime), wake: hhmm(wake), asleep, line };
}

/** Patterns, when the core sends any: [{key, text, n}]. Text that already ends "(n=12)" loses it. */
export function patternRows(life) {
  const out = [];
  for (const p of Array.isArray(life?.patterns) ? life.patterns : []) {
    const text = str(p?.text).trim();
    if (!text) continue;
    const n = Math.max(0, Math.round(Number(p.n) || 0));
    const clean = text.replace(/\s*\(n=\d+(?:,\s*([^)]*))?\)\s*$/, (_all, rest) => (rest ? ` (${rest})` : ''));
    out.push({ key: str(p.key) || text, text: clean[0].toUpperCase() + clean.slice(1), n });
  }
  return out;
}
