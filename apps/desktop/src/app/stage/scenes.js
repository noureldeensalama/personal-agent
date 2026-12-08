// What is on the stage, as one reducer.
//
//   calm          the orb alone, with the time and, when something needs you now, one small line
//   conversation  you or the agent are speaking
//   show          something to look at: it takes the room beside the orb
//   needs-you     an approval or a question to answer, beside the orb
//
// The scene is not stored, it is derived (sceneOf): a need in focus wins (only
// pinned panels can be up with it: they wait as chips), then panels, then
// talk, then calm. That is what makes every transition
// interruptible: there is no "transitioning" state to get stuck in.
//
// Nothing stays beside the orb by itself: cards that never go away crowd the
// orb. Every panel and headline has a clock, and the stage is calm again when
// it runs out:
//   ttl     the agent gave one (`app_show` ttl): it leaves then, whatever happens.
//   soft    the agent's, with no ttl (its `show`, a card in its reply): SOFT_MS
//           after the conversation ends; nothing leaves while anyone is talking.
//   own     one the user opened (a ⌘ key, the palette, "full reply"): OWN_MS
//           after they last touched it.
//   pinned  the user pinned it: no clock. Only its × (or a second Esc) takes it away.
// A new turn of the user's puts the agent's earlier panels away; leaving the
// stage for a view puts everything but the pinned away. `now` (epoch ms) rides on every
// action the window sends (bus.js); an action without one starts no clock.

import { normalizeViewSpec } from '../../cards.js';
import { jsLog } from '../jsLog.js';

export const INITIAL = Object.freeze({
  panels: [], //    newest first; the first `open` are columns, the rest are chips
  need: '', //      the needs-you item in focus
  docked: [], //    needs-you items waiting (the line under the orb counts them)
  seen: [], //      every needs-you id already noticed (so it arrives once)
  urgent: [], //    the waiting ones that are approvals: only these come forward by themselves
  talking: false,
  composer: false,
  text: null, //    a headline the agent set beside the orb: {id, line, sub, until (epoch ms, 0 = no clock running), hard}
  held: null, //    a need the user just answered, kept in front while it is carried out: {id, kind, title, verb, message}
});

export const PANEL_MAX = 6;
/** The agent's panel or headline with no ttl leaves this long after the conversation ends. */
export const SOFT_MS = 90000;
/** A panel the user opened leaves this long after they last touched it. */
export const OWN_MS = 300000;
/** A new turn of the user's puts the agent's panels away, except one shown this recently (it belongs to the new turn). */
export const TURN_GRACE_MS = 4000;
/** What the core kept with no `until` (an older core) is drawn again on a reconnect only this long after it was shown. */
export const KEEP_S = 180;

export function panelKey(p) {
  return `${p.kind}:${p.id || ''}`;
}

/** The agent put it there (the core's `app_show`, or a card in its reply), not the user. */
export const isAgents = p => p.by === 'agent' || p.by === 'reply';

// A card from the core (`app_show`, a kept stage item) is what the model wrote, checked in Python but never shaped
// like the reply's cards: a dashboard of tables may come without `numeric`, and its preview would throw inside
// `.map`. Every card is drawn from the normalised spec. The same
// object gives the same spec back, so a panel shown again is still the same object and nothing re-renders.
const cleaned = new WeakMap();
function cleanCard(raw) {
  if (!raw || typeof raw !== 'object') return null;
  if (!cleaned.has(raw)) {
    const card = normalizeViewSpec(raw);
    if (!card) dropped(raw.type);
    cleaned.set(raw, card);
  }
  return cleaned.get(raw);
}

// A card the agent put up that cannot be drawn would leave no trace: the console names its type, once per type
// so a reconnect that sends it again does not fill the log.
const droppedTypes = new Set();
function dropped(type) {
  const name = String(type ?? '(none)').slice(0, 60);
  if (droppedTypes.has(name) || droppedTypes.size > 50) return;
  droppedTypes.add(name);
  jsLog(`stage: dropped a card it cannot draw (type "${name}")`);
}

/** A panel from loose input (a click, a ⌘ key, a core `app_show` frame), or null. */
export function makePanel(input) {
  if (!input || typeof input !== 'object') return null;
  const kind = String(input.kind || input.what || '');
  if (!['view', 'card', 'task', 'away', 'reply'].includes(kind)) return null;
  const id = String(input.id || (kind === 'card' ? input.card?.title || 'card' : ''));
  if (kind !== 'away' && kind !== 'card' && !id) return null;
  const card = kind === 'card' ? cleanCard(input.card) : null;
  if (kind === 'card' && !card) return null;
  // The whole of a reply the transcript only showed the end of ("full reply ↗").
  if (kind === 'reply' && !String(input.text || '').trim()) return null;
  const panel = { kind, id, title: String(input.title || '') };
  if (kind === 'card') panel.card = card;
  if (kind === 'reply') {
    panel.text = String(input.text).slice(0, 20000);
    panel.heard = String(input.heard || '').slice(0, 600);
    panel.turn = Number(input.turn) || 0;
  }
  // What the core sent with it (exactly what app_get returns), so nothing is asked for twice.
  if (input.data && typeof input.data === 'object' && kind === 'task') panel.data = input.data;
  // Who put it there: the agent's own panels are the ones a restore or an app_clear may take away; a card
  // from the agent's reply is the agent's too (it leaves on the same clock), but the core never knew of it.
  if (input.by === 'agent' || input.by === 'reply') panel.by = input.by;
  return panel;
}

/** A headline from loose input (`app_show` with what "text", or a `stage.items` row), or null. */
export function makeText(input, now = 0) {
  if (!input || typeof input !== 'object') return null;
  const line = String(input.line ?? '').trim().slice(0, 240);
  if (!line) return null;
  const sub = String(input.sub ?? '').trim().slice(0, 320);
  const ttl = Math.max(0, Number(input.ttl) || 0);
  return { id: String(input.id || ''), line, sub, until: ttl > 0 && now > 0 ? now + ttl * 1000 : 0 };
}

export function sceneOf(state) {
  if (state.need || state.held) return 'needs-you';
  if (state.panels.length > 0) return 'show';
  if (state.talking || state.text) return 'conversation';
  return 'calm';
}

const without = (list, value) => (list.includes(value) ? list.filter(x => x !== value) : list);

// ── Clocks ───────────────────────────────────────────────────────────────

/** While anyone is talking a soft clock is held, but never longer than this (a voice phase that never ended). */
export const HOLD_MS = 600000;

/** When a panel or headline with no ttl of its own leaves, from `now` (a headline has no `kind`: it is the agent's). */
function softUntil(p, talking, now) {
  if (!now || p.pinned) return 0;
  if (talking) return now + HOLD_MS;
  return now + (p.kind === undefined || isAgents(p) ? SOFT_MS : OWN_MS);
}

/** The panel with its clock set as it arrives on the stage. A ttl (seconds) is a hard clock. */
function clocked(panel, state, now, ttl = 0) {
  if (!now) return panel;
  if (ttl > 0) return { ...panel, at: now, until: now + ttl * 1000, hard: true };
  return { ...panel, at: now, until: softUntil(panel, state.talking, now) };
}

/** The headline with its clock: its ttl's, else a soft one. */
function clockedText(text, state, now) {
  if (!text) return text;
  if (text.until > 0) return { ...text, hard: true };
  return now ? { ...text, until: softUntil(text, state.talking, now) } : text;
}

/** The earliest moment something on the stage leaves by itself (epoch ms), or 0 when nothing has a clock. */
export function nextExpiry(state) {
  let at = 0;
  const take = u => { if (u > 0 && (!at || u < at)) at = u; };
  for (const p of state.panels) if (!p.pinned) take(p.until || 0);
  if (state.text) take(state.text.until || 0);
  return at;
}

const expired = (thing, now) => !!thing && !thing.pinned && thing.until > 0 && thing.until <= now;

/** Hold (talking) or restart (not) every soft clock: nothing on the stage leaves while anyone is talking. */
function retime(state, talking, now) {
  if (!now) return state;
  let changed = false;
  const panels = state.panels.map(p => {
    if (p.hard || p.pinned || !(p.until > 0)) return p;
    const until = softUntil(p, talking, now);
    if (until === p.until) return p;
    changed = true;
    return { ...p, until };
  });
  let text = state.text;
  if (text && !text.hard && text.until > 0) {
    const until = softUntil(text, talking, now);
    if (until !== text.until) { text = { ...text, until }; changed = true; }
  }
  return changed ? { ...state, panels, text } : state;
}

// ── The reducer ──────────────────────────────────────────────────────────

export function reduce(state, action) {
  const now = Number(action?.now) || 0;
  switch (action.type) {
    case 'show': {
      const made = makePanel(action.panel);
      if (!made) return state;
      const key = panelKey(made);
      // Newer pushes older aside; showing something already there brings it back to the front.
      const rest = state.panels.filter(p => panelKey(p) !== key);
      const front = state.panels[0];
      const ttl = Math.max(0, Number(action.ttl) || 0);
      // What the user pinned stays theirs, and pinned, when it is shown again.
      const had = state.panels.find(p => panelKey(p) === key);
      const panel = had?.pinned ? { ...made, by: undefined, pinned: true, at: had.at, until: 0 } : clocked(made, state, now, ttl);
      if (panel.by === undefined) delete panel.by;
      if (panel.at === undefined) delete panel.at;
      // The same thing again, with the same clock, changes nothing (a later show restarts the clock).
      const same = front && panelKey(front) === key && front.card === panel.card && front.text === panel.text && (!made.data || front.data === made.data)
        && front.by === panel.by && front.until === panel.until && !!front.hard === !!panel.hard;
      if (same && rest.length === state.panels.length - 1) return state;
      const next = { ...state, panels: [panel, ...rest].slice(0, PANEL_MAX), composer: false, held: null };
      // The user chose to look at something: a need in focus steps down to a chip.
      if (state.need) { next.docked = [state.need, ...without(state.docked, state.need)]; next.need = ''; }
      return next;
    }
    case 'restore': {
      // A chip back to the front. Over a need in focus (only a pinned panel waits as a chip then), the need docks.
      const at = state.panels.findIndex(p => panelKey(p) === action.key);
      if (at < 0 || (at === 0 && !state.need && !state.held)) return state;
      const picked = touched(state.panels[at], now);
      const panels = [picked, ...state.panels.filter((_, i) => i !== at)];
      const next = { ...state, panels, held: null };
      if (state.need) { next.docked = [state.need, ...without(state.docked, state.need)]; next.need = ''; }
      return next;
    }
    case 'close': {
      const panels = state.panels.filter(p => panelKey(p) !== action.key);
      return panels.length === state.panels.length ? state : { ...state, panels };
    }
    case 'touch': {
      // The user is reading it (the pointer moved over it, a scroll or click in it): its soft clock starts again.
      const at = state.panels.findIndex(p => panelKey(p) === action.key);
      if (at < 0) return state;
      const p = touched(state.panels[at], now);
      if (p === state.panels[at]) return state;
      const panels = state.panels.slice();
      panels[at] = p;
      return { ...state, panels };
    }
    case 'pin': {
      // A pinned panel is the user's: no clock, and the agent's calm, clear and restore leave it alone.
      const at = state.panels.findIndex(p => panelKey(p) === action.key);
      if (at < 0) return state;
      const p = state.panels[at];
      const on = action.on === undefined ? !p.pinned : !!action.on;
      if (!!p.pinned === on) return state;
      const { by: _by, pinned: _pinned, hard: _hard, ...rest } = p;
      const next = on ? { ...rest, pinned: true, until: 0 } : { ...rest, until: now ? now + OWN_MS : 0 };
      const panels = state.panels.slice();
      panels[at] = next;
      return { ...state, panels };
    }
    case 'expire':
    case 'text-expire': {
      // Whatever's clock ran out leaves (a ttl'd panel is cleared by the core too; whichever comes first).
      const panels = state.panels.filter(p => !expired(p, now));
      const text = expired(state.text, now) ? null : state.text;
      if (panels.length === state.panels.length && text === state.text) return state;
      return { ...state, panels, text };
    }
    case 'turn': {
      // The user began a new turn: what the agent put up for the last one steps back. Their own panels and pins stay.
      const old = p => isAgents(p) && !p.pinned && !(now && p.at && now - p.at < TURN_GRACE_MS);
      const panels = state.panels.filter(p => !old(p));
      const text = state.text && !(now && state.text.at && now - state.text.at < TURN_GRACE_MS) ? null : state.text;
      if (panels.length === state.panels.length && text === state.text) return state;
      return { ...state, panels, text };
    }
    case 'leave': {
      // The user went to a view: the stage they come back to is calm. A pinned panel waits; a need in focus docks.
      const panels = state.panels.filter(p => p.pinned);
      const docked = state.need ? [state.need, ...without(state.docked, state.need)] : state.docked;
      if (panels.length === state.panels.length && !state.need && !state.composer && !state.text && !state.held) return state;
      return { ...state, panels, need: '', docked, composer: false, text: null, held: null };
    }
    case 'calm': {
      // "That's all" (the user's): everything steps back, pins too. The agent's calm (`app_scene calm`) leaves the
      // user's pins. Needs are not answered, only docked.
      const panels = action.by === 'agent' ? state.panels.filter(p => p.pinned) : [];
      if (panels.length === state.panels.length && !state.need && !state.composer && !state.talking && !state.text && !state.held) return state;
      return { ...state, panels, need: '', docked: state.need ? [state.need, ...without(state.docked, state.need)] : state.docked, composer: false, talking: false, text: null, held: null };
    }
    case 'text': {
      // A headline beside the orb. The same line again changes nothing but its clock.
      const text = action.text;
      if (!text || !text.line) return state;
      const had = state.text;
      if (!now && had && had.line === text.line && had.sub === text.sub && had.until === text.until) return state;
      if (had && had.line === text.line && had.sub === text.sub && had.until === text.until && text.until > 0) return state;
      return { ...state, text: { ...clockedText(text, state, now), ...(now ? { at: now } : {}) } };
    }
    case 'clear': {
      // `app_clear`: one thing the agent put up leaves, or (with no `what`) all of it. The user's panels and pins stay.
      const what = String(action.what || '');
      if (!what) {
        const panels = state.panels.filter(p => p.by !== 'agent');
        if (panels.length === state.panels.length && !state.text) return state;
        return { ...state, panels, text: null };
      }
      if (what === 'text') return state.text ? { ...state, text: null } : state;
      const key = `${what}:${action.id || ''}`;
      const panels = state.panels.filter(p => p.pinned || (action.id ? panelKey(p) !== key : !(p.kind === what && p.by === 'agent')));
      return panels.length === state.panels.length ? state : { ...state, panels };
    }
    case 'stage': {
      // STATE.stage when the window opens or reconnects: what the agent has on screen, oldest first.
      // It replaces the agent's own panels and headline; what the user opened or pinned is left alone. With
      // `now`, only what is still within its clock comes back, with the clock it has left.
      const items = Array.isArray(action.items) ? action.items : [];
      const had = state.panels.filter(p => p.by === 'agent');
      const theirs = [];
      let text = null;
      for (const item of items) {
        if (!item || item.on === 'notch') continue; // shown only on the core's overlay, not in this window
        const left = itemUntil(item, now);
        if (left < 0) continue;
        if (item.what === 'text') {
          const t = makeText({ id: item.id, line: item.title, sub: item.sub });
          if (t) text = restoreClock(t, item, left, state, now);
          continue;
        }
        const panel = makePanel({ kind: item.what, id: item.id, title: item.what === 'view' ? '' : item.title, card: item.card, by: 'agent' });
        if (!panel) continue;
        // What is already drawn (with its data and its clock) stays the same object: nothing re-renders.
        const key = panelKey(panel);
        if (state.panels.some(p => p.pinned && panelKey(p) === key)) continue;
        theirs.unshift(had.find(h => panelKey(h) === key) || restoreClock(panel, item, left, state, now));
      }
      const keys = new Set(theirs.map(panelKey));
      const ordered = [...theirs, ...state.panels.filter(p => p.by !== 'agent' && !keys.has(panelKey(p)))].slice(0, PANEL_MAX);
      const same = ordered.length === state.panels.length && ordered.every((p, i) => p === state.panels[i]);
      const sameText = (state.text?.line || '') === (text?.line || '') && (state.text?.sub || '') === (text?.sub || '');
      if (same && sameText) return state;
      return { ...state, panels: same ? state.panels : ordered, text: sameText ? state.text : text };
    }
    case 'talk': {
      const on = !!action.on;
      if (state.talking === on) return state;
      return retime({ ...state, talking: on }, on, now);
    }
    case 'composer':
      return state.composer === !!action.open ? state : { ...state, composer: !!action.open };
    case 'needs': {
      // The store's needs-you list changed. Only an approval comes to the front by itself (the agent is waiting
      // on it, and it runs out), and only while the user is not reading, talking or typing. A question waits:
      // the line under the orb counts it and opens it. One that was answered leaves.
      const rows = (action.items || []).filter(n => n && (n.kind === 'approval' || n.kind === 'question'));
      const ids = rows.map(n => n.id);
      const urgent = rows.filter(n => n.kind === 'approval').map(n => n.id);
      const live = new Set(ids);
      const fresh = ids.filter(id => !state.seen.includes(id));
      let need = live.has(state.need) ? state.need : '';
      let docked = state.docked.filter(id => live.has(id));
      const busy = state.panels.length > 0 || state.talking || state.composer || !!state.held;
      for (const id of fresh) {
        if (id === need) continue;
        if (!need && !busy && action.focus !== false && urgent.includes(id)) need = id;
        else docked = [...docked, id];
      }
      const seen = state.seen.filter(id => live.has(id)).concat(fresh);
      const sameUrgent = urgent.length === (state.urgent || []).length && urgent.every((id, i) => id === state.urgent[i]);
      if (need === state.need && fresh.length === 0 && docked.length === state.docked.length && seen.length === state.seen.length && sameUrgent) return state;
      return { ...state, need, docked, seen, urgent: sameUrgent ? state.urgent || [] : urgent };
    }
    case 'need-focus': {
      if (!action.id || state.need === action.id) return state;
      const docked = without(state.docked, action.id);
      return { ...state, need: action.id, docked: state.need ? [state.need, ...docked] : docked, panels: state.panels.filter(p => p.pinned), composer: false, held: null };
    }
    case 'need-done': {
      // The user answered it: it stays in front, as what it became, until it is carried out.
      const d = action.done;
      if (!d || !d.id) return state;
      return { ...state, held: { id: d.id, kind: d.kind || '', title: String(d.title || ''), verb: d.verb || '', message: String(d.message || '') }, need: state.need === d.id ? '' : state.need, docked: without(state.docked, d.id) };
    }
    case 'need-release': {
      if (!state.held) return state;
      // The next approval waiting comes forward by itself; a question waits on the line.
      const first = state.docked.find(id => (state.urgent || []).includes(id));
      const free = state.panels.length === 0 && !state.talking && !state.composer && !state.need;
      return free && first && action.next !== false ? { ...state, held: null, need: first, docked: without(state.docked, first) } : { ...state, held: null };
    }
    case 'need-later': {
      if (!state.need) return state;
      return { ...state, docked: [state.need, ...without(state.docked, state.need)], need: '' };
    }
    case 'esc': {
      // One Esc, one step back: the composer, then what is not pinned, then the pinned too.
      if (state.composer) return { ...state, composer: false };
      if (state.panels.length > 0) {
        const pinned = state.panels.filter(p => p.pinned);
        return { ...state, panels: pinned.length < state.panels.length ? pinned : [] };
      }
      if (state.held) return { ...state, held: null };
      if (state.need) return reduce(state, { type: 'need-later' });
      if (state.talking || state.text) return { ...state, talking: false, text: null };
      return state;
    }
    default:
      return state;
  }
}

/** The panel after the user touched it: a running soft clock starts again. A ttl, a pin, or a held clock do not move. */
function touched(p, now) {
  if (!now || p.hard || p.pinned || !(p.until > 0)) return p;
  const until = now + (isAgents(p) ? SOFT_MS : OWN_MS);
  return until > p.until ? { ...p, until } : p;
}

/**
 * When a `stage.items` row leaves (epoch ms): its `until` (the core's ttl, or its default for one without),
 * else KEEP_S after it was shown (an older core). -1 when that has passed; 0 when there is no `now` to tell.
 */
export function itemUntil(item, now) {
  if (!now) return 0;
  const until = Number(item.until) || 0;
  const since = Number(item.since) || 0;
  const end = until > 0 ? until * 1000 : since > 0 ? (since + KEEP_S) * 1000 : 0;
  if (!end) return 0;
  return end <= now ? -1 : end;
}

/** A restored panel or headline's clock: what its ttl has left, or a soft clock no later than the core's. */
function restoreClock(thing, item, left, state, now) {
  if (!now) return thing;
  if (Number(item.ttl) > 0 && left > 0) return { ...thing, at: now, until: left, hard: true };
  const soft = softUntil(thing, state.talking, now);
  return { ...thing, at: now, until: soft && left > 0 ? Math.min(soft, left) : soft };
}

/** The user's way of saying "put it all away". */
export function isThatsAll(text) {
  return /^\s*(ok(ay)?[, ]+)?(thanks?[, ]+|thank you[, ]+)?(that'?s all|that is all|that will be all|that'?ll be all|clear the (stage|screen)|close (it|that|everything))( for now)?(,? thanks?|,? thank you)?[.! ]*$/i.test(String(text || ''));
}

/** A core frame that directs the stage, as a reducer action (or null). */
export function directorAction(frame, now = 0) {
  if (!frame || typeof frame !== 'object') return null;
  if (frame.role === 'app_scene') return frame.scene === 'calm' ? { type: 'calm', by: 'agent' } : null;
  if (frame.role === 'app_clear') return { type: 'clear', what: String(frame.what || ''), id: String(frame.id || '') };
  if (frame.role === 'app_show') {
    const ttl = Math.max(0, Number(frame.ttl) || 0);
    if (frame.what === 'text') {
      const text = makeText({ id: frame.id, line: frame.data?.line ?? frame.text ?? frame.title, sub: frame.data?.sub ?? frame.sub, ttl }, now);
      return text ? { type: 'text', text, ...(now ? { now } : {}) } : null;
    }
    // A view's title is its own name; the core's title is kept for a task or a card.
    const panel = makePanel({ kind: frame.what, id: frame.id, card: frame.card, title: frame.what === 'view' ? '' : frame.title, data: frame.data, by: 'agent' });
    if (!panel) return null;
    const action = { type: 'show', panel };
    if (ttl > 0) action.ttl = ttl;
    if (now) action.now = now;
    return action;
  }
  return null;
}

/** STATE.stage as a reducer action (or null when the document carries none). */
export function stageAction(stage, now = 0) {
  if (!stage || typeof stage !== 'object' || !Array.isArray(stage.items)) return null;
  const action = { type: 'stage', items: stage.scene === 'calm' ? [] : stage.items };
  if (now) action.now = now;
  return action;
}
