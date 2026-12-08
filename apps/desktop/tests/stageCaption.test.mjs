// The words under the orb and the line's health pill (src/app/stage/caption.js), the health rules the orb,
// Today and Settings share (src/app/health.js), and the agent's name as every label reads it (assistant.js).
// The phone's home screen reads the same cases the same way.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  liveCaption, doingLine, elapsed, gist, newestWords, workChip, chipRow, short, healthPill, ago, RECONNECT_GRACE_MS,
} from '../src/app/stage/caption.js';
import { brainDown, stateWord } from '../src/app/stage/orb/states.js';
import { isCoreCheck, isFailingCheck } from '../src/app/health.js';
import { mergeChecks, downChecks } from '../src/app/logic.js';
import {
  DEFAULT_NAME, assistantName, assistantPossessive, nameFromFrame, setAssistantName, subscribeAssistantName,
} from '../src/app/assistant.js';
import { createAppSocket } from '../src/app/socket.js';
import { createStore } from '../src/app/store.js';

// ── brainDown and the health rows ───────────────────────────────────────────────────────────────────────────

test('brainDown: a failing core or brain row means the agent cannot answer; other rows do not', () => {
  assert.equal(brainDown({ checks: [{ name: 'core', ok: false, detail: 'not answering' }] }), true);
  assert.equal(brainDown({ checks: [{ name: 'brain', ok: false, detail: 'No OpenRouter key in the Keychain.' }] }), true);
  assert.equal(brainDown({ checks: [{ name: 'Brain', ok: false }] }), true, 'names are read case-blind');
  assert.equal(brainDown({ checks: [{ name: 'calendar', ok: false, detail: 'access is off' }] }), false);
  assert.equal(brainDown({ checks: [{ name: 'brain', ok: true, detail: 'ready' }] }), false);
  assert.equal(brainDown({ checks: [] }), false);
  assert.equal(brainDown(undefined), false);
});

test('health rows: core rows and real failures', () => {
  assert.equal(isCoreCheck({ name: 'core', ok: false }), true);
  assert.equal(isCoreCheck({ name: 'brain', ok: true }), true);
  assert.equal(isCoreCheck({ name: 'speech to text', ok: false }), false);
  assert.equal(isFailingCheck({ name: 'calendar', ok: false, detail: 'access is off' }), true);
  assert.equal(isFailingCheck({ name: 'calendar', ok: true }), false);
  assert.equal(isFailingCheck(null), false);
});

test('Settings and Today: a check reported twice is one row, down with the failing reason', () => {
  const merged = mergeChecks([
    { name: 'core', ok: true, detail: 'running' },
    { name: 'core', ok: false, detail: 'not answering' },
    { name: 'calendar', ok: true, detail: '' },
  ]);
  assert.deepEqual(merged, [{ name: 'core', ok: false, detail: 'not answering' }, { name: 'calendar', ok: true, detail: '' }]);
  assert.equal(downChecks(merged).length, 1);
});

// ── The caption ──────────────────────────────────────────────────────────────────────────────────────────────

const item = (patch = {}) => ({ id: 'task:t1', kind: 'task', title: 'Tidy the Downloads folder', step: 'Moving receipts', started: 1000, steps_done: 5, steps_total: 8, can_stop: true, ...patch });

test('caption: the doing line is the title and the step, with its count once', () => {
  assert.equal(doingLine(item()), 'Tidy the Downloads folder — moving receipts (5 of 8)');
  assert.equal(doingLine(item({ step: '', steps_total: 0 })), 'Tidy the Downloads folder');
  assert.equal(doingLine(item({ title: 'Renaming 15 photos', step: '9 of 15 done', steps_done: 9, steps_total: 15 })), 'Renaming 15 photos — 9 of 15 done');
  assert.equal(doingLine(item({ title: '', step: 'Reading the notes', steps_total: 0 })), 'reading the notes');
  assert.equal(doingLine(item({ title: 'Reading the notes folder', step: 'reading the notes', steps_total: 0 })), 'Reading the notes folder');
  assert.equal(doingLine(item({ step: 'PDF export', steps_total: 0 })), 'Tidy the Downloads folder — PDF export');
});

test('caption: how long, in the user’s words', () => {
  assert.equal(elapsed(0, 5000), '');
  assert.equal(elapsed(1000, 1040), '40 s');
  assert.equal(elapsed(1000, 1000 + 12 * 60 + 5), '12 min');
  assert.equal(elapsed(1000, 1000 + 3600), '1 h');
  assert.equal(elapsed(1000, 1000 + 3600 + 5 * 60), '1 h 5 min');
  assert.equal(elapsed(2000, 1000), '0 s', 'a clock a little behind the core never shows a negative time');
});

test('caption: one thing in flight is the doing line alone; the first live item leads; turns are not work', () => {
  const one = liveCaption([{ id: 'turn:1', kind: 'turn', title: 'turn' }, item()]);
  assert.equal(one.doing, 'Tidy the Downloads folder — moving receipts (5 of 8)');
  assert.equal(one.started, 1000);
  assert.equal(one.current.id, 'task:t1');
  assert.equal(one.current.canStop, true);
  assert.deepEqual(one.chips, [], 'one thing in flight has no chips');

  const other = { id: 'task:t2', kind: 'task', title: 'Rename the trip photos', step: '', started: 2000, steps_done: 3, steps_total: 8, can_stop: true };
  const job = { id: 'job:x', kind: 'job', title: 'Morning brief', step: 'Reading the calendar', started: 900, can_stop: true };
  const many = liveCaption([job, item(), other]);
  assert.equal(many.doing, 'Morning brief — reading the calendar', 'the core\'s order is kept');
  assert.equal(many.started, 900);
  assert.deepEqual(many.chips.map(c => c.id), ['job:x', 'task:t1', 'task:t2']);
  assert.equal(many.chips.find(c => c.id === 'job:x').canStop, false, 'a routine job is never stopped from the window');

  const idle = liveCaption([{ id: 'turn:1', kind: 'turn', title: 'turn' }]);
  assert.equal(idle.doing, '', 'a turn alone is the orb thinking, not a caption');
  assert.equal(liveCaption(undefined).doing, '');
});

test('caption: the last thing said is a calm gist, at most two lines; still coming in, its newest words', () => {
  const reply = { text: '## Done\n\n- **Moved** 9 of the 15 files.\n```card\n{"type":"list"}\n```\nThe rest wait on `your` word.', final: true, turn: 't-9' };
  const done = liveCaption([item()], reply);
  assert.equal(done.said, 'Done Moved 9 of the 15 files. The rest wait on your word.');
  assert.equal(done.saying, false);
  assert.equal(done.turn, 't-9');
  const long = 'word '.repeat(80);
  assert.ok(gist(long).length <= 181);
  assert.ok(gist(long).endsWith('…'));
  const streaming = liveCaption([item()], { text: long, final: false, turn: 't-10' });
  assert.equal(streaming.saying, true);
  assert.ok(streaming.said.startsWith('…') && streaming.said.length <= 111);
  assert.equal(newestWords('short'), 'short');
  assert.equal(liveCaption([item()], { text: '   ', final: true }).said, '');
});

test('chips: short names cut at a word, at most two, then +N', () => {
  assert.equal(short('Weekly review'), 'Weekly review');
  assert.equal(short('Sort every photo from the spring trip'), 'Sort every photo from…');
  assert.equal(workChip({ id: '', kind: 'task', title: 'x', can_stop: true }).canStop, false, 'no id, nothing to stop');
  assert.equal(workChip({ id: 'task:1', kind: 'task', title: '', step: 'Reading' }).full, 'Reading');
  const row = chipRow([1, 2, 3, 4].map(n => workChip({ id: `task:${n}`, kind: 'task', title: `T${n}` })));
  assert.deepEqual(row.shown.map(c => c.title), ['T1', 'T2']);
  assert.equal(row.more, 2);
});

// ── The health pill ──────────────────────────────────────────────────────────────────────────────────────────

test('pill: live, connecting, reconnecting, last seen', () => {
  const now = 10_000_000;
  assert.deepEqual(healthPill({ link: 'ready', now }), { tone: 'live', text: 'Live', label: `Line to ${DEFAULT_NAME}: Live` });
  assert.equal(healthPill({ link: 'loading', now }).text, 'Connecting');
  assert.equal(healthPill({ link: 'loading', linkUp: true, now }).text, 'Reconnecting');
  assert.equal(healthPill({ link: 'offline', linkUp: true, downAt: now - 600_000, now }).text, 'Reconnecting', 'the line is back, the document on its way');
  assert.equal(healthPill({ link: 'offline', downAt: now - 5000, now }).text, 'Reconnecting', 'just dropped: the transport is retrying');
  assert.equal(healthPill({ link: 'offline', downAt: now - 5000, now }).tone, 'waiting');
  const late = healthPill({ link: 'offline', downAt: now - 12 * 60_000, now });
  assert.deepEqual([late.tone, late.text], ['off', 'Last seen 12 min ago']);
  assert.equal(healthPill({ link: 'offline', downAt: now - RECONNECT_GRACE_MS, now }).text, 'Last seen 1 min ago');
  assert.deepEqual([healthPill({ link: 'offline', now }).tone, healthPill({ link: 'offline', now }).text], ['off', 'Offline']);
  assert.equal(ago(now - 3 * 3600_000, now), '3 h ago');
  assert.equal(ago(now - 2 * 86400_000, now), '2 d ago');
  assert.equal(ago(now, now), 'just now');
});

test('the socket keeps what the pill reads: linkUp while the document is on its way, downAt when the line drops', async () => {
  let link = () => {};
  let frame = () => {};
  let t = 5_000;
  const transport = { send() { return true; }, onFrame(cb) { frame = cb; }, onLink(cb) { link = cb; }, start() { return true; } };
  const store = createStore({ link: 'loading', error: '', data: null, linkUp: false, downAt: 0 });
  const sock = createAppSocket(transport, store, { now: () => t, stage: false, chat: false });
  await sock.start();
  link(true);
  assert.equal(store.getState().linkUp, true);
  assert.equal(healthPill({ link: store.getState().link, linkUp: true, now: t }).text, 'Reconnecting');
  frame({ role: 'app_state', data: { strip: { live: [] } } });
  assert.equal(store.getState().link, 'ready');
  t = 9_000;
  link(false);
  assert.deepEqual([store.getState().link, store.getState().linkUp, store.getState().downAt], ['offline', false, 9_000]);
  const s = store.getState();
  assert.equal(healthPill({ link: s.link, linkUp: s.linkUp, downAt: s.downAt, now: 9_000 + 12 * 60_000 }).text, 'Last seen 12 min ago');
});

test('the agent\'s name is the user\'s choice: the default until the core says otherwise, everywhere at once', () => {
  try {
    assert.equal(assistantName(), DEFAULT_NAME);
    assert.equal(DEFAULT_NAME, 'Personal Agent');
    const heard = [];
    const off = subscribeAssistantName(n => heard.push(n));
    assert.equal(setAssistantName('  Juniper  '), true);
    assert.equal(setAssistantName('Juniper'), false, 'the same name again changes nothing');
    assert.deepEqual(heard, ['Juniper']);
    assert.equal(stateWord('needs-you'), 'Juniper needs you');
    assert.equal(stateWord('asleep', 'Ada'), 'Ada is asleep');
    assert.equal(assistantPossessive(), 'Juniper’s');
    assert.equal(healthPill({ link: 'ready' }).label, 'Line to Juniper: Live');
    setAssistantName('');
    assert.equal(assistantName(), DEFAULT_NAME, 'a blank name is the default');
    off();
    setAssistantName('Kit');
    assert.deepEqual(heard, ['Juniper', DEFAULT_NAME], 'an unsubscribed listener hears nothing');
  } finally {
    setAssistantName('');
  }
  assert.equal(nameFromFrame({ role: 'system', content: 'authed', agent_name: 'Juniper' }), 'Juniper');
  assert.equal(nameFromFrame({ role: 'app_delta', data: { health: { settings: { agent_name: 'Kit' } } } }), 'Kit');
  assert.equal(nameFromFrame({ role: 'app_delta', data: { strip: {} } }), undefined);
  assert.equal(nameFromFrame(null), undefined);
});
