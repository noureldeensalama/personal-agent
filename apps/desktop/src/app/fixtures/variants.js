// Variants of the fixture document: the same shape as the core's, emptied or stretched, so every view can be
// looked at (and render-tested) in the states the real core only reaches now and then. All of it is invented.
import { fixtureState, isoDay } from './state.js';
import { emptyLife } from './life.js';

const LONG = 'A deliberately long line that keeps going so wrapping, clamping and truncation can be checked: '
  + 'the quarterly review notes for the Acme website project, with the follow-ups for Alex and Sam, and the '
  + 'garden plan for spring, written out in full so nothing fits on one line in any column of the window.';

/** A first run: nothing on the calendar, nothing live, nothing remembered, every life feature off. */
export function emptyState(now) {
  const base = fixtureState(now);
  return {
    ...base,
    last_seen: now,
    today: { date: base.today.date, next: { line: '', why: '', at: 0, by: 'agent' }, events: [], reminders: [], today3: [] },
    strip: { live: [], needs_you: [], away: [] },
    memory: { files: [] },
    cards: [],
    life: emptyLife(now),
    health: {
      ...base.health,
      checks: [{ name: 'core', ok: true, detail: 'running' }, { name: 'brain', ok: false, detail: 'Pick a model provider in setup first.' }],
      model: { provider: '', model: '' },
      failures: { window_s: 86400, healed: 0, needs_you: 0, by_area: {}, open: [] },
      notes: ['doctor: no saved result yet (run `pa doctor --save`)'],
    },
  };
}

/** The worst case: long lines everywhere and lists long enough to window. */
export function longState(now) {
  const base = fixtureState(now);
  const t = now;
  const many = (n, make) => Array.from({ length: n }, (_, i) => make(i));
  return {
    ...base,
    today: {
      ...base.today,
      next: { ...base.today.next, line: LONG, why: LONG },
      events: many(14, i => ({ id: `e${i}`, start: t - 3600 * 4 + i * 2700, end: t - 3600 * 4 + i * 2700 + 1800, title: `Event ${i + 1}: ${i % 3 === 0 ? LONG : 'short title'}`, where: 'Room 3', calendar: 'Work' })),
      reminders: many(12, i => ({ id: `r${i}`, when: t + (i - 3) * 1800, text: `Reminder ${i + 1} ${i % 4 === 0 ? LONG : ''}`.trim(), state: i < 3 ? 'due' : 'upcoming' })),
      today3: many(3, i => ({ n: i + 1, text: i === 0 ? LONG : `Thing ${i + 1} for today`, done: i === 1 })),
    },
    strip: {
      live: many(6, i => ({ id: `task:t${i}`, kind: i === 0 ? 'turn' : 'task', title: `Task ${i + 1}`, step: i % 2 ? LONG : 'Working', started: t - i * 600, steps_done: i, steps_total: 8, can_stop: true })),
      needs_you: [
        ...many(4, i => ({ id: `appr:${i}`, kind: 'approval', title: i === 0 ? LONG : `Run script ${i}`, risk: i % 2 ? 'low' : 'high', expires: t + 90 + i * 60, created: t - 60 })),
        ...many(3, i => ({ id: `q:${i}`, kind: 'question', title: `Question ${i + 1}: ${LONG}`, options: i === 2 ? [] : ['Yes', 'No', 'Not sure'] })),
      ],
      away: many(160, i => ({ at: t - i * 420, kind: ['job', 'task', 'alarm', 'learned', 'note'][i % 5], title: `Item ${i + 1}`, text: i % 7 === 0 ? LONG : 'Something happened while you were away.', ref: `job:${i}` })),
    },
    memory: { files: many(40, i => ({ id: `file${i}`, title: i % 7 === 0 ? LONG : `Memory file ${i + 1}`, facts: 10 + i, updated: t - i * 86400 })) },
    life: {
      ...base.life,
      wins: many(60, i => ({ date: isoDay(t - i * 86400), kind: i % 2 ? 'task' : 'win', what: i % 6 === 0 ? LONG : `Win number ${i + 1}`, source: 'chat' })),
      ideas: many(40, i => ({ date: isoDay(t - i * 86400), source: 'voice', text: i % 5 === 0 ? LONG : `Idea number ${i + 1}` })),
      patterns: many(4, i => ({ key: `p${i}`, text: i === 0 ? `${LONG} (n=12)` : `pattern ${i + 1}`, n: 10 + i })),
    },
    health: {
      ...base.health,
      checks: many(24, i => ({ name: `check ${i + 1}`, ok: i % 5 !== 0, detail: i % 6 === 0 ? LONG : 'Fine' })),
      model: { provider: 'openrouter', model: 'example-lab/an-unusually-long-model-name-with-a-date-suffix-2026-11-30:extended' },
      failures: { window_s: 86400, healed: 12, needs_you: 2, by_area: { voice: 8, core: 6 }, open: many(2, i => ({ at: t - i * 600, area: ['voice', 'core'][i], kind: 'wedged', detail: LONG, count: 3 + i })) },
      notes: [LONG, 'calendar: access is off'],
    },
  };
}

/** `app_get` for the long fixture: a memory file and a task with many rows. */
export function longItems() {
  const many = (n, make) => Array.from({ length: n }, (_, i) => make(i));
  return {
    memory_file: id => ({ id, title: id, sections: many(6, s => ({ name: `Section ${s + 1}`,
      facts: many(40, i => ({ text: i % 5 === 0 ? LONG : `Fact ${i + 1} in section ${s + 1}`, date: '2026-03-10', source: 'chat', pinned: i === 0 })) })) }),
    task: id => ({ id, goal: LONG, state: 'running', result: '', files: ['notes.md'], legs: many(30, i => ({ n: i + 1, title: `Step ${i + 1}`, state: 'done', summary: LONG })) }),
  };
}
