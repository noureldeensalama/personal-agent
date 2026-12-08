// Saying something to the agent from anywhere in the window (the composer, a
// button on Today, the palette) goes through here, so the strip can show what
// became of the last thing the user said whichever control said it.
import { createStore } from './store.js';
import { socket } from './socket.js';
import { nowSec } from './clock.js';
import { chatEvent } from './chatLogic.js';
import { assistantName } from './assistant.js';

// state: '' | 'sending' | 'sent' | 'failed'
export const askStore = createStore({ text: '', state: '', message: '', at: 0, turn: '', seen: false });

// The composer's field, reachable from anywhere: Space or "/" focuses it, and
// an empty state can start a sentence in it ("remind me to ").
export const composeStore = createStore({ text: null, key: 0 });
export function focusComposer() {
  composeStore.replace({ text: null, key: composeStore.getState().key + 1 });
}
export function prefill(text) {
  composeStore.replace({ text: String(text || ''), key: composeStore.getState().key + 1 });
}

export async function ask(text) {
  const words = String(text || '').trim();
  if (!words) return { ok: false, message: 'Say something first.' };
  askStore.replace({ text: words, state: 'sending', message: '', at: nowSec(), turn: '', seen: false });
  // The Chat view shows the user's words at once, whichever control said them; the answer ties them to their turn.
  const row = chatEvent({ type: 'asked', text: words, at: nowSec() });
  const res = await socket.appDo('ask', { text: words });
  chatEvent({ type: 'ask-done', id: row, ok: res.ok, message: res.message, turn: res.turn || '' });
  // A later ask may have replaced this one while it was in flight.
  if (askStore.getState().text === words) {
    askStore.patch(res.ok
      ? { state: 'sent', message: res.message || `Sent to ${assistantName()}.`, turn: res.turn || '' }
      : { state: 'failed', message: res.message || `That did not reach ${assistantName()}.` });
  }
  return res;
}

// True when an `app_reply` frame answers this ask: the same turn when both
// name one, else a reply that arrived after the words were sent.
export function isAnswerTo(asked, reply) {
  if (!asked || !reply || !reply.text) return false;
  if (asked.turn && reply.turn) return asked.turn === reply.turn;
  return (reply.at || 0) >= asked.at - 2 && (!reply.origin || reply.origin === 'app');
}

// What to show under the composer for the last ask, from the strip's own live
// list and the core's `app_reply` frames (the whole reply so far, then final).
//   phase: sending | failed | working | answering | answered | done | sent
export function askView(asked, live, reply) {
  if (!asked || !asked.state) return null;
  if (asked.state === 'sending') return { phase: 'sending', line: 'Sending…' };
  if (asked.state === 'failed') return { phase: 'failed', line: asked.message };
  if (isAnswerTo(asked, reply)) {
    const final = reply.final === true;
    return { phase: final ? 'answered' : 'answering', line: reply.text, final };
  }
  const turn = findTurn(asked, live);
  if (turn) return { phase: 'working', line: turn.step || 'Thinking', turn: turn.id };
  // The turn came and went with nothing written back (an action with no words).
  if (asked.seen) return { phase: 'done', line: `Done. ${assistantName()} had nothing to add.` };
  return { phase: 'sent', line: `Sent to ${assistantName()}.` };
}

// The turn this ask started: the one the core named, else the newest turn
// that began after the words were sent.
export function findTurn(asked, live) {
  const turns = (live || []).filter(l => l.kind === 'turn');
  if (asked.turn) return turns.find(t => t.id === asked.turn) || null;
  return turns.filter(t => (t.started || 0) >= asked.at - 5).sort((a, b) => b.started - a.started)[0] || null;
}
