// A live turn's step plan, as the core pushes it:
//
//   {"role": "turn_plan", "turn": "app-0123456789ab", "session": "…",
//    "items": [{"text": "Compare fees", "state": "todo|doing|done|failed"}],
//    "at": 1794484957, "done": false, "content": "step 2 of 5: Compare fees"}
//
// one frame each time the agent updates its plan (its `todo` tool), and one
// more with `done: true` when the turn ends. Held here by turn id: the Chat view
// draws it under the running turn and keeps it, folded, on the finished one; the
// strip's Now row says which step is on. Pure apart from the store at the end.
import { createStore, useStore } from './store.js';

export const PLAN_STATES = Object.freeze(['todo', 'doing', 'done', 'failed']);
const KEEP = 30; //       turns whose plans are held, the newest
const ITEMS_MAX = 30;
const TEXT_MAX = 200;

export const PLAN_INITIAL = Object.freeze({ turns: Object.freeze({}), order: Object.freeze([]) });

const str = v => (typeof v === 'string' ? v : '');

/** A turn id as the reply frames name it (the strip's live ids carry "turn:" in front). */
export function planTurn(id) {
  return str(id).replace(/^turn:/, '');
}

/** The plan's items as drawn: words, and one of the four states (an unknown one is still to do). */
export function cleanItems(items) {
  const out = [];
  for (const item of Array.isArray(items) ? items : []) {
    if (!item || typeof item !== 'object') continue;
    const text = str(item.text).replace(/\s+/g, ' ').trim().slice(0, TEXT_MAX);
    if (!text) continue;
    out.push({ text, state: PLAN_STATES.includes(item.state) ? item.state : 'todo' });
    if (out.length >= ITEMS_MAX) break;
  }
  return out;
}

/** The step on now, {n, of, text}: the one being done, else the first still to do; null when none is. */
export function currentStep(items) {
  const list = Array.isArray(items) ? items : [];
  let at = list.findIndex(i => i.state === 'doing');
  if (at < 0) at = list.findIndex(i => i.state === 'todo');
  return at < 0 ? null : { n: at + 1, of: list.length, text: list[at].text };
}

/** How a plan came out, in a few words: "6 steps ✓", "4 of 6 steps done · 1 failed". */
export function planSummary(items) {
  const list = Array.isArray(items) ? items : [];
  const total = list.length;
  if (!total) return '';
  const done = list.filter(i => i.state === 'done').length;
  const failed = list.filter(i => i.state === 'failed').length;
  if (done === total) return `${total} step${total === 1 ? '' : 's'} ✓`;
  return `${done} of ${total} steps done${failed ? ` · ${failed} failed` : ''}`;
}

/** The strip's line for a live turn: "step 3 of 6: Draft replies", or the summary when no step is on. */
export function planLine(items) {
  const step = currentStep(items);
  return step ? `step ${step.n} of ${step.of}: ${step.text}` : planSummary(items);
}

const sameItems = (a, b) => a.length === b.length && a.every((x, i) => x.text === b[i].text && x.state === b[i].state);

/** One `turn_plan` frame onto the held plans. Returns the same object when nothing changed. */
export function reducePlan(state, frame) {
  if (!frame || typeof frame !== 'object' || frame.role !== 'turn_plan') return state;
  const turn = planTurn(frame.turn);
  if (!turn) return state;
  const had = state.turns[turn];
  const done = frame.done === true;
  if (had && had.done && !done) return state; // a live frame that arrives after the turn closed never reopens it
  const items = cleanItems(frame.items);
  // A closing frame may carry no items: the last plan stays, now finished.
  const kept = items.length ? items : had ? had.items : [];
  if (!kept.length) return state;
  if (had && had.done === done && sameItems(had.items, kept)) return state;
  const plan = { turn, items: kept, done, at: Number.isFinite(Number(frame.at)) ? Number(frame.at) : 0, session: str(frame.session) };
  let order = [...state.order.filter(t => t !== turn), turn];
  const turns = { ...state.turns, [turn]: plan };
  while (order.length > KEEP) {
    delete turns[order[0]];
    order = order.slice(1);
  }
  return { turns, order };
}

export const planStore = createStore(PLAN_INITIAL);

/** A `turn_plan` frame (socket.js). */
export function notePlan(frame) {
  const before = planStore.getState();
  const after = reducePlan(before, frame);
  if (after !== before) planStore.replace(after);
}

/** The plan held for a turn (a bare id or the strip's "turn:" id), or null. */
export function usePlan(turn) {
  const id = planTurn(turn);
  return useStore(planStore, s => (id && s.turns[id]) || null);
}
