// What the agent just recalled: the core's `memory_used` frame
//
//   {"role": "memory_used", "turn": "…", "files": ["projects/acme-website", …], "people": ["alex", …]}
//
// as the Brain's node ids: a memory file "x" is "f:x" (yours, "me", is "me"),
// a person's slug "s" is "p:s". socket.js hands every such frame here; the
// Brain view lights the matching nodes while it is open.
import { createStore } from './store.js';

export const recallStore = createStore({ seq: 0, ids: [], turn: '', at: 0 });

const fileOk = f => typeof f === 'string' && f.length > 0 && f.length < 200 && !f.includes('..');
const slugOk = s => typeof s === 'string' && s.length > 0 && s.length < 120;

/** The node ids a frame names, in order, each once. */
export function recallIds(frame) {
  const files = Array.isArray(frame?.files) ? frame.files.filter(fileOk) : [];
  const people = Array.isArray(frame?.people) ? frame.people.filter(slugOk) : [];
  const ids = [...files.map(f => (f === 'me' ? 'me' : `f:${f}`)), ...people.map(s => `p:${s}`)];
  return [...new Set(ids)];
}

/** Take a memory_used frame. -> false when it names nothing. */
export function noteRecall(frame, now = Date.now()) {
  const ids = recallIds(frame);
  if (!ids.length) return false;
  recallStore.replace({ seq: recallStore.getState().seq + 1, ids, turn: typeof frame.turn === 'string' ? frame.turn : '', at: now });
  return true;
}
