// The pure rules of the app window (src/app/logic.js and ask.js), checked against the synthetic fixture
// document (src/app/fixtures/state.js) and small hand-made rows.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';

import {
  cleanAway, summariseAway, mergeChecks, downChecks, dayStart, dayTimeline, countdownStep, nextPick, today3Rows,
  needsRows, liveLabel, fuzzy, markParts, rankCommands, quickVerb, laneLabels,
} from '../src/app/logic.js';
import { greeting, presenceOf } from '../src/app/presence.js';
import { emptyState } from '../src/app/fixtures/variants.js';
import { askView, findTurn } from '../src/app/ask.js';
import { createAppSocket } from '../src/app/socket.js';
import { createStore } from '../src/app/store.js';
import { fixtureState } from '../src/app/fixtures/state.js';

const NOW = 1794571200;
const doc = fixtureState(NOW);

/* ---- While you were away ------------------------------------------------- */

test('an away item never shows its text twice, and "Info" is not a title', () => {
  for (const raw of doc.strip.away) {
    const item = cleanAway(raw);
    assert.notEqual(item.title, 'Info');
    if (item.title) {
      assert.ok(!item.text.toLowerCase().startsWith(item.title.replace(/…$/, '').toLowerCase()), `title repeats body: ${item.title}`);
    }
    assert.doesNotMatch(item.text, /^while you were away:/i);
  }
  const repeat = cleanAway({ at: 1, kind: 'alarm', title: 'Disk almost full', text: 'Disk almost full: 2 GB left.' });
  assert.equal(repeat.title, '');
  assert.equal(cleanAway({ at: 1, kind: 'note', title: 'Info', text: '⚠️ while you were away: the backup ran.' }).text, 'the backup ran.');
});

test('away is collapsed by kind with counts, alarms first, self-notes kept apart', () => {
  const sum = summariseAway(doc.strip.away);
  assert.deepEqual(sum.groups.map(g => g.kind), ['alarm', 'task', 'job']);
  assert.equal(sum.groups[0].label, '1 alarm');
  assert.equal(sum.groups.find(g => g.kind === 'job').label, '1 routine report');
  assert.ok(!sum.groups.some(g => g.kind === 'learned'));
  assert.equal(sum.learned.count, 1, 'a note that starts "Learned:" is a self-note');
  assert.match(sum.learned.items[0].text, /^you prefer short answers/);
  assert.equal(sum.total, sum.groups.reduce((n, g) => n + g.count, 0) + sum.learned.count);
  for (const g of sum.groups) {
    for (let i = 1; i < g.items.length; i += 1) assert.ok(g.items[i - 1].at >= g.items[i].at, 'newest is not first');
  }
});

test('exact repeats are dropped and an empty feed is empty', () => {
  const twice = [{ at: 2, kind: 'alarm', title: 'Disk', text: 'Disk is full.' }, { at: 1, kind: 'alarm', title: 'Disk', text: 'Disk is full.' }];
  assert.equal(summariseAway(twice).groups[0].count, 1);
  assert.deepEqual(summariseAway([]).groups, []);
  assert.equal(summariseAway(undefined).total, 0);
  assert.equal(cleanAway({ at: 1, kind: 'note', title: 'Follow-ups', text: 'Alex replied about the launch.' }).title, 'Follow-ups');
});

/* ---- Health -------------------------------------------------------------- */

test('checks reported twice are one row, a down one comes first with its detail, the agent\'s own first of all', () => {
  const merged = mergeChecks(doc.health.checks);
  assert.equal(merged.length, new Set(doc.health.checks.map(c => c.name)).size);
  assert.equal(merged[0].name, 'calendar', 'the one failing row leads');
  const down = mergeChecks([{ name: 'a', ok: true, detail: 'fine' }, { name: 'b', ok: true, detail: 'up' }, { name: 'b', ok: false, detail: 'port closed' }]);
  assert.deepEqual(down[0], { name: 'b', ok: false, detail: 'port closed' });
  const order = mergeChecks([{ name: 'calendar', ok: false, detail: 'off' }, { name: 'brain', ok: false, detail: 'no key' }]);
  assert.deepEqual(order.map(c => c.name), ['brain', 'calendar']);
  assert.deepEqual(downChecks(order).length, 2);
  assert.deepEqual(mergeChecks(undefined), []);
});

/* ---- Needs you and live -------------------------------------------------- */

test('needs_you keeps approvals and questions, in the core\'s order, and leaves out kinds it does not know', () => {
  assert.deepEqual(needsRows(doc.strip.needs_you).map(n => n.kind), ['approval', 'question']);
  assert.deepEqual(needsRows([{ id: 'x', kind: 'send' }, { kind: 'approval' }, null]), []);
  assert.deepEqual(needsRows(undefined), []);
});

test('the strip says how much runs', () => {
  assert.equal(liveLabel(6), '6 running');
  assert.equal(liveLabel(3, true), '3 more running');
  assert.equal(liveLabel(0), '');
  assert.equal(liveLabel(undefined), '');
});

/* ---- Today --------------------------------------------------------------- */

test('the day timeline places events, reminders and now inside one window', () => {
  const start = dayStart('2026-03-12');
  const at = h => start + h * 3600;
  const tl = dayTimeline({
    date: '2026-03-12',
    now: at(9.5),
    events: [{ id: 'b', start: at(15), end: at(17), title: 'Design review' }, { id: 'a', start: at(8), end: at(9), title: 'Run' }, { id: 'y', start: at(-3), end: at(-2), title: 'Yesterday' }],
    reminders: [{ id: 'r', when: at(12), text: 'call', state: 'upcoming' }],
  });
  assert.deepEqual([tl.lo, tl.hi], [8, 22]);
  assert.deepEqual(tl.blocks.map(b => b.id), ['a', 'b'], 'events are in time order and yesterday is not drawn');
  assert.ok(tl.blocks[0].past && !tl.blocks[1].past);
  assert.ok(tl.blocks[1].next);
  assert.equal(tl.next.id, 'b');
  assert.equal(tl.free, 5.5 * 3600);
  assert.equal(Math.round(tl.blocks[1].left), 50);
  assert.equal(Math.round(tl.blocks[1].width), 14);
  assert.equal(Math.round(tl.ticks[0].left), 29);
  assert.equal(Math.round(tl.now), 11);
  for (const h of tl.hours) assert.ok(h.left >= 0 && h.left <= 100);
});

test('the window stretches for a 1 am look and a midnight event, and marks a live event', () => {
  const start = dayStart('2026-03-12');
  const at = h => start + h * 3600;
  const tl = dayTimeline({ date: '2026-03-12', now: at(1.3), events: [{ id: 'e', start: at(1), end: at(2), title: 'Now' }, { id: 'l', start: at(22), end: at(24), title: 'Late' }], reminders: [] });
  assert.deepEqual([tl.lo, tl.hi], [1, 24]);
  assert.equal(tl.live.id, 'e');
  assert.equal(tl.free, 0);
  const none = dayTimeline({ date: '2026-03-12', now: at(10), events: [], reminders: [] });
  assert.deepEqual([none.blocks.length, none.next, none.free], [0, null, 0]);
  const day = dayTimeline({ date: doc.today.date, now: doc.at, events: doc.today.events, reminders: doc.today.reminders });
  assert.equal(day.blocks.length, doc.today.events.length);
  assert.equal(day.ticks.length, doc.today.reminders.length);
});

test('the day\'s names sit whole in lanes above the line, the next event first, or not at all', () => {
  const measure = text => text.length * 7;
  const blocks = [
    { id: 'a', title: 'Run', left: 0, past: true },
    { id: 'b', title: 'Design review', left: 40, next: true },
    { id: 'c', title: 'Call', left: 44 },
    { id: 'd', title: 'Climbing with Sam', left: 46 },
    { id: 'e', title: 'Late dinner', left: 97 },
  ];
  const got = laneLabels(blocks, 500, measure, { lanes: 2 });
  const by = Object.fromEntries(got.map(l => [l.id, l]));
  assert.equal(by.b.lane, 0, 'the next event takes the lane by the line');
  assert.equal(by.c.lane, 1, 'a name that would touch it goes up a lane');
  assert.ok(!by.d, 'a third name with no room is left to its tooltip, not cut');
  assert.ok(by.e.x + by.e.w <= 500 && by.e.end, 'a name near the end hangs from its block\'s end, inside the line');
  assert.ok(!by.b.end);
  for (const lane of [0, 1]) {
    const row = got.filter(l => l.lane === lane);
    for (let i = 1; i < row.length; i += 1) assert.ok(row[i].x >= row[i - 1].x + row[i - 1].w, 'names in a lane never overlap');
  }
  assert.equal(laneLabels(blocks, 500, measure).find(l => l.id === 'd').lane, 2, 'by default a third row takes it');
  assert.deepEqual(laneLabels(blocks, 0, measure), [], 'nothing before the line has a width');
  assert.equal(laneLabels([{ id: 'x', title: 'A'.repeat(100), left: 0 }], 500, measure)[0].w, 200, 'a very long name is cut at max');
});

test('Today greets by the hour and says in one line what the agent is doing', () => {
  assert.deepEqual([4, 5, 11, 12, 17, 18, 23, 0].map(greeting), ['Good evening', 'Good morning', 'Good morning', 'Good afternoon', 'Good afternoon', 'Good evening', 'Good evening', 'Good evening']);
  const busy = presenceOf({ data: doc, name: 'Sol' });
  assert.equal(busy.state, 'working');
  assert.equal(busy.line, 'Sol is working on 2 things');
  assert.equal(busy.needsLine, '2 things need you');
  assert.equal(presenceOf({ data: doc, phase: 'listening', name: 'Sol' }).line, 'Sol is listening');
  const quiet = { ...doc, strip: { live: [], needs_you: [], away: [] } };
  assert.deepEqual([presenceOf({ data: quiet, name: 'Sol' }).line, presenceOf({ data: quiet, name: 'Sol' }).needsLine], ['Sol is ready', '']);
  const one = { ...doc, strip: { ...doc.strip, live: [doc.strip.live[0]], needs_you: [doc.strip.needs_you[0]] } };
  assert.equal(presenceOf({ data: one, name: 'Sol' }).line, `Sol is working: ${doc.strip.live[0].title}`);
  assert.equal(presenceOf({ data: one, name: 'Sol' }).needsLine, '1 thing needs you');
  const down = presenceOf({ data: emptyState(NOW), name: 'Sol' });
  assert.deepEqual([down.state, down.tone], ['error', 'bad'], 'a brain that is down is not "ready"');
  assert.equal(presenceOf({ data: quiet, link: 'offline', name: 'Sol' }).line, 'Sol is not connected');
  assert.equal(presenceOf({ data: null, link: 'loading', name: 'Sol' }).line, 'Sol is starting', 'no document yet is not "ready"');
});

test('a countdown ticks each second only inside the last hour', () => {
  assert.equal(countdownStep(1000 + 13 * 3600, 1000), 60);
  assert.equal(countdownStep(1000 + 3600, 1000), 60);
  assert.equal(countdownStep(1000 + 3599, 1000), 1);
  assert.equal(countdownStep(1000 + 1, 1000), 1);
  assert.equal(countdownStep(1000, 1000), 60, 'a countdown that has ended stops ticking fast');
});

test('the next line reads as the agent wrote it; an empty one has nothing to show', () => {
  const pick = nextPick(doc.today.next);
  assert.deepEqual([pick.has, pick.line], [true, 'Book the dentist for Thursday at 10:00']);
  assert.match(pick.why, /earliest slot/);
  assert.equal(nextPick({ line: '', why: '' }).has, false);
  assert.equal(nextPick(undefined).has, false);
});

test('today\'s three keep the core\'s numbers (the today3_done target); a blank row is dropped', () => {
  assert.deepEqual(today3Rows(doc.today.today3).map(r => [r.n, r.done]), [[1, true], [2, false], [3, false]]);
  assert.deepEqual(today3Rows([{ text: 'a' }, { n: 5, text: ' ' }, { n: 7, text: 'c', done: 'yes' }]), [{ n: 1, text: 'a', done: false }, { n: 7, text: 'c', done: false }]);
  assert.deepEqual(today3Rows(undefined), []);
});

/* ---- Matching ------------------------------------------------------------ */

test('fuzzy matching prefers a whole word start and marks what matched', () => {
  assert.equal(fuzzy('xyz', 'Settings'), null);
  assert.ok(fuzzy('set', 'Settings').score > fuzzy('set', 'Reset password').score);
  assert.ok(fuzzy('set', 'Settings').score > fuzzy('stg', 'Settings').score);
  assert.deepEqual(fuzzy('sam', 'Sam Rivera').ranges, [[0, 3]]);
  assert.deepEqual(markParts('Sam Rivera', [[0, 3]]), [{ text: 'Sam', hit: true }, { text: ' Rivera', hit: false }]);
  assert.deepEqual(markParts('plain', []), [{ text: 'plain', hit: false }]);
  const scattered = fuzzy('stg', 'Settings');
  assert.equal(markParts('Settings', scattered.ranges).filter(p => p.hit).map(p => p.text).join('').toLowerCase(), 'stg');
});

test('commands are ranked by label first, and a miss is left out', () => {
  const cmds = [{ label: 'Memory', group: 'Go to' }, { label: 'Today', group: 'Go to' }, { label: 'Acme website', hint: '9 facts', keywords: 'memory', group: 'Memory' }];
  assert.deepEqual(rankCommands(cmds, 'mem').map(c => c.label), ['Memory', 'Acme website']);
  assert.deepEqual(rankCommands(cmds, 'tdy').map(c => c.label), ['Today']);
  assert.equal(rankCommands(cmds, ''), cmds);
});

test('"remind …" and "remember …" are named for what the agent will do with them', () => {
  assert.deepEqual(quickVerb('remind me to call Sam at 5'), { label: 'Remind', text: 'remind me to call Sam at 5' });
  assert.equal(quickVerb('remember that Alex prefers mornings').label, 'Remember');
  assert.equal(quickVerb('note the meeting moved').label, 'Remember');
  assert.equal(quickVerb('remind'), null);
  assert.equal(quickVerb('settings'), null);
});

/* ---- The ask bar --------------------------------------------------------- */

test('the composer says what became of the last ask without inventing a reply', () => {
  const asked = { text: 'what is next', state: 'sent', message: 'Sent to Personal Agent.', at: 1000, turn: '', seen: false };
  assert.equal(askView({ state: '' }, [], null), null);
  assert.equal(askView({ ...asked, state: 'sending' }, [], null).phase, 'sending');
  assert.deepEqual(askView({ ...asked, state: 'failed', message: 'Personal Agent is offline.' }, [], null), { phase: 'failed', line: 'Personal Agent is offline.' });
  assert.equal(askView(asked, [], null).phase, 'sent');
  const live1 = [{ id: 'turn:old', kind: 'turn', started: 900, step: 'Old' }, { id: 'turn:new', kind: 'turn', started: 1001, step: 'Reading your notes' }, { id: 't1', kind: 'task', started: 1002 }];
  assert.equal(findTurn(asked, live1).id, 'turn:new');
  assert.deepEqual(askView(asked, live1, null), { phase: 'working', line: 'Reading your notes', turn: 'turn:new' });
  // The turn was seen and is gone, and it wrote nothing back.
  assert.deepEqual(askView({ ...asked, seen: true }, [], null), { phase: 'done', line: 'Done. Personal Agent had nothing to add.' });
  // An older reply is not shown for a newer ask; a current one is shown as it is.
  assert.equal(askView({ ...asked, seen: true }, [], { text: 'old', at: 500 }).phase, 'done');
  assert.deepEqual(askView(asked, [], { text: 'Book the dentist first.', at: 1004, final: true }), { phase: 'answered', line: 'Book the dentist first.', final: true });
  // While it streams it is "answering": the whole reply so far, not yet final.
  assert.deepEqual(askView(asked, [], { text: 'Book the den', at: 1004, final: false }), { phase: 'answering', line: 'Book the den', final: false });
  // The core named the turn: only that turn's reply is this ask's answer.
  const named = { ...asked, turn: 't7' };
  assert.equal(askView(named, [], { text: 'For someone else.', turn: 't6', at: 1004, final: true }).phase, 'sent');
  assert.equal(askView(named, [], { text: 'For you.', turn: 't7', at: 1004, final: true }).line, 'For you.');
  // A voice turn's reply is not the answer to something typed earlier.
  assert.equal(askView(asked, [], { text: 'Spoken.', at: 1004, final: true, origin: 'voice' }).phase, 'sent');
});

/* ---- Every app_do carries its target as `target` -------------------------- */

function harness() {
  const sent = [];
  const transport = { send(frame) { sent.push(frame); return true; }, onFrame() {}, onLink() {}, start() { return true; } };
  const sock = createAppSocket(transport, createStore({ link: 'loading', error: '', data: null }), { setTimeout: () => 0, clearTimeout: () => {} });
  return { sent, sock };
}

const TARGETED = ['answer', 'approve', 'deny', 'stop', 'end_task', 'undo_end_task', 'reminder_done', 'reminder_snooze', 'today3_done'];

test('the socket sends the target as `target`; `id` is only ever the request id', () => {
  const h = harness();
  for (const action of TARGETED) h.sock.appDo(action, { target: `thing:${action}`, scope: 'once' });
  h.sock.appDo('stop', { id: 'turn:legacy' });
  h.sock.appDo('ask', { text: 'hello' });
  const frames = h.sent.filter(f => f.cmd === 'app_do');
  assert.equal(frames.length, TARGETED.length + 2);
  for (const f of frames) assert.match(f.id, /^req-/, `${f.action} lost its request id`);
  assert.equal(new Set(frames.map(f => f.id)).size, frames.length);
  for (const action of TARGETED) assert.equal(frames.find(f => f.action === action).target, `thing:${action}`);
  assert.equal(frames[TARGETED.length].target, 'turn:legacy', 'a caller that says `id` is read as the target');
  assert.ok(!('target' in frames[TARGETED.length + 1]));
});

test('no view passes a target as `id`, and every targeted action in the source names `target`', async () => {
  const root = new URL('../src/app/', import.meta.url);
  const files = [];
  for (const dir of ['', 'views/', 'stage/']) {
    for (const name of await readdir(new URL(dir, root))) {
      if (/\.jsx?$/.test(name)) files.push(new URL(dir + name, root));
    }
  }
  let calls = 0;
  for (const file of files) {
    const src = await readFile(file, 'utf8');
    const name = file.pathname.split('/src/app/')[1];
    assert.doesNotMatch(src, /(?:run|appDo|doWithUndo)\(\s*'[a-z0-9_]+'\s*,\s*\{\s*id\s*:/, `${name} passes a target as id`);
    assert.doesNotMatch(src, /action:\s*'[a-z0-9_]+',\s*fields:\s*\{\s*id\s*:/, `${name} builds a command with id as the target`);
    for (const m of src.matchAll(/(?:run|appDo|doWithUndo)\(\s*'([a-z0-9_]+)'\s*,\s*\{([^}]*)\}/g)) {
      if (!TARGETED.includes(m[1])) continue;
      calls += 1;
      assert.match(m[2], /\btarget\b/, `${name}: ${m[1]} is sent without a target`);
    }
  }
  assert.ok(calls >= 10, `expected the targeted actions to be found in the source, found ${calls}`);
});

test('a refusal with a reason reaches the caller, an app_item failure carries its error, and a reply frame is kept', async () => {
  const sent = [];
  const transport = { send(frame) { sent.push(frame); return true; }, onFrame() {}, onLink() {}, start() { return true; } };
  const store = createStore({ link: 'loading', error: '', data: null });
  const sock = createAppSocket(transport, store, { setTimeout: () => 0, clearTimeout: () => {} });
  const done = sock.appDo('today3_done', { target: 4 });
  sock.onFrame({ role: 'app_done', id: sent[0].id, ok: false, message: "There's no item 4 on today's three." });
  assert.deepEqual(await done, { ok: false, message: "There's no item 4 on today's three.", undo: '', turn: '' });
  const got = sock.appGet('task', 't9');
  sock.onFrame({ role: 'app_item', what: 'task', id: 't9', data: null, error: 'There is no task t9.' });
  assert.deepEqual(await got, { ok: false, data: null, message: 'There is no task t9.' });
  sock.onFrame({ role: 'app_reply', id: 'req-1', turn: 'turn:9', text: 'Done.', final: true });
  assert.equal(store.getState().reply.text, 'Done.');
  assert.equal(store.getState().reply.turn, 'turn:9');
});

/* ---- The strip's CSS ------------------------------------------------------ */

test('a "needs you" title is never cut to one line: the command being approved is read in full', async () => {
  const css = await readFile(new URL('../src/app/app.css', import.meta.url), 'utf8');
  for (const m of css.matchAll(/(^|\})\s*([^{}]*)\{([^}]*)\}/g)) {
    const selector = m[2].trim();
    if (/white-space:\s*nowrap/.test(m[3])) assert.doesNotMatch(selector, /\.need-title\b/, `one-line rule on a need title: ${selector}`);
  }
});

test('with no model chosen yet the line invites setup instead of claiming it is ready', () => {
  const data = { strip: { live: [], needs_you: [] }, health: { checks: [], model: { provider: '', model: '' } } };
  const p = presenceOf({ data, phase: 'idle', link: 'live', name: 'Juno' });
  assert.equal(p.line, 'Juno needs a model to start');
  assert.equal(p.setup, 'Connect a model');
  assert.equal(p.tone, '');
});
