import assert from 'node:assert/strict';
import test from 'node:test';

import { INITIAL, reduce, sceneOf, directorAction, stageAction, makeText, panelKey, SOFT_MS } from '../src/app/stage/scenes.js';
import { INITIAL as VOICE, reduceVoice } from '../src/app/stage/voice.js';
import { solve, glanceRect, circleHitsRect, rectsHit, RING_TILT } from '../src/app/stage/layout.js';
import { glanceables, worldKey, statusLine } from '../src/app/stage/glance.js';
import { paletteState } from '../src/app/stage/orb/palette.js';
import { LOOKS } from '../src/app/stage/orb/states.js';
import { createAppSocket } from '../src/app/socket.js';
import { createStore } from '../src/app/store.js';
import { sceneStore } from '../src/app/stage/bus.js';
import { voiceStore, feedVoice } from '../src/app/stage/voice.js';

// The agent directing the stage (core/stage.py): the frames, the
// restore from STATE.stage, the reply of a turn from anywhere, and what the
// calm scene and the orb make of real data.

const run = (actions, from = INITIAL) => actions.reduce(reduce, from);
const show = frame => directorAction({ role: 'app_show', ...frame }, 1000);

test('app_show text: a headline and its smaller line, with a clock when it has a ttl, and a soft one when not', () => {
  const a = show({ what: 'text', id: 't1', data: { line: 'Two meetings moved.', sub: 'The review is at 15:00.' }, ttl: 20 });
  assert.deepEqual(a, { type: 'text', text: { id: 't1', line: 'Two meetings moved.', sub: 'The review is at 15:00.', until: 21000 }, now: 1000 });
  // The tool's own fields are read too; with no ttl the headline has no clock of its own.
  assert.deepEqual(show({ what: 'text', text: 'Hello.', sub: '' }).text, { id: '', line: 'Hello.', sub: '', until: 0 });
  assert.equal(show({ what: 'text', data: { line: '  ' } }), null, 'an empty headline was shown');
  const s = reduce(INITIAL, a);
  assert.equal(sceneOf(s), 'conversation', 'a headline alone did not take the stage');
  assert.equal(reduce(s, a), s, 'the same headline again changed the stage');
  assert.equal(reduce(s, { type: 'text-expire', now: 20999 }), s, 'it left before its ttl');
  assert.equal(reduce(s, { type: 'text-expire', now: 21000 }).text, null);
  assert.equal(reduce(s, { type: 'expire', now: 21000 }).text, null);
  // No ttl: it leaves SOFT_MS after it was shown (nobody talking), never "stays".
  const soft = reduce(INITIAL, show({ what: 'text', text: 'Soft.' }));
  assert.equal(soft.text.until, 1000 + SOFT_MS);
  assert.equal(reduce(soft, { type: 'expire', now: 1000 + SOFT_MS - 1 }), soft);
  assert.equal(reduce(soft, { type: 'expire', now: 1000 + SOFT_MS }).text, null, 'a headline with no ttl stayed for good');
  // Without a clock at all (no `now`), nothing is timed.
  assert.equal(reduce(reduce(INITIAL, directorAction({ role: 'app_show', what: 'text', text: 'Stays.' })), { type: 'expire', now: 9e12 }).text.line, 'Stays.');
  assert.equal(reduce(s, { type: 'esc' }).text, null, 'Esc did not put the headline away');
  assert.equal(reduce(s, { type: 'calm' }).text, null);
});

test('app_show with data: the panel carries exactly what app_get would return, and is marked as the agent\'s', () => {
  const data = { id: 't42', goal: 'Tidy the Downloads folder', state: 'running', legs: [] };
  const a = show({ what: 'task', id: 't42', title: 'Tidy the Downloads folder', data });
  assert.equal(a.panel.data, data);
  assert.equal(a.panel.by, 'agent');
  assert.equal(show({ what: 'view', id: 'today', title: 'Today', data: { events: [] } }).panel.data, undefined, 'a view keeps its data in the store, not on the panel');
  const s = reduce(INITIAL, a);
  assert.equal(s.panels[0].data, data);
  // The same task with fresher data replaces the panel; identical data changes nothing.
  assert.equal(reduce(s, a), s);
  const fresher = show({ what: 'task', id: 't42', data: { ...data, state: 'done' } });
  assert.equal(reduce(s, fresher).panels[0].data.state, 'done');
  assert.equal(reduce(s, fresher).panels.length, 1);
});

test('app_clear: one item, or everything the agent put up; what the user opened stays', () => {
  const s = run([
    { type: 'show', panel: { kind: 'view', id: 'life' } },
    show({ what: 'view', id: 'today' }),
    show({ what: 'task', id: 't42' }),
    show({ what: 'text', text: 'Look.' }),
  ]);
  assert.deepEqual(s.panels.map(panelKey), ['task:t42', 'view:today', 'view:life']);
  const one = reduce(s, directorAction({ role: 'app_clear', what: 'view', id: 'today' }));
  assert.deepEqual(one.panels.map(panelKey), ['task:t42', 'view:life']);
  assert.equal(one.text.line, 'Look.');
  assert.equal(reduce(s, directorAction({ role: 'app_clear', what: 'text', id: '' })).text, null);
  const all = reduce(s, directorAction({ role: 'app_clear' }));
  assert.deepEqual(all.panels.map(panelKey), ['view:life'], 'the user’s own panel was cleared with the agent\'s');
  assert.equal(all.text, null);
  assert.equal(reduce(INITIAL, directorAction({ role: 'app_clear' })), INITIAL);
  assert.equal(reduce(s, directorAction({ role: 'app_clear', what: 'view', id: 'nope' })), s);
  // app_scene calm puts everything away, as "that's all" does.
  assert.deepEqual(reduce(s, directorAction({ role: 'app_scene', scene: 'calm' })).panels, []);
});

test('STATE.stage restores what the agent left on stage, newest in front, and leaves the user’s own panels', () => {
  const stage = { scene: 'show', items: [
    { what: 'view', id: 'today', title: 'Today', sub: '', since: 1, on: 'app', card: null },
    { what: 'card', id: 'c1', title: 'Errands', since: 2, on: 'both', card: { type: 'list', title: 'Errands', items: [{ title: 'Pick up the parcel' }] } },
    { what: 'task', id: 't42', title: 'Tidy', since: 3, on: 'notch', card: null },
    { what: 'text', id: 't', title: 'Two meetings moved.', sub: 'The review is at 15:00.', since: 4, on: 'app', card: null },
  ] };
  const mine = reduce(INITIAL, { type: 'show', panel: { kind: 'view', id: 'life' } });
  const s = reduce(mine, stageAction(stage));
  assert.deepEqual(s.panels.map(panelKey), ['card:c1', 'view:today', 'view:life'], 'an overlay-only item was drawn, or the order is wrong');
  assert.equal(s.panels[0].card.title, 'Errands');
  assert.deepEqual([s.text.line, s.text.sub, s.text.until], ['Two meetings moved.', 'The review is at 15:00.', 0]);
  assert.equal(reduce(s, stageAction(stage)), s, 'the same stage again re-drew it');
  // A reconnect to a calm stage takes the agent's things down and keeps the user’s.
  const calm = reduce(s, stageAction({ scene: 'calm', items: [] }));
  assert.deepEqual(calm.panels.map(panelKey), ['view:life']);
  assert.equal(calm.text, null);
  assert.equal(stageAction(undefined), null, 'a document with no stage key cleared the stage');
  assert.equal(stageAction({ scene: 'calm' }), null);
  assert.equal(makeText({ line: '' }), null);
});

test('a need the user answered is held in front while it is carried out, then the next approval comes forward', () => {
  const needs = [{ id: 'a', kind: 'approval' }, { id: 'q:7', kind: 'question' }];
  let s = reduce(INITIAL, { type: 'needs', items: needs });
  assert.equal(s.need, 'a');
  s = reduce(s, { type: 'need-done', done: { id: 'a', kind: 'approval', title: 'Delete it', verb: 'allow', message: 'Allowed once.' } });
  assert.equal(s.need, '');
  assert.deepEqual(s.held, { id: 'a', kind: 'approval', title: 'Delete it', verb: 'allow', message: 'Allowed once.' });
  assert.equal(sceneOf(s), 'needs-you', 'the card left the moment the user answered');
  // The core takes the item off the list: the held card stays, nothing new jumps in over it.
  s = reduce(s, { type: 'needs', items: [needs[1], { id: 'q', kind: 'question' }] });
  assert.equal(s.held.id, 'a');
  assert.equal(s.need, '');
  const waiting = s;
  s = reduce(s, { type: 'need-release' });
  assert.equal(s.held, null);
  assert.equal(s.need, '', 'a question came forward by itself: it waits on the line under the orb');
  assert.equal(sceneOf(s), 'calm');
  // An approval waiting behind it does come forward.
  s = reduce(reduce(waiting, { type: 'needs', items: [needs[1], { id: 'q', kind: 'question' }, { id: 'b', kind: 'approval' }] }), { type: 'need-release' });
  assert.equal(s.need, 'b', 'the next approval did not come forward');
  assert.equal(reduce(INITIAL, { type: 'need-release' }), INITIAL);
  const held = reduce(INITIAL, { type: 'need-done', done: { id: 'a', kind: 'approval', title: 't' } });
  assert.equal(reduce(held, { type: 'esc' }).held, null);
  assert.equal(reduce(held, { type: 'show', panel: { kind: 'view', id: 'today' } }).held, null);
});

test('app_reply drives the conversation for a turn from anywhere', () => {
  // A phone turn: the stage never heard it begin.
  let s = reduceVoice(VOICE, { k: 'answer', turn: 'p1', text: 'Your day ', final: false, origin: 'phone' }, 10);
  assert.deepEqual([s.phase, s.reply, s.replyTurn, s.origin, s.turn], ['replying', 'Your day ', 'p1', 'phone', 1]);
  s = reduceVoice(s, { k: 'answer', turn: 'p1', text: 'Your day is clear.', final: false, origin: 'phone' }, 20);
  assert.equal(s.reply, 'Your day is clear.');
  assert.equal(s.turn, 1, 'a later frame of the same turn began a new exchange');
  const done = reduceVoice(s, { k: 'answer', turn: 'p1', text: 'Your day is clear.', final: true, origin: 'phone' }, 30);
  assert.deepEqual([done.phase, done.endedAt], ['idle', 30]);
  // The next turn starts clean and keeps the last one as "previous".
  const next = reduceVoice(done, { k: 'answer', turn: 'p2', text: 'Sent.', final: true, origin: 'app' }, 40);
  assert.deepEqual([next.turn, next.reply, next.prevReply, next.phase], [2, 'Sent.', 'Your day is clear.', 'idle']);
});

test('app_reply joins the turn the composer or the voice already began, and never steps the text back', () => {
  let s = reduceVoice(VOICE, { k: 'asked', text: 'what is next' }, 1);
  s = reduceVoice(s, { k: 'answer', turn: 't9', text: 'Book the den', final: false, origin: 'app' }, 2);
  assert.deepEqual([s.turn, s.heard, s.reply, s.phase], [1, 'what is next', 'Book the den', 'replying']);
  // Streamed tokens ran ahead; an older whole-so-far frame does not shorten what is on screen.
  s = reduceVoice(s, { k: 'token', delta: 'tist first.' }, 3);
  assert.equal(s.reply, 'Book the dentist first.');
  const same = reduceVoice(s, { k: 'answer', turn: 't9', text: 'Book the dent', final: false, origin: 'app' }, 4);
  assert.equal(same.reply, 'Book the dentist first.');
  // The voice is reading it out: the final frame does not end the turn, the voice does.
  const speaking = reduceVoice(s, { k: 'voice', v: 'speaking' }, 5);
  const fin = reduceVoice(speaking, { k: 'answer', turn: 't9', text: 'Book the dentist first, then Sam.', final: true, origin: 'app' }, 6);
  assert.deepEqual([fin.phase, fin.reply], ['speaking', 'Book the dentist first, then Sam.']);
  assert.equal(reduceVoice(VOICE, { k: 'answer', turn: 'x', text: '', final: false }, 1), VOICE);
});

test('the socket hands the stage its frames, restores STATE.stage, and tells the core the user is looking', async () => {
  const sent = [];
  const transport = { send(f) { sent.push(f); return true; }, onFrame() {}, onLink() {}, start() { return true; } };
  const store = createStore({ link: 'loading', error: '', data: null });
  const sock = createAppSocket(transport, store, { setTimeout: () => 0, clearTimeout: () => {} });
  sceneStore.replace(INITIAL);
  feedVoice({ k: 'reset' });
  const doc = { at: 1, today: { events: [] }, health: { checks: [] }, stage: { scene: 'show', items: [{ what: 'view', id: 'life', title: 'Life', on: 'app', card: null }] } };
  sock.onFrame({ role: 'app_state', data: doc });
  assert.deepEqual(sceneStore.getState().panels.map(panelKey), ['view:life'], 'a reopened window did not draw what was on stage');
  // A view arrives with its part of STATE: the store takes it, the stage shows it.
  sock.onFrame({ role: 'app_show', what: 'view', id: 'today', title: 'Today', data: { events: [{ id: 'e1' }] }, card: null, ttl: 0 });
  assert.equal(store.getState().data.today.events.length, 1);
  assert.equal(panelKey(sceneStore.getState().panels[0]), 'view:today');
  sock.onFrame({ role: 'app_show', what: 'view', id: 'settings', data: { checks: [{ name: 'core', ok: true }] } });
  assert.equal(store.getState().data.health.checks.length, 1, 'settings carries health');
  sock.onFrame({ role: 'app_show', what: 'text', id: 't', data: { line: 'Look at this.', sub: '' }, ttl: 0 });
  assert.equal(sceneStore.getState().text.line, 'Look at this.');
  sock.onFrame({ role: 'app_clear', what: 'view', id: 'today' });
  assert.deepEqual(sceneStore.getState().panels.map(panelKey), ['view:settings', 'view:life']);
  sock.onFrame({ role: 'app_reply', turn: 'v1', text: 'It is on screen.', final: false, origin: 'voice' });
  assert.equal(voiceStore.getState().reply, 'It is on screen.');
  assert.equal(store.getState().reply.final, false);
  sock.onFrame({ role: 'app_scene', scene: 'calm' });
  assert.deepEqual(sceneStore.getState().panels, []);
  assert.equal(sceneStore.getState().text, null);
  sock.seen();
  assert.deepEqual(sent.at(-1), { cmd: 'app_seen', window: 'app', open: true });
  sock.hidden();
  assert.deepEqual(sent.at(-1), { cmd: 'app_seen', window: 'app', open: false });
  // An answer to one of the agent's questions goes back with its target.
  const answered = sock.appDo('answer', { target: 'q:7', answer: 'Notes' });
  assert.deepEqual([sent.at(-1).action, sent.at(-1).target, sent.at(-1).answer], ['answer', 'q:7', 'Notes']);
  sock.onFrame({ role: 'app_done', id: sent.at(-1).id, ok: false, message: 'That question is no longer open.' });
  assert.deepEqual(await answered, { ok: false, message: 'That question is no longer open.', undo: '', turn: '' });
  sceneStore.replace(INITIAL);
  feedVoice({ k: 'reset' });
});

// ── The calm ring ────────────────────────────────────────────────────────

const SIZES = [[836, 600], [1116, 760], [1664, 1000], [2296, 1300]];

test('the ring: time top-left, needs lower-left, event right, next lower-right, today’s three at the bottom, all on one ring', () => {
  for (const [w, h] of SIZES) {
    const l = solve({ w, h, scene: 'calm' });
    const at = Object.fromEntries(l.glance.map(s => [s.id, s]));
    const { cx, cy, r } = l.orb;
    assert.ok(at.clock.x < cx && at.clock.y < cy, `${w}x${h}: the clock is not top-left`);
    assert.ok(at.needs.x < cx && at.needs.y > cy, `${w}x${h}: needs-you is not lower-left`);
    assert.ok(at.event.x > cx && at.event.y < cy, `${w}x${h}: the event is not on the right, above the middle`);
    assert.ok(at.next.x > cx && at.next.y > cy, `${w}x${h}: next is not lower-right`);
    assert.ok(at.three.y > cy + r && Math.abs(at.three.x - cx) < 1 && at.three.side === 'center', `${w}x${h}: today’s three is not under the orb`);
    // One ring: the four side anchors are the same distance from the orb's centre, mirrored.
    const dist = s => Math.hypot(s.x - cx, s.y - cy);
    for (const id of ['clock', 'needs', 'event', 'next']) assert.ok(Math.abs(dist(at[id]) - l.ring) < 0.01, `${w}x${h}: ${id} is off the ring`);
    assert.ok(Math.abs((cx - at.clock.x) - (at.event.x - cx)) < 0.01 && Math.abs(at.clock.y - at.event.y) < 0.01);
    assert.ok(Math.abs((cy - at.clock.y) - (at.needs.y - cy)) < 0.01);
    assert.ok(RING_TILT > 15 && RING_TILT < 35);
    // Nothing touches the orb or its neighbour, and everything is on the stage.
    const rects = l.glance.map(s => ({ id: s.id, ...glanceRect(s) }));
    for (const a of rects) {
      assert.equal(circleHitsRect(cx, cy, r * 1.06, a), false, `${w}x${h}: ${a.id} touches the orb`);
      assert.ok(a.x >= 0 && a.x + a.w <= w && a.y >= 0 && a.y + a.h <= h, `${w}x${h}: ${a.id} leaves the stage`);
      assert.ok(a.w >= 200 || a.id === 'three', `${w}x${h}: ${a.id} has ${a.w}px for its text`);
      for (const b of rects) if (a !== b) assert.equal(rectsHit(a, b), false, `${w}x${h}: ${a.id} overlaps ${b.id}`);
    }
  }
});

test('today\'s three sits in the band under the orb, above the status word, at every size; a state never moves it', () => {
  const three = l => l.glance.find(s => s.id === 'three');
  for (const [w, h] of [[836, 600], [1116, 760], [1664, 1000]]) {
    const calm = solve({ w, h, scene: 'calm' });
    const g = three(calm);
    assert.ok(g, `${w}x${h}: today’s three was dropped`);
    assert.ok(g.y - g.h / 2 >= calm.band.y && g.y + g.h / 2 <= calm.band.y + calm.band.h, `${w}x${h}: today’s three is not in the band`);
    assert.ok(calm.status.y >= g.y + g.h / 2, `${w}x${h}: today’s three sits on the status word`);
    // The solver is not told the orb's state at all: busy or idle is the same layout.
    assert.deepEqual(solve({ w, h, scene: 'calm', busy: true }), calm);
  }
});

const DATA = {
  today: { date: '2026-03-12', next: { line: 'Book the dentist for Thursday at 10:00.', why: 'The earliest slot this week.', by: 'agent' }, events: [], today3: [] },
  strip: { needs_you: [{ id: 'appr:1', kind: 'approval', title: 'x' }] },
  health: { checks: [{ name: 'brain', ok: true, detail: 'ready' }] },
};

test('next is the agent\'s pick, under its name; an empty one fills no slot', () => {
  const next = glanceables(DATA, 1794571200).next;
  assert.deepEqual([next.label, next.value, next.sub], ['Personal Agent’s pick', 'Book the dentist for Thursday at 10:00.', 'The earliest slot this week.']);
  assert.equal(glanceables({ ...DATA, today: { ...DATA.today, next: { line: '', why: '', by: 'agent' } } }, 1794571200).next, undefined, 'an empty slot was filled');
  const g = glanceables(DATA, 1794571200);
  assert.equal(g.needs.accent, true);
  assert.equal(g.needs.value, '1 approval');
  assert.equal(g.event, undefined);
});

test('the orb pulses once when what needs the user changes, and for nothing else', () => {
  const key = worldKey(DATA);
  assert.equal(worldKey({ ...DATA, today: { date: 'x' }, health: {} }), key, 'a delta that did not change it pulsed');
  assert.notEqual(worldKey({ ...DATA, strip: { needs_you: [] } }), key);
  assert.notEqual(worldKey({ ...DATA, strip: { needs_you: [...DATA.strip.needs_you, { id: 'q:1' }] } }), key);
  assert.equal(worldKey(null), '');
  assert.equal(worldKey({}), '', 'before the document arrives there is nothing to compare');
});

test('the orb\'s states keep their own colours and looks; listening and speaking are not idle', () => {
  assert.equal(paletteState('idle'), 'idle');
  assert.equal(paletteState('listening'), 'listening');
  assert.equal(paletteState('speaking'), 'speaking');
  // At rest it breathes visibly; listening grows toward the user and holds still; speaking turns.
  assert.ok(LOOKS.idle.breath >= 0.022 && LOOKS.idle.breath <= 0.035);
  assert.ok(LOOKS.listening.radius >= LOOKS.idle.radius + 0.05);
  assert.ok(LOOKS.listening.spin <= LOOKS.idle.spin / 3);
  assert.ok(LOOKS.speaking.radius < LOOKS.idle.radius && LOOKS.speaking.spin > LOOKS.idle.spin);
});

test('while work is in flight the line under the orb says what it is doing; a failing check says why it cannot answer', () => {
  const live = [{ id: 'job:brief', kind: 'job', title: 'Morning brief', step: 'Reading the calendar' }, { id: 'task:t42', kind: 'task', title: 'Tidy the Downloads folder', step: 'Moving receipts', steps_done: 3, steps_total: 8 }];
  const work = statusLine({ orbState: 'working', voice: VOICE, live, link: 'ready', error: '' });
  assert.equal(`${work.word}${work.join}${work.detail}`, 'working: reading the calendar · Morning brief · 1 more');
  assert.deepEqual(work.open, { kind: 'view', id: 'chat' });
  const one = statusLine({ orbState: 'working', voice: VOICE, live: live.slice(1), link: 'ready', error: '' });
  assert.equal(one.detail, 'moving receipts · Tidy the Downloads folder 3/8');
  const down = statusLine({ orbState: 'error', voice: VOICE, live: [], link: 'ready', error: '', down: { name: 'brain', detail: 'No OpenRouter key in the Keychain.' } });
  assert.deepEqual([down.word, down.detail, down.bad], ['not answering', 'No OpenRouter key in the Keychain.', true]);
  const needs = statusLine({ orbState: 'needs-you', voice: VOICE, live: [], link: 'ready', error: '', needs: [{ id: 'a', kind: 'approval' }, { id: 'q', kind: 'question' }, { id: 'q2', kind: 'question' }] });
  assert.equal(needs.detail, '1 approval · 2 questions');
});
