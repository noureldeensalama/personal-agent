// The `life` key of the fixture document, SYNTHETIC and shaped as core/app_state.py `_life` builds it: which
// life features are on (plugin life_switch.describe), tonight's sleep window, the newest wins and ideas, and
// today's wins. `days`, `week` and `patterns` stay empty: the core keeps no day log yet.
import { at, isoDay } from './state.js';

const DAY = 86400;

export const FEATURES = Object.freeze([
  { id: 'runout', name: 'Run-out alerts', about: 'Warns you before a paid service runs out or renews.', on: true, values: { warn_days: 3 } },
  { id: 'sleep', name: 'Sleep', about: 'Holds non-urgent messages overnight and keeps late answers short.', on: true, values: { bedtime: '23:30', wake: '07:30' } },
  { id: 'today3', name: "Today's 3", about: 'Opens the morning brief with three things for today.', on: true, values: { focus: [] } },
  { id: 'wins', name: 'Wins', about: 'Logs your wins and finished tasks, counted each week and month.', on: true, values: {} },
  { id: 'ideas', name: 'Idea inbox', about: 'Keeps every “idea: …” you say for the weekly review.', on: true, values: {} },
  { id: 'mood', name: 'Mood reading', about: 'Answers shorter and fixes first when you’re frustrated.', on: false, values: {} },
  { id: 'breaks', name: 'Break nudges', about: 'Nudges you to stand up after long stretches at the desk.', on: false, values: { every_h: 3 } },
]);

export function fixtureLife(now) {
  const today = isoDay(now);
  const wins = [
    { date: today, kind: 'task', what: 'Finished the Acme home page edits', source: 'today3' },
    { date: isoDay(now - DAY), kind: 'win', what: 'Ran 5 km without stopping', source: 'chat' },
    { date: isoDay(now - 2 * DAY), kind: 'task', what: 'Renamed the trip photos', source: 'task' },
    { date: isoDay(now - 4 * DAY), kind: 'win', what: 'Sent the invoice to Acme on time', source: 'voice' },
  ];
  const ideas = [
    { date: isoDay(now - DAY), source: 'voice', text: 'A shared shopping list Sam and I can both add to by voice' },
    { date: isoDay(now - 3 * DAY), source: 'chat', text: 'Write up the garden layout as a one-page plan for spring' },
  ];
  // Tonight's window: from 23:30 today to 07:30 tomorrow (or the night in progress, before 07:30).
  const morning = at(now, 7, 30);
  const bedtime = now < morning ? at(now - DAY, 23, 30) : at(now, 23, 30);
  const wake = now < morning ? morning : at(now + DAY, 7, 30);
  return {
    today: { date: today, sleep: { bedtime, wake, asleep: now >= bedtime && now < wake }, wins: wins.filter(w => w.date === today) },
    days: [],
    week: { hours: {}, vs_last: {}, plan_rate: null, streaks: {} },
    patterns: [],
    features: FEATURES.map(f => ({ ...f, values: { ...f.values } })),
    wins,
    ideas,
  };
}

/** A first day: every feature off, nothing logged. */
export function emptyLife(now) {
  return {
    today: { date: isoDay(now), sleep: {}, wins: [] },
    days: [],
    week: { hours: {}, vs_last: {}, plan_rate: null, streaks: {} },
    patterns: [],
    features: FEATURES.map(f => ({ ...f, on: false, values: { ...f.values } })),
    wins: [],
    ideas: [],
  };
}
