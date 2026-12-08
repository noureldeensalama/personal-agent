// The Chat view's state (src/app/chatLogic.js): the core's history pages, what
// the user said here before the core has it, the live replies of every turn, and the
// rows the view draws from them. Pure: (state, action) -> state; (state, live) -> rows.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  CHAT_INITIAL, reduceChat, chatRows, turnOf, dayLabel, followUps, chatEvent, chatStore, nearBottom,
} from '../src/app/chatLogic.js';

const T = 1794571200; // a fixed moment; only differences matter
const msg = (n, role, text, extra = {}) => ({ n, role, text, at: 0, origin: '', turn: '', ...extra });
const page = (messages, more = false, session = 's1') => ({
  session, messages, before: messages.length ? messages[0].n : 0, more, total: messages.length ? messages[messages.length - 1].n + 1 : 0,
});
const run = (actions, state = CHAT_INITIAL) => actions.reduce(reduceChat, state);
const loaded = (data, page_ = 'latest') => ({ type: 'loaded', page: page_, data });

test('the newest page loads, and an older page goes in front of it without a gap or a repeat', () => {
  let s = run([{ type: 'load', page: 'latest' }]);
  assert.equal(s.status, 'loading');
  s = reduceChat(s, loaded(page([msg(60, 'user', 'hi'), msg(61, 'assistant', 'Hello.')], true)));
  assert.equal(s.status, 'ready');
  assert.deepEqual(s.history.map(r => r.n), [60, 61]);
  assert.equal(s.more, true);
  s = reduceChat(s, { type: 'load', page: 'older' });
  assert.equal(s.older, 'loading');
  s = reduceChat(s, loaded(page([msg(58, 'user', 'a'), msg(59, 'assistant', 'b'), msg(60, 'user', 'hi')], false), 'older'));
  assert.deepEqual(s.history.map(r => r.n), [58, 59, 60, 61]);
  assert.equal(s.more, false);
  assert.equal(s.older, '');
});

test('reloading the newest page keeps the older pages already read; a new session starts over', () => {
  let s = run([loaded(page([msg(10, 'user', 'x'), msg(11, 'assistant', 'y')], true)),
    loaded(page([msg(8, 'user', 'older'), msg(9, 'assistant', 'reply')], false), 'older')]);
  s = reduceChat(s, loaded(page([msg(10, 'user', 'x'), msg(11, 'assistant', 'y'), msg(12, 'user', 'new')], true)));
  assert.deepEqual(s.history.map(r => r.n), [8, 9, 10, 11, 12]);
  assert.equal(s.more, false, 'whether older rows exist is still what the older page said');
  s = reduceChat(s, loaded(page([msg(0, 'user', 'fresh')], false, 's2')));
  assert.deepEqual(s.history.map(r => r.text), ['fresh']);
  assert.equal(s.session, 's2');
});

test('an older page from a session that is gone is dropped', () => {
  const s = run([loaded(page([msg(10, 'user', 'x')], true)), { type: 'load', page: 'older' },
    loaded(page([msg(3, 'user', 'other')], false, 'old-session'), 'older')]);
  assert.deepEqual(s.history.map(r => r.n), [10]);
  assert.equal(s.older, '');
});

test('a failed load says why and keeps what was there', () => {
  let s = run([{ type: 'load', page: 'latest' }, { type: 'failed', page: 'latest', message: 'Personal Agent is offline.' }]);
  assert.equal(s.status, 'error');
  assert.equal(s.error, 'Personal Agent is offline.');
  s = run([loaded(page([msg(1, 'user', 'x')], true)), { type: 'failed', page: 'latest', message: 'busy' }]);
  assert.equal(s.status, 'ready', 'a refresh that fails does not hide the conversation');
  assert.equal(s.error, 'busy');
  s = reduceChat(s, { type: 'failed', page: 'older', message: 'busy' });
  assert.equal(s.older, 'error');
});

test('the user\'s words show at once, then carry the turn the core started, or why they did not go', () => {
  let s = run([loaded(page([msg(0, 'user', 'hi'), msg(1, 'assistant', 'Hello.')]))]);
  s = reduceChat(s, { type: 'asked', id: 'a1', text: 'what is next?', at: T });
  assert.deepEqual(s.local.map(r => [r.role, r.text, r.state]), [['user', 'what is next?', 'sending']]);
  s = reduceChat(s, { type: 'ask-done', id: 'a1', ok: true, turn: 'app-1', message: 'Sent to Personal Agent.' });
  assert.equal(s.local[0].state, 'sent');
  assert.equal(s.local[0].turn, 'app-1');
  s = reduceChat(s, { type: 'asked', id: 'a2', text: 'and then?', at: T + 5 });
  s = reduceChat(s, { type: 'ask-done', id: 'a2', ok: false, message: 'Personal Agent is offline.' });
  assert.deepEqual([s.local[1].state, s.local[1].message], ['failed', 'Personal Agent is offline.']);
  s = reduceChat(s, { type: 'drop', id: 'a2' });
  assert.equal(s.local.length, 1);
});

test('a live reply replaces its text with each frame, never steps back, and a final one asks for the history', () => {
  let s = run([{ type: 'reply', turn: 'app-1', text: 'Two', final: false, origin: 'app', at: T }]);
  s = reduceChat(s, { type: 'reply', turn: 'app-1', text: 'Two things today', final: false, origin: 'app', at: T + 1 });
  assert.equal(s.local.length, 1);
  assert.equal(s.local[0].text, 'Two things today');
  s = reduceChat(s, { type: 'reply', turn: 'app-1', text: 'Two things', final: false, origin: 'app', at: T + 2 });
  assert.equal(s.local[0].text, 'Two things today', 'a frame behind the one shown changes nothing');
  assert.equal(s.stale, 0);
  s = reduceChat(s, { type: 'reply', turn: 'app-1', text: 'Two things today: the lecture and the gym.', final: true, origin: 'app', at: T + 3 });
  assert.equal(s.local[0].final, true);
  assert.equal(s.local[0].text, 'Two things today: the lecture and the gym.');
  assert.equal(s.stale, 1);
  assert.equal(s.local[0].at, T, 'a reply keeps the time it began');
  const same = reduceChat(s, { type: 'reply', turn: 'app-1', text: '', final: false, origin: 'app', at: T + 4 });
  assert.equal(same, s, 'an empty frame is nothing');
});

test('replies from the phone and the voice are rows of their own, with their origin', () => {
  const s = run([
    { type: 'reply', turn: 'v-1', text: 'Done.', final: true, origin: 'voice', at: T },
    { type: 'reply', turn: 'tg-1', text: 'Sent from the phone.', final: false, origin: 'phone', at: T + 1 },
  ]);
  assert.deepEqual(s.local.map(r => [r.turn, r.origin, r.final]), [['v-1', 'voice', true], ['tg-1', 'phone', false]]);
});

test('spoken words are a row too, once', () => {
  let s = run([{ type: 'heard', text: 'what is on today', at: T }]);
  s = reduceChat(s, { type: 'heard', text: 'what is on today', at: T + 1 });
  assert.equal(s.local.length, 1);
  assert.equal(s.local[0].origin, 'voice');
});

test('what the history now holds leaves the local rows: by turn, else by the same words newer than what was held', () => {
  let s = run([loaded(page([msg(0, 'user', 'yes'), msg(1, 'assistant', 'Done.')]))]);
  s = run([
    { type: 'asked', id: 'a1', text: 'yes', at: T },
    { type: 'ask-done', id: 'a1', ok: true, turn: '' },
    { type: 'asked', id: 'a2', text: 'draft it', at: T + 1 },
    { type: 'ask-done', id: 'a2', ok: true, turn: 'app-2' },
    { type: 'reply', turn: 'app-2', text: 'Here it is.', final: true, origin: 'app', at: T + 2 },
    { type: 'reply', turn: 'tg-9', text: 'Phone answer.', final: true, origin: 'phone', at: T + 3 },
    { type: 'asked', id: 'a3', text: 'still sending', at: T + 4 },
  ], s);
  assert.equal(s.local.length, 5);
  // The old "yes" (n 0) is not the new one: only rows from n 2 on can be the user's new words.
  s = reduceChat(s, loaded(page([msg(0, 'user', 'yes'), msg(1, 'assistant', 'Done.'), msg(2, 'user', 'draft it', { turn: 'app-2' }),
    msg(3, 'assistant', 'Here it is.', { turn: 'app-2' })])));
  assert.deepEqual(s.local.map(r => r.text), ['yes', 'Phone answer.', 'still sending']);
  s = reduceChat(s, loaded(page([msg(0, 'user', 'yes'), msg(1, 'assistant', 'Done.'), msg(2, 'user', 'draft it', { turn: 'app-2' }),
    msg(3, 'assistant', 'Here it is.', { turn: 'app-2' }), msg(4, 'user', 'yes'), msg(5, 'assistant', 'Sent.')])));
  assert.deepEqual(s.local.map(r => r.text), ['Phone answer.', 'still sending'], 'a reply from elsewhere and an unsent message stay');
});

test('local rows made before any history was read match only the newest few rows', () => {
  let s = run([{ type: 'asked', id: 'a1', text: 'yes', at: T }, { type: 'ask-done', id: 'a1', ok: true }]);
  const old = Array.from({ length: 20 }, (_, i) => msg(i, i % 2 ? 'assistant' : 'user', i === 0 ? 'yes' : `m${i}`));
  s = reduceChat(s, loaded(page(old)));
  assert.equal(s.local.length, 1, 'an old "yes" twenty rows back is not this one');
});

test('rows: history, then what happened here by time, a day line where the day changes, and nothing for an empty state', () => {
  assert.deepEqual(chatRows(CHAT_INITIAL, [], T), []);
  const day = 86400;
  const s = run([
    loaded(page([msg(0, 'user', 'old'), msg(1, 'assistant', 'older reply'),
      msg(2, 'user', 'yesterday', { at: T - day, origin: 'app', turn: 't1' }), msg(3, 'assistant', 'ok', { at: T - day + 5, turn: 't1' }),
      msg(4, 'user', 'today', { at: T - 60, origin: 'voice', turn: 't2' }), msg(5, 'assistant', 'sure', { at: T - 50, turn: 't2' })])),
    { type: 'reply', turn: 'tg-1', text: 'From the phone.', final: true, origin: 'phone', at: T - 55 },
    { type: 'asked', id: 'a1', text: 'now', at: T },
  ]);
  const rows = chatRows(s, [], T);
  assert.deepEqual(rows.map(r => (r.kind === 'day' ? `— ${r.label}` : r.text)),
    ['old', 'older reply', '— Yesterday', 'yesterday', 'ok', '— Today', 'today', 'From the phone.', 'sure', 'now']);
  const phone = rows.find(r => r.text === 'From the phone.');
  assert.equal(phone.origin, 'phone');
  assert.equal(rows.find(r => r.text === 'now').state, 'sending');
  assert.ok(new Set(rows.map(r => r.key)).size === rows.length, 'every row has its own key');
});

test('a turn that is running is one working row with its step and its Stop, until its reply is final', () => {
  const live = [
    { id: 'turn:app-1', kind: 'turn', title: 'Chat', step: 'Reading mentions', started: T - 12, can_stop: true },
    { id: 'task:t1', kind: 'task', title: 'Research', step: 'x', started: T - 100, can_stop: true },
  ];
  let s = run([{ type: 'asked', id: 'a1', text: 'who is waiting?', at: T - 12 }, { type: 'ask-done', id: 'a1', ok: true, turn: 'app-1' }]);
  let rows = chatRows(s, live, T);
  const work = rows.filter(r => r.kind === 'working');
  assert.equal(work.length, 1, 'a task is not a chat turn');
  assert.deepEqual([work[0].turn, work[0].step, work[0].stop, work[0].started], ['app-1', 'Reading mentions', 'turn:app-1', T - 12]);
  s = reduceChat(s, { type: 'reply', turn: 'app-1', text: 'Three', final: false, origin: 'app', at: T });
  rows = chatRows(s, live, T);
  assert.equal(rows.filter(r => r.kind === 'working').length, 1, 'the step stays under a reply that is still coming');
  assert.equal(rows.find(r => r.role === 'assistant').streaming, true);
  s = reduceChat(s, { type: 'reply', turn: 'app-1', text: 'Three people.', final: true, origin: 'app', at: T + 1 });
  assert.equal(chatRows(s, live, T).filter(r => r.kind === 'working').length, 0);
});

test('words just sent with no turn running yet show that the agent has them; a minute later nothing claims it is working', () => {
  const s = run([{ type: 'asked', id: 'a1', text: 'hello', at: T }, { type: 'ask-done', id: 'a1', ok: true, turn: 'app-9' }]);
  const rows = chatRows(s, [], T + 2);
  assert.deepEqual(rows.filter(r => r.kind === 'working').map(r => [r.step, r.stop]), [['', '']]);
  assert.equal(chatRows(s, [], T + 90).filter(r => r.kind === 'working').length, 0);
});

test('turnOf finds the row a turn id points at: its reply first, else the user\'s words', () => {
  const s = run([loaded(page([msg(0, 'user', 'q', { turn: 't1' }), msg(1, 'assistant', 'a', { turn: 't1' }), msg(2, 'user', 'q2', { turn: 't2' })]))]);
  const rows = chatRows(s, [], T);
  assert.equal(turnOf(rows, 't1').text, 'a');
  assert.equal(turnOf(rows, 't2').text, 'q2');
  assert.equal(turnOf(rows, 'turn:t1').text, 'a', 'a live id names the same turn');
  assert.equal(turnOf(rows, ''), null);
  assert.equal(turnOf(rows, 'nope'), null);
});

test('followUps: what the user said after each reply, so a choice card knows it was answered', () => {
  const s = run([loaded(page([msg(0, 'user', 'pick'), msg(1, 'assistant', 'A or B?'), msg(2, 'user', 'B'), msg(3, 'assistant', 'Done.')]))]);
  const rows = chatRows(s, [], T);
  const { after, before } = followUps(rows);
  assert.equal(after.get(rows[1].key), 'B');
  assert.equal(after.get(rows[3].key), undefined);
  assert.equal(before.get(rows[1].key), 'pick');
});

test('dayLabel and nearBottom', () => {
  assert.equal(dayLabel(T, T), 'Today');
  assert.equal(dayLabel(T - 86400, T), 'Yesterday');
  assert.match(dayLabel(T - 5 * 86400, T), /^[A-Z][a-z]+ \d{1,2} [A-Z][a-z]+$/);
  assert.equal(nearBottom({ scrollTop: 900, clientHeight: 100, scrollHeight: 1040 }), true);
  assert.equal(nearBottom({ scrollTop: 500, clientHeight: 100, scrollHeight: 1040 }), false);
});

test('chatEvent gives an asked row its id and keeps the store', () => {
  chatStore.replace(CHAT_INITIAL);
  const id = chatEvent({ type: 'asked', text: 'hi', at: T });
  assert.match(id, /^a\d+$/);
  assert.equal(chatStore.getState().local[0].id, id);
  chatEvent({ type: 'ask-done', id, ok: true, turn: 'app-1' });
  assert.equal(chatStore.getState().local[0].turn, 'app-1');
  chatStore.replace(CHAT_INITIAL);
});

test('pinAfterScroll: a small move up lets go of the end; a move down near the end holds it again', async () => {
  const { pinAfterScroll } = await import('../src/app/chatLogic.js');
  const box = top => ({ scrollHeight: 2000, clientHeight: 500, scrollTop: top });
  assert.equal(pinAfterScroll(true, 1500, box(1490)), false, '10 px up from the end lets go (it used to hold within 80 px)');
  assert.equal(pinAfterScroll(false, 1400, box(1460)), true, 'down to within 80 px holds again');
  assert.equal(pinAfterScroll(false, 900, box(1000)), false, 'down but far from the end stays free');
  assert.equal(pinAfterScroll(true, 1600, { scrollHeight: 1900, clientHeight: 500, scrollTop: 1400 }), true, 'content shrinking under the end keeps it held');
});
