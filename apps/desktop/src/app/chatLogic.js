// The Chat view's state, apart from the view so it can be fed from anywhere in
// the window and tested without a DOM.
//
// Three sources make the conversation:
//   history  the core's pages of the agent's session (`app_get chat`): what
//            stays. Rows {n, role, text, at, origin, turn, cut}.
//   local    what happened in this window since the history was last read: the
//            user's words the moment they are sent (ask.js), spoken words (the voice
//            feed's `heard`), and each live turn's reply from `app_reply` (the
//            whole text so far, replaced, never appended). A local row leaves as
//            soon as the history holds it.
//   live     the strip's running turns (STATE.strip.live): the working row, its
//            step and its Stop.
//
// The reducer is pure and returns the same object when nothing changed.
import { createStore } from './store.js';
import { onVoiceEvent } from './stage/voice.js';
import { assistantName } from './assistant.js';

export const CHAT_INITIAL = Object.freeze({
  status: 'idle', //  idle | loading | ready | error (the newest page)
  error: '',
  session: '', //     the agent session the history is from
  history: [], //     oldest first
  total: 0, //        messages in the whole conversation, as the core last said
  more: false, //     older messages exist before history[0]
  older: '', //       '' | loading | error (the page before)
  local: [], //       oldest first
  stale: 0, //        bumped when a reply is final: the view reads the newest page again
});

const LOCAL_MAX = 60;
const TAIL_GUESS = 6; //   rows a message made before any history was read may be among
const THINKING_S = 60; //  how long words just sent may say "the agent has it" with no turn running

const str = v => (typeof v === 'string' ? v : v === null || v === undefined ? '' : String(v));
const num = v => (Number.isFinite(Number(v)) ? Number(v) : 0);
const squash = text => str(text).replace(/\s+/g, ' ').trim();

/** A turn id as the reply frames name it: the strip's live ids carry a "turn:" in front. */
export function bareTurn(id) {
  return str(id).replace(/^turn:/, '');
}

function cleanRow(m) {
  if (!m || typeof m !== 'object') return null;
  const role = m.role === 'user' ? 'user' : m.role === 'assistant' ? 'assistant' : '';
  const text = str(m.text);
  if (!role || !text || !Number.isFinite(Number(m.n))) return null;
  const row = { n: Number(m.n), role, text, at: num(m.at), origin: str(m.origin), turn: str(m.turn) };
  if (m.cut === true) row.cut = true;
  return row;
}

function cleanPage(data) {
  const d = data && typeof data === 'object' ? data : {};
  const messages = (Array.isArray(d.messages) ? d.messages : []).map(cleanRow).filter(Boolean).sort((a, b) => a.n - b.n);
  const last = messages.length ? messages[messages.length - 1].n + 1 : 0;
  return {
    session: str(d.session),
    messages,
    before: Number.isFinite(Number(d.before)) ? Number(d.before) : (messages[0]?.n ?? 0),
    more: d.more === true,
    total: Math.max(num(d.total), last),
  };
}

function sameWords(a, b) {
  const x = squash(a);
  const y = squash(b);
  if (!x || !y) return false;
  if (x === y) return true;
  // A turn's reply in the history is all its messages; the final frame may be the last of them.
  return Math.min(x.length, y.length) >= 12 && (x.includes(y) || y.includes(x));
}

// Drop the local rows the history now holds: by turn, else by the same words in a
// history row newer than what was held when the local row was made.
function reconcile(local, history, total) {
  if (!local.length) return local;
  const turns = new Set(history.filter(h => h.turn).map(h => `${h.role}:${h.turn}`));
  const used = new Set();
  const kept = local.filter(row => {
    if (row.turn && turns.has(`${row.role}:${row.turn}`)) return false;
    if (row.role === 'user' && row.state !== 'sent') return true;
    if (row.role === 'assistant' && !row.final) return true;
    const floor = row.after >= 0 ? row.after : Math.max(0, total - TAIL_GUESS);
    const at = history.findIndex((h, i) => !used.has(i) && h.n >= floor && h.role === row.role
      && (!h.turn || !row.turn || h.turn === row.turn) && sameWords(h.text, row.text));
    if (at < 0) return true;
    used.add(at);
    return false;
  });
  return kept.length === local.length ? local : kept;
}

function patchLocal(state, id, patch) {
  const at = state.local.findIndex(r => r.id === id);
  if (at < 0) return state;
  const local = state.local.slice();
  local[at] = { ...local[at], ...patch };
  return { ...state, local };
}

function addLocal(state, row) {
  const local = [...state.local, { ...row, after: state.status === 'ready' ? state.total : -1 }];
  return { ...state, local: local.length > LOCAL_MAX ? local.slice(local.length - LOCAL_MAX) : local };
}

export function reduceChat(state, action) {
  if (!action || typeof action !== 'object') return state;
  switch (action.type) {
    case 'load':
      if (action.page === 'older') return state.older === 'loading' ? state : { ...state, older: 'loading' };
      return state.status === 'loading' || state.status === 'ready' ? state : { ...state, status: 'loading', error: '' };
    case 'loaded': {
      const page = cleanPage(action.data);
      if (action.page === 'older') {
        if (page.session && state.session && page.session !== state.session) return { ...state, older: '' };
        const first = state.history.length ? state.history[0].n : Infinity;
        const older = page.messages.filter(m => m.n < first);
        return { ...state, history: [...older, ...state.history], more: page.more, older: '' };
      }
      const same = !state.session || !page.session || page.session === state.session;
      const first = page.messages.length ? page.messages[0].n : page.before;
      const kept = same ? state.history.filter(h => h.n < first) : [];
      const history = [...kept, ...page.messages];
      const local = reconcile(same ? state.local : state.local.map(r => ({ ...r, after: 0 })), history, page.total);
      return {
        ...state,
        status: 'ready',
        error: '',
        session: page.session || state.session,
        history,
        total: page.total,
        more: kept.length ? state.more : page.more,
        older: same ? state.older : '',
        local,
      };
    }
    case 'failed':
      if (action.page === 'older') return { ...state, older: 'error' };
      return { ...state, status: state.status === 'ready' ? 'ready' : 'error', error: str(action.message) || 'The conversation could not be read.' };
    case 'asked': {
      const text = str(action.text).trim();
      if (!text || !action.id) return state;
      return addLocal(state, { key: `l-${action.id}`, id: str(action.id), role: 'user', text, at: num(action.at), turn: '', origin: 'app', state: 'sending', message: '' });
    }
    case 'ask-done':
      return patchLocal(state, action.id, action.ok
        ? { state: 'sent', turn: str(action.turn), message: '' }
        : { state: 'failed', message: str(action.message) || `That did not reach ${assistantName()}.` });
    case 'drop': {
      const local = state.local.filter(r => r.id !== action.id);
      return local.length === state.local.length ? state : { ...state, local };
    }
    case 'heard': {
      const text = str(action.text).trim();
      if (!text) return state;
      const last = [...state.local].reverse().find(r => r.role === 'user' && r.origin === 'voice');
      if (last && last.text === text && num(action.at) - last.at < 15) return state;
      const id = `v${num(action.at)}-${state.local.length}`;
      return addLocal(state, { key: `l-${id}`, id, role: 'user', text, at: num(action.at), turn: '', origin: 'voice', state: 'sent', message: '' });
    }
    case 'reply': {
      const turn = str(action.turn);
      const text = str(action.text);
      const final = action.final === true;
      if (!turn || (!text && !final)) return state;
      if (state.history.some(h => h.role === 'assistant' && h.turn === turn)) return state;
      const at = state.local.findIndex(r => r.role === 'assistant' && r.turn === turn);
      const stale = final ? state.stale + 1 : state.stale;
      if (at < 0) {
        if (!text) return state;
        const next = addLocal(state, { key: `r-${turn}`, id: `r-${turn}`, role: 'assistant', turn, text, final, origin: str(action.origin), at: num(action.at) });
        return { ...next, stale };
      }
      const had = state.local[at];
      if (had.final && !final) return state;
      // A frame sent a moment before the one shown can arrive after it: never step back.
      const behind = !final && had.text.length > text.length && had.text.startsWith(text);
      const nextText = behind || !text ? had.text : text;
      if (nextText === had.text && final === had.final) return state;
      const local = state.local.slice();
      local[at] = { ...had, text: nextText, final, origin: had.origin || str(action.origin) };
      return { ...state, local, stale };
    }
    case 'reset':
      return CHAT_INITIAL;
    default:
      return state;
  }
}

// ---- the rows the view draws ------------------------------------------------------------------------------------------

const pad = n => String(n).padStart(2, '0');
const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

function dayKey(sec) {
  const d = new Date(sec * 1000);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** "Today", "Yesterday", else "Thursday 3 December" (with the year when it is not this one). */
export function dayLabel(sec, now) {
  if (dayKey(sec) === dayKey(now)) return 'Today';
  if (dayKey(sec) === dayKey(now - 86400)) return 'Yesterday';
  const d = new Date(sec * 1000);
  const year = d.getFullYear() !== new Date(now * 1000).getFullYear() ? ` ${d.getFullYear()}` : '';
  return `${DAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}${year}`;
}

/**
 * What the view draws, oldest first:
 *   {kind:'msg', key, role, text, at, origin, turn, cut?, state?, message?, streaming?, local?}
 *   {kind:'day', key, label}
 *   {kind:'working', key, turn, step, started, stop}   a turn of the user's running (stop: the strip's live id)
 */
export function chatRows(state, live = [], now = 0) {
  const history = state.history.map(h => ({ kind: 'msg', key: `h${h.n}`, ...h }));
  const local = state.local.map(l => ({
    kind: 'msg', key: l.key, role: l.role, text: l.text, at: l.at, origin: l.origin, turn: l.turn, local: true,
    ...(l.role === 'user' ? { state: l.state, message: l.message, id: l.id } : { streaming: !l.final }),
  })).sort((a, b) => a.at - b.at);
  // What happened here goes in by time, before the first history row that is newer.
  const merged = [];
  let li = 0;
  for (const h of history) {
    while (li < local.length && h.at > 0 && local[li].at < h.at) merged.push(local[li++]);
    merged.push(h);
  }
  while (li < local.length) merged.push(local[li++]);

  const out = [];
  let lastDay = '';
  for (const row of merged) {
    if (row.at > 0) {
      const key = dayKey(row.at);
      if (key !== lastDay) {
        out.push({ kind: 'day', key: `d${key}`, label: dayLabel(row.at, now || row.at) });
        lastDay = key;
      }
    }
    out.push(row);
  }

  // Working: each running turn of the user's (never a task) whose reply is not final yet.
  const finished = new Set(merged.filter(r => r.role === 'assistant' && !r.streaming && r.turn).map(r => r.turn));
  const running = (live || []).filter(l => l && l.kind === 'turn');
  for (const l of running) {
    const turn = bareTurn(l.id);
    if (finished.has(turn)) continue;
    out.push({ kind: 'working', key: `w-${turn}`, turn, step: str(l.step), started: num(l.started), stop: l.can_stop === false ? '' : str(l.id) });
  }
  // Words just sent, before the core lists their turn: the agent has them.
  const last = merged[merged.length - 1];
  if (!running.length && last && last.role === 'user' && last.local && last.state === 'sent' && now - last.at < THINKING_S
    && !finished.has(last.turn)) {
    out.push({ kind: 'working', key: `w-${last.key}`, turn: last.turn, step: '', started: last.at, stop: '' });
  }
  return out;
}

/** What the Chat has placed already: the target with its nav `seq`, so asking again places it again. */
export function chatFocusKey(target, seq = 0) {
  return target ? `${target}#${Number(seq) || 0}` : '';
}

/** The row a turn id points at: its reply, else the user's words; null when it is not here. */
export function turnOf(rows, id) {
  const turn = bareTurn(id);
  if (!turn) return null;
  const mine = rows.filter(r => r.kind === 'msg' && r.turn === turn);
  return mine.find(r => r.role === 'assistant') || mine[0] || null;
}

/** For each reply, the user's words before it (`before`) and the first thing they said after it (`after`), by row key. */
export function followUps(rows) {
  const after = new Map();
  const before = new Map();
  let waiting = [];
  let asked = '';
  for (const r of rows) {
    if (r.kind !== 'msg') continue;
    if (r.role === 'assistant') {
      waiting.push(r.key);
      if (asked) before.set(r.key, asked);
    } else {
      for (const key of waiting) after.set(key, r.text);
      waiting = [];
      asked = r.text;
    }
  }
  return { after, before };
}

/** True when the scroller is at (or within `slack` px of) its bottom. */
export function nearBottom(el, slack = 80) {
  if (!el) return true;
  return el.scrollHeight - el.scrollTop - el.clientHeight <= slack;
}

/** After a scroll: still held to the end? A move up lets go at once (unless the end itself came up to meet it, as
 * when content shrinks); a move down re-holds within `slack` of the end; otherwise it stays as it was. */
export function pinAfterScroll(was, prevTop, el, slack = 80) {
  const gap = el.scrollHeight - el.scrollTop - el.clientHeight;
  const up = el.scrollTop < prevTop - 0.5;
  if (up && gap > 2) return false;
  if (!up && gap <= slack) return true;
  return was;
}

// ---- the store --------------------------------------------------------------------------------------------------------

export const chatStore = createStore(CHAT_INITIAL);
let seq = 0;

/** Apply one action to the chat store. -> the row id for `asked` (ask.js ties its answer to it). */
export function chatEvent(action) {
  let a = action;
  if (a && a.type === 'asked' && !a.id) {
    seq += 1;
    a = { ...a, id: `a${seq}` };
  }
  const before = chatStore.getState();
  const after = reduceChat(before, a);
  if (after !== before) chatStore.replace(after);
  return a?.id;
}

/** An `app_reply` frame (socket.js): one live turn's reply so far. */
export function chatReply(frame, at) {
  if (!frame || typeof frame.text !== 'string') return;
  chatEvent({ type: 'reply', turn: str(frame.turn), text: frame.text, final: frame.final === true, origin: str(frame.origin), at });
}

// The user's spoken words, as the voice feed hears them (stage/feed.js -> stage/voice.js).
let listening = false;
export function startChatFeed(clock = () => Math.floor(Date.now() / 1000)) {
  if (listening) return;
  listening = true;
  onVoiceEvent(ev => {
    if (ev && ev.k === 'heard' && typeof ev.text === 'string') chatEvent({ type: 'heard', text: ev.text, at: clock() });
  });
}
