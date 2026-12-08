// A live turn's step plan (src/app/turnPlan.js): the core's `turn_plan`
// frames held by turn, the line the strip shows, the
// summary a finished turn folds to, and the socket handing the frames over.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  PLAN_INITIAL, cleanItems, currentStep, notePlan, planLine, planStore, planSummary, planTurn, reducePlan,
} from '../src/app/turnPlan.js';
import { createStore } from '../src/app/store.js';
import { createAppSocket } from '../src/app/socket.js';

const ITEMS = [
  { text: 'Read the three pricing pages', state: 'done' },
  { text: 'Compare fees', state: 'doing' },
  { text: 'Write it up', state: 'todo' },
];
const frame = (extra = {}) => ({ role: 'turn_plan', turn: 'app-1', session: 's', items: ITEMS, at: 100, done: false, content: '', ...extra });
const run = (frames, state = PLAN_INITIAL) => frames.reduce(reducePlan, state);

test('a plan is held by its turn and replaced whole by the next frame', () => {
  let s = run([frame()]);
  assert.deepEqual(s.turns['app-1'].items, ITEMS);
  assert.equal(s.turns['app-1'].done, false);
  const moved = [ITEMS[0], { ...ITEMS[1], state: 'done' }, { ...ITEMS[2], state: 'doing' }];
  s = reducePlan(s, frame({ items: moved }));
  assert.deepEqual(s.turns['app-1'].items.map(i => i.state), ['done', 'done', 'doing']);
  assert.equal(reducePlan(s, frame({ items: moved })), s, 'the same plan again changes nothing');
  assert.equal(reducePlan(s, { role: 'turn_plan', turn: '', items: ITEMS }), s, 'no turn, nothing held');
  assert.equal(reducePlan(s, { role: 'app_reply', turn: 'app-1' }), s);
});

test('the closing frame finishes the plan, keeps its items when it carries none, and a late live frame never reopens it', () => {
  let s = run([frame(), frame({ done: true, items: [] })]);
  assert.equal(s.turns['app-1'].done, true);
  assert.deepEqual(s.turns['app-1'].items, ITEMS);
  assert.equal(reducePlan(s, frame()), s);
  assert.equal(reducePlan(PLAN_INITIAL, frame({ done: true, items: [] })), PLAN_INITIAL, 'nothing to finish');
});

test('the strip\'s "turn:" id finds the same plan, and only the newest thirty turns are kept', () => {
  assert.equal(planTurn('turn:app-1'), 'app-1');
  let s = PLAN_INITIAL;
  for (let i = 0; i < 35; i += 1) s = reducePlan(s, frame({ turn: `t${i}` }));
  assert.equal(s.order.length, 30);
  assert.equal(s.turns.t0, undefined);
  assert.ok(s.turns.t34);
});

test('items are cleaned: words squeezed, an unknown state is still to do, empty ones dropped', () => {
  assert.deepEqual(cleanItems([{ text: '  Read\n the   page ', state: 'later' }, { text: '' }, 'x', null, { state: 'done' }]),
    [{ text: 'Read the page', state: 'todo' }]);
  assert.equal(cleanItems([{ text: 'y'.repeat(500) }])[0].text.length, 200);
  assert.deepEqual(cleanItems(null), []);
});

test('the line for the strip and the summary for a finished turn', () => {
  assert.deepEqual(currentStep(ITEMS), { n: 2, of: 3, text: 'Compare fees' });
  assert.equal(planLine(ITEMS), 'step 2 of 3: Compare fees');
  assert.equal(planLine(ITEMS.map(i => ({ ...i, state: 'todo' }))), 'step 1 of 3: Read the three pricing pages');
  assert.equal(planLine(ITEMS.map(i => ({ ...i, state: 'done' }))), '3 steps ✓');
  assert.equal(planSummary([{ text: 'one', state: 'done' }]), '1 step ✓');
  assert.equal(planSummary([ITEMS[0], { ...ITEMS[1], state: 'failed' }, ITEMS[2]]), '1 of 3 steps done · 1 failed');
  assert.equal(planSummary([]), '');
  assert.equal(currentStep([{ text: 'a', state: 'done' }, { text: 'b', state: 'failed' }]), null);
});

test('the socket hands every turn_plan frame to the plan store', () => {
  planStore.replace(PLAN_INITIAL);
  let onFrame = () => {};
  const transport = { send: () => true, onFrame: cb => { onFrame = cb; }, onLink() {}, start: () => true };
  const sock = createAppSocket(transport, createStore({ link: 'loading', error: '', data: null }), { stage: false, chat: false });
  (sock.onFrame || onFrame)(frame({ turn: 'turn-9' }));
  assert.deepEqual(planStore.getState().turns['turn-9'].items, ITEMS);
  notePlan(frame({ turn: 'turn-9', done: true }));
  assert.equal(planStore.getState().turns['turn-9'].done, true);
  planStore.replace(PLAN_INITIAL);
});
