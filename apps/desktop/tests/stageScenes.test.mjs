// The stage: its scene reducer, its layout solver and the voice reducer that
// turns `app-voice` events into a conversation.
import test from 'node:test';
import assert from 'node:assert/strict';

import { INITIAL, reduce, sceneOf, makePanel, panelKey, isThatsAll, directorAction, PANEL_MAX } from '../src/app/stage/scenes.js';
import { solve, blocks, circleHitsRect, rectsHit, panelColumns, ORB_SHARE, ORB_SHOW, ORB_MIN, ORB_REACH, BAND_H, PANEL_MIN } from '../src/app/stage/layout.js';
import { INITIAL as VOICE, reduceVoice, splitReply } from '../src/app/stage/voice.js';
import { setJsLogSink } from '../src/app/jsLog.js';

const run = (state, ...actions) => actions.reduce(reduce, state);
const view = id => ({ type: 'show', panel: { kind: 'view', id } });
const approval = { id: 'appr:1', kind: 'approval' };
const question = { id: 'q:1', kind: 'question', title: 'Which folder?', options: ['Acme', 'Notes'] };

test('the stage starts calm', () => {
  assert.equal(sceneOf(INITIAL), 'calm');
});

test('showing something pushes the orb aside; newer pushes older', () => {
  let s = run(INITIAL, view('today'));
  assert.equal(sceneOf(s), 'show');
  s = run(s, view('memory'), { type: 'show', panel: { kind: 'task', id: 't42' } });
  assert.deepEqual(s.panels.map(panelKey), ['task:t42', 'view:memory', 'view:today']);
  // Showing what is already there brings it back rather than adding it twice.
  s = run(s, view('today'));
  assert.deepEqual(s.panels.map(panelKey), ['view:today', 'task:t42', 'view:memory']);
  assert.equal(reduce(s, view('today')), s, 'showing the front panel again changed state');
});

test('a chip restores its panel to the front, and a panel can be closed', () => {
  let s = run(INITIAL, view('today'), view('memory'), view('life'));
  s = reduce(s, { type: 'restore', key: 'view:today' });
  assert.deepEqual(s.panels.map(panelKey), ['view:today', 'view:life', 'view:memory']);
  assert.equal(reduce(s, { type: 'restore', key: 'view:today' }), s);
  s = reduce(s, { type: 'close', key: 'view:life' });
  assert.deepEqual(s.panels.map(panelKey), ['view:today', 'view:memory']);
  s = run(s, { type: 'close', key: 'view:today' }, { type: 'close', key: 'view:memory' });
  assert.equal(sceneOf(s), 'calm', 'closing the last panel did not return to calm');
});

test('the stack is bounded', () => {
  let s = INITIAL;
  for (let i = 0; i < PANEL_MAX + 4; i += 1) s = reduce(s, { type: 'show', panel: { kind: 'task', id: `t${i}` } });
  assert.equal(s.panels.length, PANEL_MAX);
  assert.equal(s.panels[0].id, `t${PANEL_MAX + 3}`);
});

test('Esc steps back one thing at a time', () => {
  let s = run(INITIAL, { type: 'talk', on: true }, view('today'), { type: 'composer', open: true });
  s = reduce(s, { type: 'esc' });
  assert.equal(s.composer, false);
  assert.equal(sceneOf(s), 'show');
  s = reduce(s, { type: 'esc' });
  assert.equal(sceneOf(s), 'conversation');
  s = reduce(s, { type: 'esc' });
  assert.equal(sceneOf(s), 'calm');
  assert.equal(reduce(s, { type: 'esc' }), s);
});

test('a need comes to the front when the stage is calm', () => {
  const s = reduce(INITIAL, { type: 'needs', items: [approval] });
  assert.equal(sceneOf(s), 'needs-you');
  assert.equal(s.need, 'appr:1');
  assert.equal(reduce(s, { type: 'needs', items: [approval] }), s, 'the same need arrived twice');
});

test('a need docks as a chip while the user is reading, talking or typing', () => {
  for (const before of [view('today'), { type: 'talk', on: true }, { type: 'composer', open: true }]) {
    const s = run(INITIAL, before, { type: 'needs', items: [approval] });
    assert.equal(s.need, '', `stole the stage after ${before.type}`);
    assert.deepEqual(s.docked, ['appr:1']);
    assert.notEqual(sceneOf(s), 'needs-you');
  }
});

test('a second need waits behind the first; an answered need leaves', () => {
  let s = run(INITIAL, { type: 'needs', items: [approval] }, { type: 'needs', items: [approval, question] });
  assert.equal(s.need, 'appr:1');
  assert.deepEqual(s.docked, ['q:1']);
  s = reduce(s, { type: 'needs', items: [question] });
  assert.equal(s.need, '', 'an answered need stayed in focus');
  assert.equal(sceneOf(s), 'calm');
  s = reduce(s, { type: 'need-focus', id: 'q:1' });
  assert.equal(sceneOf(s), 'needs-you');
  assert.deepEqual(s.docked, []);
  s = reduce(s, { type: 'needs', items: [] });
  assert.equal(sceneOf(s), 'calm');
  assert.deepEqual(s.seen, []);
});

test('"later" and Esc dock a need; it does not come back by itself', () => {
  let s = run(INITIAL, { type: 'needs', items: [approval] }, { type: 'esc' });
  assert.equal(sceneOf(s), 'calm');
  assert.deepEqual(s.docked, ['appr:1']);
  s = reduce(s, { type: 'needs', items: [approval] });
  assert.equal(s.need, '', 'a docked need jumped back');
});

test('showing a panel docks the need in focus; focusing a need clears the panels', () => {
  let s = run(INITIAL, { type: 'needs', items: [approval] }, view('today'));
  assert.equal(sceneOf(s), 'show');
  assert.deepEqual(s.docked, ['appr:1']);
  s = reduce(s, { type: 'need-focus', id: 'appr:1' });
  assert.equal(sceneOf(s), 'needs-you');
  assert.deepEqual(s.panels, []);
});

test('"that\'s all" and app_scene calm put everything away without answering needs', () => {
  let s = run(INITIAL, { type: 'needs', items: [approval] }, { type: 'talk', on: true }, view('today'), { type: 'calm' });
  assert.equal(sceneOf(s), 'calm');
  assert.deepEqual(s.docked, ['appr:1']);
  assert.equal(reduce(s, { type: 'calm' }), s);
  for (const yes of ["that's all", 'Thats all.', 'ok that is all, thanks', 'Thanks, that will be all', 'clear the stage']) assert.equal(isThatsAll(yes), true, yes);
  for (const no of ["that's all I know about Sam", 'send them all', '']) assert.equal(isThatsAll(no), false, no);
});

test('core frames direct the stage', () => {
  assert.deepEqual(directorAction({ role: 'app_scene', scene: 'calm' }), { type: 'calm', by: 'agent' });
  assert.equal(directorAction({ role: 'app_scene', scene: 'party' }), null);
  assert.deepEqual(directorAction({ role: 'app_show', what: 'view', id: 'today', title: 'Today' }), { type: 'show', panel: { kind: 'view', id: 'today', title: '', by: 'agent' } });
  assert.equal(directorAction({ role: 'app_show', what: 'task', id: 't42' }).panel.kind, 'task');
  assert.equal(directorAction({ role: 'app_show', what: 'person', id: 'sam' }), null, 'a kind the core no longer shows');
  const card = { type: 'list', title: 'Ready', items: [{ title: 'Pick up the parcel', extra: 'dropped' }] };
  const shown = directorAction({ role: 'app_show', what: 'card', card }).panel.card;
  // Drawn from the normalised spec (a raw dashboard's tables may come without `numeric`) ...
  assert.deepEqual(shown, { type: 'list', title: 'Ready', items: [{ title: 'Pick up the parcel', sub: '', meta: '', url: '' }] });
  // ... and the same card again is the same object, so a panel shown twice does not draw again.
  assert.equal(directorAction({ role: 'app_show', what: 'card', card }).panel.card, shown);
  assert.equal(directorAction({ role: 'app_show', what: 'card', card: { type: 'list', items: [] } }), null,
    'a card with nothing to draw was put up');
  assert.equal(directorAction({ role: 'app_show', what: 'card' }), null, 'a card frame with no card was accepted');
  assert.equal(directorAction({ role: 'app_show', what: 'rm -rf', id: 'x' }), null);
  assert.equal(directorAction({ role: 'app_show', what: 'task' }), null);
  assert.equal(makePanel({ kind: 'away' }).kind, 'away');
});

test('a card the stage cannot draw is named in the log, once per type', () => {
  const lines = [];
  const before = setJsLogSink(msg => lines.push(msg));
  try {
    assert.equal(directorAction({ role: 'app_show', what: 'card', card: { type: 'hologram', title: 'x' } }), null);
    assert.equal(directorAction({ role: 'app_show', what: 'card', card: { type: 'hologram', title: 'y' } }), null);
    // A known type with nothing to draw is dropped too. (Types are logged once per run: this one
    // must not be used by an earlier test.)
    assert.equal(directorAction({ role: 'app_show', what: 'card', card: { type: 'timeline', items: [] } }), null);
    assert.deepEqual(lines, [
      'stage: dropped a card it cannot draw (type "hologram")',
      'stage: dropped a card it cannot draw (type "timeline")',
    ]);
    // The model writes the type: it is cut short in the log.
    directorAction({ role: 'app_show', what: 'card', card: { type: 'z'.repeat(500) } });
    assert.ok(lines[2].length < 120, lines[2]);
  } finally {
    setJsLogSink(before);
  }
});

// ── Layout ───────────────────────────────────────────────────────────────

// Stage sizes (window less the 64 px rail): the smallest window (900x600), the
// default (1180x760), larger ones, a tall narrow one and a short wide one.
const SIZES = [[836, 600], [900, 600], [1116, 760], [1376, 860], [1664, 1000], [2296, 1300], [836, 1200], [1600, 600]];
const CASES = [
  { scene: 'calm' },
  { scene: 'conversation' },
  { scene: 'conversation', aside: 'text' },
  { scene: 'needs-you', aside: 'need' },
  { scene: 'show', panels: 1 },
  { scene: 'show', panels: 1, wide: true },
  { scene: 'show', panels: 2 },
  { scene: 'show', panels: 3, wide: true },
];
const name = (w, h, c) => `${w}x${h} ${c.scene}${c.aside ? ` ${c.aside}` : ''}${c.panels ? ` ${c.panels}${c.wide ? ' wide' : ''}` : ''}`;

test('the orb is 46% of the shorter side when calm, and talking does not move it', () => {
  for (const [w, h] of SIZES) {
    const calm = solve({ w, h, scene: 'calm' });
    const talk = solve({ w, h, scene: 'conversation' });
    if (h >= 700 || w <= 900) assert.ok(Math.abs(calm.orb.d - ORB_SHARE * Math.min(w, h)) < 0.01, `${w}x${h}: ${calm.orb.d}`);
    assert.equal(calm.orb.cx, w / 2);
    assert.deepEqual(talk.orb, calm.orb, `${w}x${h}: the orb moved when the user started talking`);
    assert.deepEqual(talk.band, calm.band, `${w}x${h}: the band moved`);
  }
});

test('the orb always stays: whole, on the stage, never below 70% of its calm size, in every scene', () => {
  for (const [w, h] of SIZES) {
    for (const c of CASES) {
      const l = solve({ w, h, ...c });
      const { cx, cy, r, scale } = l.orb;
      const label = name(w, h, c);
      assert.ok(scale >= ORB_MIN - 1e-9 && scale <= 1 + 1e-9, `${label}: the orb is at ${Math.round(scale * 100)}%`);
      assert.ok(cx - r * ORB_REACH >= 0 && cx + r * ORB_REACH <= w && cy - r * ORB_REACH >= 0 && cy + r * ORB_REACH <= h, `${label}: the orb leaves the stage`);
    }
  }
});

test('beside a panel the orb stays large and central-ish, not in a corner', () => {
  for (const [w, h] of SIZES) {
    const show = solve({ w, h, scene: 'show', panels: 1 });
    const label = `${w}x${h}`;
    if (!show.below) assert.ok(Math.abs(show.orb.scale - ORB_SHOW) < 1e-9 || show.orb.scale >= ORB_MIN, label);
    // Vertically it sits in the middle of the room, not at the top.
    const room = h - 56 - 24 - 44 - 8;
    if (!show.below) assert.ok(Math.abs(show.orb.cy - (56 + room / 2 - BAND_H / 2)) < room * 0.2, `${label}: the orb is not vertically central (${Math.round(show.orb.cy)})`);
    // Centred in the room the panel leaves, or exactly centred when the panel fits beside a centred orb.
    const col = show.columns[0];
    if (!show.below) {
      const free = col.x - 28;
      assert.ok(show.orb.cx === w / 2 || Math.abs(show.orb.cx - (24 + free) / 2) < 1 || show.orb.cx - show.orb.r * ORB_REACH <= 24.5, `${label}: the orb is neither centred nor centred in its room (${Math.round(show.orb.cx)})`);
    }
  }
  // Wide enough: the orb does not move at all when a panel arrives beside it.
  assert.equal(solve({ w: 1664, h: 1000, scene: 'show', panels: 1 }).orb.cx, 832);
  assert.equal(solve({ w: 2296, h: 1300, scene: 'show', panels: 2 }).orb.cx, 1148);
});

test('nothing overlaps the orb or its transcript band, and nothing leaves the stage, at every size and scene', () => {
  for (const [w, h] of SIZES) {
    for (const c of CASES) {
      const l = solve({ w, h, ...c });
      const { cx, cy, r } = l.orb;
      const label = name(w, h, c);
      assert.ok(l.band && l.status, `${label}: no transcript band under the orb`);
      // The band and the status word sit directly under the orb, centred on it.
      assert.ok(l.band.y >= cy + r * ORB_REACH && l.band.y - (cy + r * ORB_REACH) < 12, `${label}: the band is not right under the orb`);
      assert.ok(Math.abs(l.band.x + l.band.w / 2 - cx) < 0.5 && l.status.y >= l.band.y + l.band.h, `${label}: band or status misplaced`);
      assert.equal(l.band.h, BAND_H);
      for (const b of blocks(l)) {
        assert.equal(circleHitsRect(cx, cy, r * ORB_REACH, b), false, `${label}: ${b.name} overlaps the orb`);
        assert.ok(b.x >= 0 && b.y >= 0 && b.x + b.w <= w + 0.5 && b.y + b.h <= h + 0.5, `${label}: ${b.name} leaves the stage`);
        assert.ok(b.w >= 120 && b.h >= 18, `${label}: ${b.name} is ${Math.round(b.w)}x${Math.round(b.h)}`);
      }
    }
  }
});

test('text blocks and panels do not overlap each other (the band is reserved in every scene)', () => {
  for (const [w, h] of SIZES) {
    for (const c of CASES) {
      const l = solve({ w, h, ...c });
      const list = blocks(l).filter(b => b.name !== 'chips');
      // In calm today's three holds the band; everywhere else the band itself is a block.
      if (c.scene === 'calm') assert.ok(list.some(b => b.name === 'glance:three'));
      else list.push({ name: 'band', ...l.band });
      for (let i = 0; i < list.length; i += 1) {
        for (let j = i + 1; j < list.length; j += 1) {
          if (list[i].name === 'band' && list[j].name === 'band') continue;
          assert.equal(rectsHit(list[i], list[j]), false, `${name(w, h, c)}: ${list[i].name} overlaps ${list[j].name}`);
        }
      }
      // The chips row stays above everything else.
      for (const b of list) assert.ok(b.y >= l.chips.y + l.chips.h, `${name(w, h, c)}: ${b.name} is under the chips`);
    }
  }
});

test('panels: one beside the orb, both sides when two fit, below in a tall narrow window; more than fit become chips', () => {
  assert.equal(panelColumns(PANEL_MIN), 1);
  assert.equal(panelColumns(2 * PANEL_MIN + 16), 2);
  assert.equal(panelColumns(5000), 3);
  const small = solve({ w: 836, h: 600, scene: 'show', panels: 3 });
  assert.equal(small.columns.length, 1);
  assert.ok(small.columns[0].w >= 500, `a panel is too narrow for a view: ${small.columns[0].w}`);
  const mid = solve({ w: 1116, h: 760, scene: 'show', panels: 2, wide: true });
  assert.equal(mid.columns.length, 1);
  assert.ok(mid.columns[0].w >= 660, 'a whole view did not get its wider column');
  const big = solve({ w: 1664, h: 1000, scene: 'show', panels: 2 });
  assert.equal(big.columns.length, 2);
  const [right, left] = big.columns;
  assert.ok(left.x + left.w < big.orb.cx - big.orb.r && big.orb.cx + big.orb.r < right.x, 'the orb is not between its two panels');
  const huge = solve({ w: 2296, h: 1300, scene: 'show', panels: 3 });
  assert.equal(huge.columns.length, 3);
  const tall = solve({ w: 836, h: 1200, scene: 'show', panels: 1, wide: true });
  assert.equal(tall.below, true);
  assert.ok(tall.columns[0].y > tall.status.y + tall.status.h && tall.columns[0].h >= 360);
  assert.equal(solve({ w: 1116, h: 760, scene: 'show', panels: 1 }).below, false);
});

// ── Voice ────────────────────────────────────────────────────────────────

const say = (state, ...events) => events.reduce((s, ev) => reduceVoice(s, ev, 1000), state);

test('a spoken turn walks listening, thinking, working, speaking, idle', () => {
  let s = say(VOICE, { k: 'voice', v: 'listening' });
  assert.equal(s.phase, 'listening');
  assert.equal(s.turn, 1);
  s = say(s, { k: 'partial', text: 'what is' }, { k: 'partial', text: 'what is on' });
  assert.equal(s.partial, 'what is on');
  assert.equal(s.turn, 1, 'a partial started a second turn');
  s = say(s, { k: 'voice', v: 'transcribing' });
  assert.equal(s.phase, 'transcribing');
  s = say(s, { k: 'heard', text: 'What is on today?' });
  assert.equal(s.phase, 'thinking');
  assert.equal(s.partial, '');
  s = say(s, { k: 'ack', text: 'On it.' }, { k: 'stage', text: 'Reading your notes' }, { k: 'stage', text: 'Reading your notes' }, { k: 'stage', text: 'Checking the calendar' });
  assert.equal(s.phase, 'working');
  assert.equal(s.steps, 2, 'a repeated step counted twice');
  assert.equal(s.note, 'On it.');
  s = say(s, { k: 'token', delta: 'You have ', started: true }, { k: 'token', delta: 'four things today.' });
  assert.equal(s.reply, 'You have four things today.');
  assert.equal(s.phase, 'replying');
  s = say(s, { k: 'voice', v: 'speaking' }, { k: 'loop', v: 'thinking' }, { k: 'turn', state: 'completed' });
  assert.equal(s.phase, 'speaking', 'something cut the voice off');
  s = say(s, { k: 'voice', v: 'idle' });
  assert.equal(s.phase, 'idle');
  assert.equal(s.endedAt, 1000);
  assert.equal(s.heard, 'What is on today?');
});

test('the next turn keeps the last one as "previous"', () => {
  let s = say(VOICE, { k: 'heard', text: 'First?' }, { k: 'token', delta: 'One.', started: true }, { k: 'turn', state: 'completed' });
  assert.equal(s.phase, 'idle');
  s = say(s, { k: 'voice', v: 'listening' });
  assert.equal(s.prevHeard, 'First?');
  assert.equal(s.prevReply, 'One.');
  assert.equal(s.heard, '');
  assert.equal(s.reply, '');
  assert.equal(s.turn, 2);
});

test('a typed ask is a turn without a microphone', () => {
  const s = say(VOICE, { k: 'asked', text: 'show me the Acme notes' }, { k: 'token', delta: 'Here.', started: true }, { k: 'turn', state: 'completed' });
  assert.equal(s.heard, 'show me the Acme notes');
  assert.equal(s.reply, 'Here.');
  assert.equal(s.phase, 'idle');
});

test('a mic that opened and heard nothing is not a turn; follow-up and errors', () => {
  let s = say(VOICE, { k: 'voice', v: 'listening' }, { k: 'voice', v: 'idle' });
  assert.equal(s.phase, 'idle');
  s = say(s, { k: 'loop', v: 'idle', following: true });
  assert.equal(s.phase, 'followup');
  s = say(s, { k: 'loop', v: 'idle', following: false });
  assert.equal(s.phase, 'idle');
  s = say(s, { k: 'error', text: 'Claude is at its limit.' });
  assert.equal(s.phase, 'error');
  assert.equal(s.error, 'Claude is at its limit.');
  s = say(s, { k: 'settle' });
  assert.equal(s.phase, 'idle');
  assert.equal(say(VOICE, { k: 'heard', text: 'x' }, { k: 'turn', state: 'failed' }).phase, 'error');
});

test('events that change nothing return the same state', () => {
  const s = say(VOICE, { k: 'heard', text: 'hello' });
  for (const ev of [null, {}, { k: 'nope' }, { k: 'partial', text: '' }, { k: 'heard', text: '' }, { k: 'ack', text: '' }, { k: 'turn', state: 'running' }, { k: 'token', delta: '' }, { k: 'settle' }, { k: 'loop', v: 'thinking' }]) {
    assert.equal(reduceVoice(s, ev, 5), s, JSON.stringify(ev));
  }
});

test('the spoken sentence is found in the reply', () => {
  assert.deepEqual(splitReply('One. Two. Three.', 'Two.'), { before: 'One. ', now: 'Two.', after: ' Three.' });
  assert.deepEqual(splitReply('One. Two is still com', ''), { before: 'One.', now: ' Two is still com', after: '' });
  assert.deepEqual(splitReply('', 'x'), { before: '', now: '', after: '' });
  assert.equal(splitReply('Only one sentence here', '').now, 'Only one sentence here');
});

test('app_show and app_scene frames reach the stage through the app socket', async () => {
  const { createAppSocket } = await import('../src/app/socket.js');
  const { createStore } = await import('../src/app/store.js');
  const { sceneStore, onStageWanted } = await import('../src/app/stage/bus.js');
  sceneStore.replace(INITIAL);
  let wanted = 0;
  const off = onStageWanted(() => { wanted += 1; });
  const sock = createAppSocket({ send: () => true }, createStore({ link: 'ready', error: '', data: {} }));
  sock.onFrame({ role: 'app_show', what: 'task', id: 't42' });
  assert.equal(sceneOf(sceneStore.getState()), 'show');
  assert.equal(sceneStore.getState().panels[0].id, 't42');
  assert.equal(wanted, 1, 'the shell was not asked to bring the stage up');
  sock.onFrame({ role: 'app_show', what: 'nonsense', id: 'x' });
  assert.equal(sceneStore.getState().panels.length, 1);
  sock.onFrame({ role: 'app_scene', scene: 'calm' });
  assert.equal(sceneOf(sceneStore.getState()), 'calm');
  off();
});
