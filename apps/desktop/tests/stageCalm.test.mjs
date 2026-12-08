// The calm home and the clocks on the stage: cards that open at the sides of the orb and never go away crowd
// it, so everything beside the orb has a clock and the calm home shows only the time unless asked for more.
// Pure rules: scenes.js (what leaves when), home.js (what the calm stage shows).
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  INITIAL, reduce, sceneOf, panelKey, directorAction, stageAction, nextExpiry, itemUntil,
  SOFT_MS, OWN_MS, HOLD_MS, TURN_GRACE_MS, KEEP_S,
} from '../src/app/stage/scenes.js';
import { sceneStore, stageDo, stageShow, direct, restoreStage, setStageTeller, stageLeft } from '../src/app/stage/bus.js';
import { HOME_DEFAULTS, HOME_IDS, homeItems, homeGlance, parseHome } from '../src/app/stage/home.js';
import { glanceables } from '../src/app/stage/glance.js';
import { solve, statusAt, circleHitsRect } from '../src/app/stage/layout.js';

const T = 1_800_000_000_000; // epoch ms
const run = (state, ...actions) => actions.reduce(reduce, state);
const agent = (frame, now = T) => directorAction({ role: 'app_show', ...frame }, now);
const keys = s => s.panels.map(panelKey);

test('the agent\'s panel with no ttl leaves by itself SOFT_MS after it was shown, when nobody is talking', () => {
  const s = reduce(INITIAL, agent({ what: 'card', id: 'Errands', card: { type: 'list', title: 'Errands', items: [{ title: 'Pick up the parcel' }] } }));
  assert.equal(sceneOf(s), 'show');
  assert.equal(s.panels[0].until, T + SOFT_MS);
  assert.equal(nextExpiry(s), T + SOFT_MS, 'the stage would not know when to look again');
  assert.equal(reduce(s, { type: 'expire', now: T + SOFT_MS - 1 }), s, 'it left early');
  const after = reduce(s, { type: 'expire', now: T + SOFT_MS });
  assert.equal(sceneOf(after), 'calm', 'the card stayed stuck beside the orb');
  assert.equal(nextExpiry(after), 0);
  assert.ok(SOFT_MS >= 45000 && SOFT_MS <= 90000, 'the default is 45 to 90 s after the reply ends');
});

test('nothing soft leaves while the user or the agent is talking; the clock starts when the talk ends', () => {
  let s = run(INITIAL, { type: 'talk', on: true, now: T }, agent({ what: 'view', id: 'today' }, T + 1000));
  assert.equal(s.panels[0].until, T + 1000 + HOLD_MS, 'held, but never forever (a voice phase that never ends)');
  s = reduce(s, { type: 'expire', now: T + 60000 });
  assert.deepEqual(keys(s), ['view:today'], 'it left mid-conversation');
  s = reduce(s, { type: 'talk', on: false, now: T + 120000 });
  assert.equal(s.panels[0].until, T + 120000 + SOFT_MS, 'the clock did not start when the talk ended');
  // Talking again holds it again.
  assert.equal(reduce(s, { type: 'talk', on: true, now: T + 130000 }).panels[0].until, T + 130000 + HOLD_MS);
  // A headline is the agent's too.
  let h = run(INITIAL, { type: 'talk', on: true, now: T }, agent({ what: 'text', text: 'Two meetings moved.' }, T));
  assert.equal(h.text.until, T + HOLD_MS);
  h = reduce(h, { type: 'talk', on: false, now: T + 5000 });
  assert.equal(h.text.until, T + 5000 + SOFT_MS);
  assert.equal(reduce(h, { type: 'expire', now: T + 5000 + SOFT_MS }).text, null);
});

test('a ttl is a hard clock: it leaves then, talking or not, and reading it does not keep it', () => {
  let s = run(INITIAL, { type: 'talk', on: true, now: T }, agent({ what: 'view', id: 'life', ttl: 20 }));
  assert.deepEqual([s.panels[0].until, s.panels[0].hard], [T + 20000, true]);
  s = run(s, { type: 'touch', key: 'view:life', now: T + 19000 }, { type: 'talk', on: false, now: T + 19500 });
  assert.equal(s.panels[0].until, T + 20000);
  assert.equal(sceneOf(reduce(s, { type: 'expire', now: T + 20000 })), 'calm');
});

test('reading a panel starts its soft clock again', () => {
  let s = reduce(INITIAL, agent({ what: 'view', id: 'memory' }));
  s = reduce(s, { type: 'touch', key: 'view:memory', now: T + 80000 });
  assert.equal(s.panels[0].until, T + 80000 + SOFT_MS);
  assert.equal(reduce(s, { type: 'touch', key: 'view:nope', now: T + 81000 }), s);
});

test('a panel the user opened waits OWN_MS after the user last touched it, and a new turn leaves it alone', () => {
  let s = reduce(INITIAL, { type: 'show', panel: { kind: 'view', id: 'today' }, now: T });
  assert.equal(s.panels[0].until, T + OWN_MS);
  assert.equal(s.panels[0].by, undefined);
  s = run(s, agent({ what: 'task', id: 't42' }, T + 1000), { type: 'turn', now: T + 60000 });
  assert.deepEqual(keys(s), ['view:today'], 'the user’s own panel went with the new turn, or the agent\'s stayed');
  s = reduce(s, { type: 'touch', key: 'view:today', now: T + 200000 });
  assert.equal(s.panels[0].until, T + 200000 + OWN_MS);
  assert.equal(sceneOf(reduce(s, { type: 'expire', now: T + 200000 + OWN_MS })), 'calm');
});

test('a new turn of the user’s puts the agent\'s earlier panels and headline away, but not what it just put up for this turn', () => {
  const s = run(INITIAL,
    agent({ what: 'view', id: 'today' }, T),
    { type: 'show', panel: { kind: 'card', id: 't1-0', card: { type: 'list', items: [{ title: 'Pick up the parcel' }] }, by: 'reply' }, now: T + 100 },
    agent({ what: 'text', text: 'Old news.' }, T + 200),
    agent({ what: 'task', id: 't42' }, T + 60000));
  const next = reduce(s, { type: 'turn', now: T + 60000 + TURN_GRACE_MS - 1 });
  assert.deepEqual(keys(next), ['task:t42']);
  assert.equal(next.text, null);
  assert.equal(sceneOf(reduce(next, { type: 'turn', now: T + 60000 + TURN_GRACE_MS })), 'calm');
});

test('a card from the agent\'s reply is the agent\'s: on its clock, gone with a new turn, never reported to the core', () => {
  const s = reduce(INITIAL, { type: 'show', panel: { kind: 'card', id: 't3-0', card: { type: 'list', items: [{ title: 'Pick up the parcel' }] }, by: 'reply' }, now: T });
  assert.equal(s.panels[0].by, 'reply');
  assert.equal(s.panels[0].until, T + SOFT_MS);
  const gone = reduce(s, { type: 'expire', now: T + SOFT_MS });
  assert.deepEqual(gone.panels, []);
  assert.deepEqual(stageLeft(s, gone), [], 'the core never had it');
});

test('a pin keeps a panel: past its clock, a new turn, leaving, the agent\'s calm and clear and restore; Esc twice and × take it', () => {
  let s = run(INITIAL, agent({ what: 'view', id: 'today' }), agent({ what: 'task', id: 't42' }));
  const before = s;
  s = reduce(s, { type: 'pin', key: 'view:today', now: T + 10 });
  const today = s.panels.find(p => p.id === 'today');
  assert.deepEqual([today.pinned, today.until, today.by], [true, 0, undefined], 'a pinned panel is the user’s, with no clock');
  assert.deepEqual(stageLeft(before, s), [['view', 'today']], 'the core was not told to let go of it');
  s = reduce(s, { type: 'expire', now: T + 10 * HOLD_MS });
  assert.deepEqual(keys(s), ['view:today']);
  for (const a of [{ type: 'turn', now: T + 10 * HOLD_MS }, { type: 'leave' }, directorAction({ role: 'app_scene', scene: 'calm' }), directorAction({ role: 'app_clear' }), directorAction({ role: 'app_clear', what: 'view', id: 'today' }), stageAction({ scene: 'calm', items: [] }, T)]) {
    assert.deepEqual(keys(reduce(s, a)), ['view:today'], `${a.type} took the pinned panel`);
  }
  // the agent showing it again updates it and keeps it pinned.
  assert.equal(reduce(s, agent({ what: 'view', id: 'today' }, T + 99)).panels[0].pinned, true);
  // Esc: the unpinned first, then the pinned.
  const two = reduce(s, agent({ what: 'view', id: 'life' }, T + 50));
  const once = reduce(two, { type: 'esc' });
  assert.deepEqual(keys(once), ['view:today']);
  assert.deepEqual(reduce(once, { type: 'esc' }).panels, []);
  assert.deepEqual(reduce(s, { type: 'close', key: 'view:today' }).panels, []);
  // The user’s "that's all" puts everything away, pins too.
  assert.deepEqual(reduce(s, { type: 'calm' }).panels, []);
  // Unpinned, it is the user’s own panel on the user’s own clock.
  const un = reduce(s, { type: 'pin', key: 'view:today', now: T + 500 });
  assert.deepEqual([un.panels[0].pinned, un.panels[0].until], [undefined, T + 500 + OWN_MS]);
});

test('a need the user opens over a pinned panel takes the front; the pinned one waits as a chip and comes back', () => {
  let s = run(INITIAL, agent({ what: 'view', id: 'today' }), { type: 'pin', key: 'view:today', now: T },
    { type: 'needs', items: [{ id: 'q:q7', kind: 'question' }] });
  assert.equal(sceneOf(s), 'show');
  s = reduce(s, { type: 'need-focus', id: 'q:q7' });
  assert.equal(sceneOf(s), 'needs-you', 'the need the user opened was hidden behind the pinned panel');
  assert.deepEqual(keys(s), ['view:today']);
  const back = reduce(s, { type: 'restore', key: 'view:today', now: T + 1 });
  assert.deepEqual([sceneOf(back), back.need, back.docked], ['show', '', ['q:q7']]);
  const answered = run(s, { type: 'need-done', done: { id: 'q:q7', kind: 'question', title: 'Which folder?' } }, { type: 'need-release' });
  assert.equal(sceneOf(answered), 'show', 'the pinned panel did not come back after the need');
});

test('leaving the stage for a view leaves it calm: panels, headline, a need in focus, the composer', () => {
  let s = run(INITIAL,
    { type: 'needs', items: [{ id: 'appr:1', kind: 'approval' }] },
    { type: 'composer', open: true },
    agent({ what: 'view', id: 'today' }),
    agent({ what: 'text', text: 'Look.' }));
  s = reduce(s, { type: 'need-focus', id: 'appr:1' });
  s = run(s, agent({ what: 'view', id: 'today' }), { type: 'pin', key: 'view:today', now: T }, agent({ what: 'task', id: 't42' }));
  const left = reduce(s, { type: 'leave' });
  assert.deepEqual(keys(left), ['view:today'], 'only the pinned panel waits');
  assert.deepEqual([left.need, left.text, left.composer, left.held], ['', null, false, null]);
  assert.deepEqual(left.docked, ['appr:1']);
  assert.equal(reduce(reduce(INITIAL, { type: 'leave' }), { type: 'leave' }), INITIAL);
});

test('only an approval comes forward by itself; questions wait on the line under the orb', () => {
  const asks = [{ id: 'q:q7', kind: 'question' }, { id: 'q:q8', kind: 'question' }, { id: 'q1', kind: 'question' }];
  let s = reduce(INITIAL, { type: 'needs', items: asks });
  assert.equal(sceneOf(s), 'calm', 'a question took the side of the orb');
  assert.deepEqual(s.docked, ['q:q7', 'q:q8', 'q1']);
  s = reduce(s, { type: 'needs', items: [...asks, { id: 'q:9', kind: 'question' }] });
  assert.equal(s.need, '', 'a new question came forward');
  s = reduce(s, { type: 'needs', items: [...asks, { id: 'x:1', kind: 'send' }] });
  assert.equal(s.need, '', 'a kind the stage does not know came forward');
  s = reduce(s, { type: 'needs', items: [...asks, { id: 'appr:7', kind: 'approval' }] });
  assert.equal(s.need, 'appr:7', 'an approval did not come forward');
  assert.deepEqual(s.urgent, ['appr:7']);
  // The user can still open a question (the line under the orb does): then it is in front until answered or later.
  const opened = reduce(reduce(s, { type: 'need-later' }), { type: 'need-focus', id: 'q:q7' });
  assert.equal(sceneOf(opened), 'needs-you');
});

test('a reconnect draws again only what is still within its clock, with the clock it has left', () => {
  const now = T;
  const sec = Math.floor(now / 1000);
  const stage = { scene: 'show', items: [
    { what: 'view', id: 'today', title: 'Today', since: sec - 600, on: 'app', card: null, ttl: 0, until: sec - 420 },
    { what: 'card', id: 'Errands', title: 'Errands', since: sec - 300, on: 'app', card: { type: 'list', title: 'Errands', items: [{ title: 'Pick up the parcel' }] } },
    { what: 'task', id: 't42', title: 'Tidy the Downloads folder', since: sec - 10, on: 'app', card: null, ttl: 0, until: sec + 170 },
    { what: 'view', id: 'life', title: 'Life', since: sec - 5, on: 'app', card: null, ttl: 30, until: sec + 25 },
    { what: 'text', id: 'text', title: 'Gone already.', sub: '', since: sec - 400, on: 'app', card: null, ttl: 0, until: sec - 220 },
  ] };
  const s = reduce(INITIAL, stageAction(stage, now));
  assert.deepEqual(keys(s), ['view:life', 'task:t42'], 'something that already left came back (or a live one did not)');
  assert.equal(s.text, null);
  const life = s.panels[0];
  assert.deepEqual([life.until, life.hard], [(sec + 25) * 1000, true]);
  assert.equal(s.panels[1].until, Math.min(now + SOFT_MS, (sec + 170) * 1000));
  assert.equal(itemUntil({ since: sec - KEEP_S }, now), -1, 'an older core\'s item kept past KEEP_S');
  assert.equal(itemUntil({ since: sec - 10 }, now), (sec - 10 + KEEP_S) * 1000);
  assert.equal(itemUntil({}, now), 0);
  // The stage the core had a moment ago, again: nothing changes.
  assert.equal(reduce(s, stageAction(stage, now + 1000)), s);
});

test('the window\'s own bus stamps the clock and tells the core what left by itself', () => {
  const told = [];
  sceneStore.replace(INITIAL);
  setStageTeller((what, id) => told.push([what, id]));
  const t0 = Date.now();
  try {
    direct({ role: 'app_show', what: 'view', id: 'today', title: 'Today', ttl: 0 }, t0);
    stageShow({ kind: 'view', id: 'life' });
    const [life, today] = sceneStore.getState().panels;
    assert.ok(life.until >= t0 + OWN_MS, 'the user’s own panel got no clock');
    assert.equal(today.until, t0 + SOFT_MS);
    stageDo({ type: 'expire' }, t0 + SOFT_MS);
    assert.deepEqual(told, [['view', 'today']], 'the core was not told it left');
    assert.deepEqual(sceneStore.getState().panels.map(panelKey), ['view:life']);
    // A reconnect to the stage the core kept from before draws none of what already left.
    restoreStage({ scene: 'show', items: [{ what: 'view', id: 'life', title: 'Life', since: 1, on: 'app', card: null }] });
    assert.deepEqual(sceneStore.getState().panels.map(panelKey), ['view:life']);
  } finally {
    setStageTeller(null);
    sceneStore.replace(INITIAL);
  }
});

// ── The calm home ────────────────────────────────────────────────────────

const NOW_S = 1794571200;
const DATA = {
  today: {
    date: '2026-03-12',
    next: { line: 'Book the dentist for Thursday at 10:00', why: 'The earliest slot this week.', by: 'agent' },
    events: [{ id: 'e1', start: NOW_S + 3 * 3600, end: NOW_S + 4 * 3600, title: 'Design review' }],
    today3: [{ n: 1, text: 'Finish the Acme edits', done: true }, { n: 2, text: 'Book the dentist', done: false }],
  },
  strip: { needs_you: [{ id: 'appr:a1', kind: 'approval', title: 'Email the summary', risk: 'high', expires: NOW_S + 200 }], away: [{ at: 1, text: 'x' }] },
  health: { checks: [{ name: 'brain', ok: true, detail: 'ready' }] },
};

test('the calm home is the time alone by default: no pick, no needs card, no three, no event', () => {
  const all = glanceables(DATA, NOW_S);
  assert.ok(all.next && all.needs && all.event, 'the fixture lost what it tests');
  assert.equal(all.three, undefined, 'today\'s three gives way while something needs you');
  const home = homeGlance(all);
  assert.deepEqual(Object.keys(home), ['clock']);
  assert.deepEqual(HOME_DEFAULTS, { next: false, event: false, three: false, away: false });
  // Each can be asked for in Settings; "needs you" is never a glance (the line under the orb says it).
  const quiet = glanceables({ ...DATA, strip: { ...DATA.strip, needs_you: [] } }, NOW_S);
  assert.deepEqual([quiet.three.value, quiet.three.sub], ['Book the dentist', '1 of 2 done']);
  const every = homeGlance(quiet, { next: true, event: true, three: true, away: true });
  assert.deepEqual(Object.keys(every).sort(), ['clock', 'event', 'next', 'three']);
  assert.deepEqual(HOME_IDS, ['next', 'event', 'three', 'away']);
  assert.deepEqual(homeItems('Juniper')[0].label, 'Juniper’s pick', 'the items name the agent as it is called now');
  assert.deepEqual(homeGlance({}, { next: true }), {});
});

test('the home choice is read leniently: anything odd is the calm default', () => {
  assert.deepEqual(parseHome(null), HOME_DEFAULTS);
  assert.deepEqual(parseHome('not json'), HOME_DEFAULTS);
  assert.deepEqual(parseHome('{"next":true,"three":"yes","evil":true}'), { ...HOME_DEFAULTS, next: true });
  assert.deepEqual(parseHome({ away: true }), { ...HOME_DEFAULTS, away: true });
});

test('with the band empty (calm, today\'s three off) the one line sits just under the orb, not far below it', () => {
  for (const [w, h] of [[836, 600], [1116, 760], [1664, 1000], [2296, 1300]]) {
    const calm = solve({ w, h, scene: 'calm' });
    const line = statusAt(calm, true);
    const { cx, cy, r } = calm.orb;
    assert.ok(line.y < calm.status.y, `${w}x${h}: the line did not move up`);
    assert.ok(line.y >= calm.band.y && line.y + line.h <= calm.band.y + calm.band.h, `${w}x${h}: the line left the band`);
    assert.equal(circleHitsRect(cx, cy, r * 1.06, line), false, `${w}x${h}: the line touches the orb`);
    assert.equal(statusAt(calm, false), calm.status, 'with today\'s three shown the line stays under it');
    const talk = solve({ w, h, scene: 'conversation' });
    assert.equal(statusAt(talk, true), talk.status, 'the transcript holds the band while talking');
  }
});
