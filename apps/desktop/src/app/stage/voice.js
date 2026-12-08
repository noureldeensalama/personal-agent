// The conversation as the stage sees it.
//
// Push-to-talk (ptt.js) and the core's voice frames arrive here as one compact
// event each. Each payload has a kind `k`:
//
//   {k:"level",   v: 0..100}                    mic level while the user speaks (30/s at most)
//   {k:"voice",   v: "listening|transcribing|speaking|idle|interrupted"}
//   {k:"loop",    v: "listening|transcribing|thinking|using_tool|speaking|idle|…", following, follow_secs}
//   {k:"partial", text}                          the user's words so far
//   {k:"heard",   text}                          the user's words, final
//   {k:"token",   delta, started}                the agent's reply as it streams
//   {k:"reply",   text}                          the whole reply, when the turn has one
//   {k:"sentence",text}                          the sentence being spoken now
//   {k:"ack",     text}                          the spoken "On it." and progress lines
//   {k:"stage",   text}                          the live tool step
//   {k:"turn",    state}                         completed | failed | cancelled …
//   {k:"error",   text}
//
// The core's own `app_reply` frame (socket.js feeds it) is the reply of any
// live turn of the user's, whatever started it:
//
//   {k:"answer",  turn, text, final, origin}     the whole reply so far
//
// The reducer is pure and returns the same object when nothing changed. The
// mic level is not state: it changes thirty times a second and only the orb
// reads it, so it goes straight to `levels` and never re-renders anything.
import { createStore } from '../store.js';
import { assistantName } from '../assistant.js';

export const INITIAL = Object.freeze({
  phase: 'idle', // idle | listening | transcribing | thinking | working | speaking | replying | followup | error
  turn: 0,
  partial: '',
  heard: '',
  reply: '',
  sentence: '',
  note: '',
  step: '',
  steps: 0,
  error: '',
  // The turn before this one, so it can fade up and away.
  prevHeard: '',
  prevReply: '',
  spoken: false, // the voice has spoken in this turn
  endedAt: 0,
  replyTurn: '', // the core's id of the turn whose reply this is (app_reply)
  origin: '', //    where that turn was started: app | voice | phone
});

const TEXT_MAX = 6000;
const clip = (text, max = TEXT_MAX) => String(text ?? '').slice(0, max);
const LOOP_PHASE = { listening: 'listening', transcribing: 'transcribing', thinking: 'thinking', using_tool: 'working', speaking: 'speaking' };
const TERMINAL = new Set(['completed', 'failed', 'cancelled', 'canceled', 'quarantined']);

function begin(state) {
  // A new turn: the last one becomes "previous" and the slate is clean.
  const had = state.heard || state.reply;
  return {
    ...state,
    turn: state.turn + 1,
    partial: '', heard: '', reply: '', sentence: '', note: '', step: '', steps: 0, error: '', spoken: false, endedAt: 0, replyTurn: '', origin: '',
    prevHeard: had ? state.heard : state.prevHeard,
    prevReply: had ? state.reply : state.prevReply,
  };
}

const over = state => state.phase === 'idle' || state.phase === 'followup' || state.phase === 'error';

function toPhase(state, phase, now) {
  if (state.phase === phase) return state;
  if (phase === 'idle' || phase === 'followup') return { ...state, phase, endedAt: now, sentence: '' };
  return { ...state, phase };
}

// The orb can be left on "speaking" after the answer (a core restart mid-sentence: the loop goes
// speaking -> armed -> idle and no voice "idle" arrives, and nothing else ever ends speaking). Two exits:
// the loop resting (it owns the speaker), and a quiet watchdog the stage fires every 30 s.
const LOOP_REST = new Set(['idle', 'armed', 'cooldown', 'interrupted', 'paused', 'error', 'background_work']);
const LIVE_EVENTS = new Set(['voice', 'loop', 'token', 'answer', 'reply', 'sentence', 'partial', 'heard', 'asked', 'stage', 'ack']);
export const QUIET_MS = 60000;

export function reduceVoice(state, ev, now = 0) {
  const next = reduceVoiceEvent(state, ev, now);
  return next !== state && ev && LIVE_EVENTS.has(ev.k) ? { ...next, at: now } : next;
}

function reduceVoiceEvent(state, ev, now = 0) {
  if (!ev || typeof ev !== 'object') return state;
  switch (ev.k) {
    case 'quiet': {
      const talking = state.phase === 'speaking' || state.phase === 'replying';
      return talking && (ev.force || now - (state.at || 0) > QUIET_MS) ? toPhase(state, 'idle', now) : state;
    }
    case 'voice': {
      const v = String(ev.v || '');
      if (v === 'listening') return { ...(over(state) || state.reply ? begin(state) : state), phase: 'listening' };
      if (v === 'transcribing') return state.phase === 'listening' ? { ...state, phase: 'transcribing' } : state;
      if (v === 'speaking') return state.phase === 'speaking' ? state : { ...state, phase: 'speaking', spoken: true };
      if (v === 'idle' || v === 'interrupted') {
        if (state.phase === 'speaking') return toPhase(state, 'idle', now);
        // The mic closed with nothing heard: there was no turn.
        if ((state.phase === 'listening' || state.phase === 'transcribing') && !state.heard && !state.partial) return toPhase(state, 'idle', now);
        return state;
      }
      return state;
    }
    case 'loop': {
      if (ev.following === true && over(state)) return state.phase === 'followup' ? state : { ...state, phase: 'followup' };
      const phase = LOOP_PHASE[String(ev.v || '')];
      if (!phase) {
        // The loop went idle: a follow-up window that closed, or a turn that ended without a voice.
        if (state.phase === 'followup') return toPhase(state, 'idle', now);
        // The loop owns the speaker: resting means nothing is being said any more.
        if ((state.phase === 'speaking' || state.phase === 'replying') && LOOP_REST.has(String(ev.v || ''))) {
          return toPhase(state, ev.following === true ? 'followup' : 'idle', now);
        }
        return state;
      }
      if (phase === 'listening') return state.phase === 'listening' ? state : { ...(over(state) || state.reply ? begin(state) : state), phase };
      if (phase === 'speaking') return state.phase === 'speaking' ? state : { ...state, phase, spoken: true };
      // Thinking and tools never override a voice that is speaking.
      if (state.phase === 'speaking') return state;
      return toPhase(state, phase, now);
    }
    case 'partial': {
      const text = clip(ev.text, 600);
      if (!text || text === state.partial) return state;
      const base = over(state) || (state.reply && state.phase !== 'listening') ? begin(state) : state;
      return { ...base, partial: text, phase: 'listening' };
    }
    case 'heard': {
      const text = clip(ev.text, 600);
      if (!text) return state;
      const base = state.reply || over(state) ? begin(state) : state;
      return { ...base, heard: text, partial: '', phase: 'thinking' };
    }
    case 'asked': {
      // The user typed it on the stage: the same turn, without a microphone.
      const text = clip(ev.text, 600);
      if (!text) return state;
      return { ...begin(state), heard: text, phase: 'thinking' };
    }
    case 'token': {
      const delta = String(ev.delta ?? '');
      if (!delta && !ev.started) return state;
      const base = over(state) && !state.reply && !state.heard ? begin(state) : state;
      const reply = clip((ev.started ? '' : base.reply) + delta);
      // Text with no voice yet is the agent answering in writing.
      const phase = base.phase === 'speaking' ? 'speaking' : 'replying';
      return { ...base, reply, phase };
    }
    case 'reply': {
      const text = clip(ev.text);
      if (!text || text === state.reply) return state;
      return { ...state, reply: text };
    }
    case 'answer': {
      // `app_reply`: the whole reply so far, about ten a second, then one final frame.
      const text = clip(ev.text);
      const turn = String(ev.turn || '');
      const final = ev.final === true;
      if (!text && !final) return state;
      let base = state;
      // A turn this stage has not met (the phone's, or one that began before
      // the window opened) starts its own exchange. A turn of this window's is already begun.
      const known = !turn || state.replyTurn === turn;
      const mine = !state.replyTurn && !over(state);
      if (!known && !mine) base = begin(state);
      const origin = typeof ev.origin === 'string' ? ev.origin : base.origin;
      // The streamed tokens can be ahead of a frame sent a moment earlier: never step back.
      const behind = !final && base.reply.length > text.length && base.reply.startsWith(text);
      const reply = behind || !text ? base.reply : text;
      let phase = base.phase;
      if (final) phase = base.phase === 'speaking' ? 'speaking' : 'idle';
      else if (base.phase !== 'speaking') phase = 'replying';
      if (base === state && reply === state.reply && phase === state.phase && turn === state.replyTurn && origin === state.origin) return state;
      const next = { ...base, reply, replyTurn: turn || base.replyTurn, origin };
      return phase === base.phase ? next : toPhase(next, phase, now);
    }
    case 'sentence': {
      const text = clip(ev.text, 600);
      return text === state.sentence ? state : { ...state, sentence: text };
    }
    case 'ack': {
      const text = clip(ev.text, 160);
      return text === state.note ? state : { ...state, note: text };
    }
    case 'stage': {
      const text = clip(ev.text, 120);
      if (!text) return state;
      const next = { ...state, step: text, steps: text === state.step ? state.steps : state.steps + 1 };
      if (state.phase === 'thinking' || state.phase === 'transcribing' || state.phase === 'replying') next.phase = 'working';
      return next;
    }
    case 'turn': {
      if (!TERMINAL.has(String(ev.state || ''))) return state;
      if (ev.state === 'failed' || ev.state === 'quarantined') return { ...state, phase: 'error', error: state.error || 'That turn failed.', endedAt: now };
      // The voice may still be reading the answer out: it ends the turn itself.
      if (state.phase === 'speaking' || over(state)) return state;
      return toPhase(state, 'idle', now);
    }
    case 'error':
      return { ...state, phase: 'error', error: clip(ev.text, 300) || `${assistantName()} could not take that.`, endedAt: now };
    case 'settle':
      // The error has been read; the stage can rest.
      return state.phase === 'error' ? { ...state, phase: 'idle' } : state;
    case 'reset':
      return INITIAL;
    default:
      return state;
  }
}

/** The orb reads these each frame; nothing subscribes to them. */
export const levels = { mic: 0, micAt: 0 };

export const voiceStore = createStore(INITIAL);
const listeners = new Set();

/** Every event, after it is reduced: the orb's envelope and pulses hang off this. */
export function onVoiceEvent(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function feedVoice(ev, now = Date.now()) {
  if (!ev || typeof ev !== 'object') return;
  if (ev.k === 'level') {
    levels.mic = Math.max(0, Math.min(1, (Number(ev.v) || 0) / 100));
    levels.micAt = now;
    return;
  }
  const before = voiceStore.getState();
  const after = reduceVoice(before, ev, now);
  if (after !== before) voiceStore.replace(after);
  if (after.phase !== 'listening') levels.mic = 0;
  for (const fn of [...listeners]) fn(ev, after, before);
}

/** The sentence of `reply` that is being spoken: the core's, else the last one streamed. */
export function splitReply(reply, sentence) {
  const text = String(reply || '');
  if (!text) return { before: '', now: '', after: '' };
  if (sentence) {
    const at = text.lastIndexOf(sentence);
    if (at >= 0) return { before: text.slice(0, at), now: sentence, after: text.slice(at + sentence.length) };
  }
  const m = /[^.!?\n]*[.!?]*\s*$/.exec(text);
  const cut = m && m[0].trim() ? m.index : 0;
  return { before: text.slice(0, cut), now: text.slice(cut), after: '' };
}
