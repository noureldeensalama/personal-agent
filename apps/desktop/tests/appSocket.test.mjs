// The app window's socket client and store, against the core's app document protocol
// (core/app_state.py: app_state, app_delta, app_get / app_item, app_do / app_done, app_seen).
import test from 'node:test';
import assert from 'node:assert/strict';

import { createStore, memoSelector, shallowEqual } from '../src/app/store.js';
import { createAppSocket, STALE_AFTER_HIDDEN_MS } from '../src/app/socket.js';
import { parseHash, toHash } from '../src/app/nav.js';
import { clock, groupByHour, span } from '../src/app/format.js';
import { fixtureItems, fixtureState } from '../src/app/fixtures/state.js';
import { emptyState, longState } from '../src/app/fixtures/variants.js';
import { buildFixture } from '../src/app/fixtures/transport.js';

const NOW = 1794571200;
const fixture = { state: fixtureState(NOW), items: fixtureItems(NOW) };

function harness(opts = {}) {
  const sent = [];
  const timers = [];
  const transport = {
    send(frame) { sent.push(frame); return opts.offline ? false : true; },
    onFrame() {},
    onLink() {},
    start() { return !opts.offline; },
  };
  const store = createStore({ link: 'loading', error: '', data: null });
  const sock = createAppSocket(transport, store, {
    setTimeout: (fn, ms) => { timers.push({ fn, ms, live: true }); return timers.length - 1; },
    clearTimeout: id => { if (timers[id]) timers[id].live = false; },
  });
  const fire = () => timers.filter(t => t.live).forEach(t => { t.live = false; t.fn(); });
  return { sent, store, sock, timers, fire };
}

test('the store replaces only the patched top-level keys', () => {
  const store = createStore({ a: { n: 1 }, b: { n: 2 } });
  const before = store.getState();
  let calls = 0;
  store.subscribe(() => { calls += 1; });
  store.patch({ a: { n: 3 } });
  assert.equal(store.getState().b, before.b, 'an untouched key changed identity');
  assert.deepEqual(store.getState().a, { n: 3 });
  store.patch({ a: store.getState().a });
  assert.equal(calls, 1, 'a no-op patch notified subscribers');
});

test('a memoised selector keeps its result while it is shallow-equal', () => {
  const pick = memoSelector(s => ({ today: s.today, at: s.at }));
  const today = { date: 'x' };
  const first = pick({ today, at: 1, memory: {} });
  const second = pick({ today, at: 1, memory: { changed: true } });
  assert.equal(first, second, 'an unrelated change produced a new selection');
  assert.notEqual(pick({ today, at: 2 }), first);
  assert.ok(shallowEqual([1, 2], [1, 2]));
  assert.ok(!shallowEqual([1, 2], { 0: 1, 1: 2 }));
});

test('start asks for app_state for this window, and a reconnect asks again', async () => {
  const h = harness();
  await h.sock.start();
  assert.deepEqual(h.sent[0], { cmd: 'app_state', window: 'app' });
  h.sock.onLink(false);
  assert.equal(h.store.getState().link, 'offline');
  h.sock.onLink(true);
  assert.deepEqual(h.sent[1], { cmd: 'app_state', window: 'app' });
});

test('app_state fills the store and app_delta replaces top-level keys only', async () => {
  const h = harness();
  await h.sock.start();
  h.sock.onFrame({ role: 'app_state', data: fixture.state });
  assert.equal(h.store.getState().link, 'ready');
  const before = h.store.getState().data;
  const strip = { live: [], needs_you: [], away: [] };
  h.sock.onFrame({ role: 'app_delta', data: { strip } });
  const after = h.store.getState().data;
  assert.equal(after.strip, strip);
  assert.equal(after.today, before.today, 'a delta for strip touched today');
  assert.equal(after.memory, before.memory);
  // The whole key is replaced, not merged.
  h.sock.onFrame({ role: 'app_delta', data: { today: { date: '2026-03-13' } } });
  assert.deepEqual(h.store.getState().data.today, { date: '2026-03-13' });
});

test('a delta that arrives before any state asks for the state instead', async () => {
  const h = harness();
  await h.sock.start();
  h.sock.onFrame({ role: 'app_delta', data: { strip: {} } });
  assert.equal(h.store.getState().data, null);
  assert.equal(h.sent.filter(f => f.cmd === 'app_state').length, 2);
});

test('app_do resolves with the matching app_done and ignores other ids', async () => {
  const h = harness();
  await h.sock.start();
  const first = h.sock.appDo('end_task', { target: 't42' });
  const second = h.sock.appDo('approve', { id: 'appr:act_c57', scope: 'once' });
  await Promise.resolve();
  const [f1, f2] = h.sent.filter(f => f.cmd === 'app_do');
  assert.equal(f1.action, 'end_task');
  assert.equal(f1.target, 't42');
  assert.notEqual(f1.id, f2.id, 'two requests shared an id');
  assert.equal(f2.target, 'appr:act_c57', 'the action target was lost to the request id');
  assert.equal(f2.scope, 'once');
  h.sock.onFrame({ role: 'app_done', id: 'req-unknown', ok: true, message: 'stray' });
  h.sock.onFrame({ role: 'app_done', id: f2.id, ok: false, message: 'Guard refused: outside the allowed folder.' });
  h.sock.onFrame({ role: 'app_done', id: f1.id, ok: true, message: 'Ending Tidy the Downloads folder in 5 seconds.', undo: 'end_task:t42' });
  assert.deepEqual(await second, { ok: false, message: 'Guard refused: outside the allowed folder.', undo: '', turn: '' });
  assert.deepEqual(await first, { ok: true, message: 'Ending Tidy the Downloads folder in 5 seconds.', undo: 'end_task:t42', turn: '' });
  assert.equal(h.sock.pendingCount(), 0);
});

test('app_do times out after 10 s with a plain reason, and a late answer is dropped', async () => {
  const h = harness();
  await h.sock.start();
  const p = h.sock.appDo('stop', { id: 'turn:1' });
  await Promise.resolve();
  assert.equal(h.timers.at(-1).ms, 10000);
  const id = h.sent.at(-1).id;
  h.fire();
  const res = await p;
  assert.equal(res.ok, false);
  assert.match(res.message, /10 seconds/);
  h.sock.onFrame({ role: 'app_done', id, ok: true, message: 'late' });
  assert.equal(h.sock.pendingCount(), 0);
});

test('app_do fails at once when the frame cannot be sent, and when the link drops', async () => {
  const off = harness({ offline: true });
  const res = await off.sock.appDo('ask', { text: 'hello' });
  assert.equal(res.ok, false);
  assert.match(res.message, /offline/i);

  const h = harness();
  await h.sock.start();
  const p = h.sock.appDo('ask', { text: 'hello' });
  await Promise.resolve();
  h.sock.onLink(false);
  assert.equal((await p).ok, false);
});

test('app_get resolves from app_item and shares one request between callers', async () => {
  const h = harness();
  await h.sock.start();
  const a = h.sock.appGet('memory_file', 'me');
  const b = h.sock.appGet('memory_file', 'me');
  await Promise.resolve();
  assert.equal(h.sent.filter(f => f.cmd === 'app_get').length, 1);
  assert.deepEqual(h.sent.at(-1), { cmd: 'app_get', what: 'memory_file', id: 'me' });
  h.sock.onFrame({ role: 'app_item', what: 'memory_file', id: 'me', data: fixture.items.memory_file.me });
  assert.equal((await a).data.title, 'About you');
  assert.equal((await b).ok, true);
  const missing = h.sock.appGet('task', 'nope');
  await Promise.resolve();
  h.sock.onFrame({ role: 'app_item', what: 'task', id: 'nope', data: null });
  assert.equal((await missing).ok, false);
});

test('app_seen is sent for this window', async () => {
  const h = harness();
  await h.sock.start();
  h.sock.seen();
  assert.deepEqual(h.sent.at(-1), { cmd: 'app_seen', window: 'app', open: true });
});

test('a hidden window says so, so the core does not count it as looked at', async () => {
  const h = harness();
  await h.sock.start();
  h.sock.hidden();
  assert.deepEqual(h.sent.at(-1), { cmd: 'app_seen', window: 'app', open: false });
});

test('app_reply keeps the turn, the text so far, whether it is final and where the turn began', async () => {
  const h = harness();
  await h.sock.start();
  h.sock.onFrame({ role: 'app_reply', turn: 't1', text: 'Your day ', final: false, origin: 'voice' });
  let reply = h.store.getState().reply;
  assert.deepEqual([reply.turn, reply.text, reply.final, reply.origin], ['t1', 'Your day ', false, 'voice']);
  h.sock.onFrame({ role: 'app_reply', turn: 't1', text: 'Your day is on screen.', final: true, origin: 'voice' });
  reply = h.store.getState().reply;
  assert.deepEqual([reply.text, reply.final], ['Your day is on screen.', true]);
});

test('every app_reply is a row of the chat, each turn its own, replaced frame by frame', async () => {
  const { chatStore, CHAT_INITIAL } = await import('../src/app/chatLogic.js');
  chatStore.replace(CHAT_INITIAL);
  const h = harness();
  await h.sock.start();
  h.sock.onFrame({ role: 'app_reply', turn: 'v1', text: 'Your day ', final: false, origin: 'voice' });
  h.sock.onFrame({ role: 'app_reply', turn: 'ph1', text: 'On the phone.', final: true, origin: 'phone' });
  h.sock.onFrame({ role: 'app_reply', turn: 'v1', text: 'Your day is on screen.', final: true, origin: 'voice' });
  const rows = chatStore.getState().local;
  assert.deepEqual(rows.map(r => [r.turn, r.text, r.final, r.origin]), [
    ['v1', 'Your day is on screen.', true, 'voice'], ['ph1', 'On the phone.', true, 'phone']]);
  assert.equal(chatStore.getState().stale, 2, 'each final reply asks the open chat to read the history again');
  chatStore.replace(CHAT_INITIAL);
});

test('app_get chat sends its cursor as the id and hands back the page', async () => {
  const h = harness();
  await h.sock.start();
  const got = h.sock.appGet('chat', '90');
  assert.deepEqual(h.sent.at(-1), { cmd: 'app_get', what: 'chat', id: '90' });
  const data = { session: 's', messages: [{ n: 30, role: 'user', text: 'hi', at: 0, origin: '', turn: '' }], before: 30, more: true, total: 150 };
  h.sock.onFrame({ role: 'app_item', what: 'chat', id: '90', data });
  assert.deepEqual(await got, { ok: true, data, message: '' });
});

test('the fixture carries every top-level key of the core\'s document, also when emptied or stretched', () => {
  const keys = ['at', 'cards', 'health', 'last_seen', 'life', 'memory', 'stage', 'strip', 'today'];
  for (const state of [fixture.state, emptyState(NOW), longState(NOW)]) {
    assert.deepEqual(Object.keys(state).sort(), keys);
    assert.deepEqual(Object.keys(state.strip).sort(), ['away', 'live', 'needs_you']);
    assert.deepEqual(Object.keys(state.today).sort(), ['date', 'events', 'next', 'reminders', 'today3']);
    assert.deepEqual(Object.keys(state.health).sort(), ['checks', 'failures', 'model', 'notes', 'settings', 'voice'], 'the core sends health.model (core/app_state.py _health)');
  }
  assert.ok(longState(NOW).strip.away.length > 100);
  assert.deepEqual(emptyState(NOW).strip, { live: [], needs_you: [], away: [] });
});

test('design mode builds each fixture: normal, empty, long, with the conversation it pages through', () => {
  const normal = buildFixture('1', NOW);
  assert.equal(normal.state.at, NOW);
  assert.equal(normal.make.chat('').messages.length, 10);
  assert.ok(normal.make.memory_graph().nodes.length > 0);
  assert.equal(buildFixture('empty', NOW).make.chat('').total, 0);
  assert.equal(buildFixture('long', NOW).make.chat('').more, true);
});

test('the hash names a view and what is open in it', () => {
  assert.deepEqual(parseHash('#memory/projects%2Facme-website'), { view: 'memory', sel: 'projects/acme-website' });
  assert.deepEqual(parseHash('#nonsense/x'), { view: 'today', sel: '' });
  assert.deepEqual(parseHash('#workshop/x'), { view: 'today', sel: '' }, 'a view this window does not have goes to Today');
  assert.equal(toHash({ view: 'chat', sel: 'app-1a2b' }), '#chat/app-1a2b');
});

test('formatting reads plainly', () => {
  assert.equal(clock(247), '4:07');
  assert.equal(clock(-3), '0:00');
  assert.equal(span(47 * 60), '47 min');
  assert.equal(span(3 * 3600 - 20), '3 h', 'a minute rounded up is carried into the hour');
  assert.equal(span(3600 - 20), '1 h');
  assert.equal(span(2 * 3600 + 15 * 60), '2 h 15 min');
  assert.equal(span(86400 - 20), '1 d');
  const groups = groupByHour([{ at: 3600 * 5 + 10 }, { at: 3600 * 5 + 900 }, { at: 3600 * 9 }]);
  assert.equal(groups.length, 2);
  assert.equal(groups[0].items[0].at, 3600 * 9, 'the newest hour is not first');
});

/* ---- Back on screen after a long time ------------------------------------ */

function rig() {
  const sent = [];
  let now = 1_000_000;
  const transport = { send(frame) { sent.push(frame); return true; }, onFrame() {}, onLink() {}, start() { return true; } };
  const store = createStore({ link: 'ready', error: '', data: { strip: {} } });
  const sock = createAppSocket(transport, store, { setTimeout: () => 0, clearTimeout: () => {}, now: () => now });
  return { sent, sock, tick: ms => { now += ms; } };
}

test('back on screen after a long time away (a sleep), the window asks for the whole state again', () => {
  const { sent, sock, tick } = rig();
  sock.hidden();
  tick(STALE_AFTER_HIDDEN_MS + 1000);
  sock.seen();
  assert.ok(sent.some(f => f.cmd === 'app_state'), 'no state request after a long time hidden');
});

test('a quick look away does not refetch the state', () => {
  const { sent, sock, tick } = rig();
  sock.hidden();
  tick(5000);
  sock.seen();
  assert.equal(sent.filter(f => f.cmd === 'app_state').length, 0);
});
