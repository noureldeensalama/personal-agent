// The stage's own store and the few things the rest of the window may ask of
// it. This file is small on purpose: Shell imports it, and must not pull the
// stage (the orb, the cards) into the first chunk.
import { createStore } from '../store.js';
import { INITIAL, reduce, directorAction, stageAction, panelKey } from './scenes.js';

export const sceneStore = createStore(INITIAL);

function apply(action) {
  const before = sceneStore.getState();
  const after = reduce(before, action);
  if (after !== before) sceneStore.replace(after);
  return [before, after];
}

// The socket registers here (socket.js `connect`): what the user took off the
// stage is said to the core, which keeps the list a reconnect redraws.
let teller = null;
export function setStageTeller(fn) {
  teller = typeof fn === 'function' ? fn : null;
}

/**
 * What `before -> after` took away of the agent's own: [[what, id]] (the user's own panels are nobody else's
 * business). A panel the user pinned is theirs from then on: the core lets go of it too (its ttl no longer clears it).
 */
export function stageLeft(before, after) {
  const still = new Map(after.panels.map(p => [panelKey(p), p]));
  const gone = before.panels.filter(p => p.by === 'agent' && still.get(panelKey(p))?.by !== 'agent').map(p => [p.kind, p.id]);
  if (before.text && !after.text) gone.push(['text', before.text.id || 'text']);
  return gone;
}

/**
 * Something the user did on the stage (a click, a key, their words). When it
 * closes a thing the agent had put up, the core is told with `app_clear`, one
 * frame per thing: its stage must not keep what the user closed, or a
 * reconnect draws it again.
 */
export function stageDo(action, now = Date.now()) {
  // Every clock on the stage runs from the moment it happened (scenes.js "Clocks").
  const [before, after] = apply(action && !action.now ? { ...action, now } : action);
  if (after !== before && teller) {
    for (const [what, id] of stageLeft(before, after)) {
      try { teller(what, id); } catch {}
    }
  }
  return after !== before;
}

/** Show something on the stage: {kind:'view'|'card'|'task'|'away'|'reply', id, card}. */
export function stageShow(panel) {
  return stageDo({ type: 'show', panel });
}

const openers = new Set();
/** Shell listens: something asked for the stage while another view was up. */
export function onStageWanted(fn) {
  openers.add(fn);
  return () => openers.delete(fn);
}

/** A core frame that directs the stage (`app_show`, `app_scene`, `app_clear`). True when it did. */
export function direct(frame, now = Date.now()) {
  const action = directorAction(frame, now);
  if (!action) return false;
  // The core's own frame: applied, never echoed back to it.
  const [before, after] = apply(action);
  const did = after !== before;
  if (action.type === 'show' || action.type === 'text') for (const fn of [...openers]) fn();
  return did;
}

/** STATE.stage, when the window opens or reconnects: what the agent left on stage is drawn again. */
export function restoreStage(stage, now = Date.now()) {
  // Only what is still within its clock comes back (scenes.js `itemUntil`).
  const action = stageAction(stage, now);
  if (!action) return false;
  const [before, after] = apply(action);
  return after !== before;
}

// Remembered across views so ⌘0 returns to the stage as the user left it.
export const STAGE_HASH = '#stage';
export function startsOnStage(hash) {
  const raw = String(hash || '').replace(/^#\/?/, '');
  return raw === '' || raw === 'stage';
}
