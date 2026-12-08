// The assistant's name, as the user chose it: one place, read by every label, title and sentence that names it.
//
// The name is never hard-coded. It arrives from the core twice: in the `authed` frame when the socket opens
// (`agent_name`), and in the app document (`health.settings.agent_name`), which also carries every later change
// made in Settings or the setup wizard. Until either arrives the default stands in.
//
// This module stays free of React (the node tests import it); `useAssistantName` in hooks.js is the React side.
export const DEFAULT_NAME = 'Personal Agent';
const MAX_CHARS = 40;

let current = DEFAULT_NAME;
const listeners = new Set();

/** The name now. Call it when the words are made, not at import: the name can change while the app runs. */
export function assistantName() {
  return current;
}

/** "Personal Agent’s": the possessive in one place. */
export function assistantPossessive(name = current) {
  return `${name}’s`;
}

function clean(value) {
  const text = typeof value === 'string' ? value.replace(/\s+/g, ' ').trim().slice(0, MAX_CHARS).trim() : '';
  return text || DEFAULT_NAME;
}

/** Take a new name (blank or missing means the default). -> true when it changed. */
export function setAssistantName(value) {
  const next = clean(value);
  if (next === current) return false;
  current = next;
  for (const fn of [...listeners]) {
    try { fn(next); } catch { /* one listener's fault is its own */ }
  }
  return true;
}

/** Called with the new name on every change; returns the unsubscribe. */
export function subscribeAssistantName(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** The name a frame carries, if it carries one: the `authed` frame, or an app document / delta with `health`. */
export function nameFromFrame(frame) {
  if (!frame || typeof frame !== 'object') return undefined;
  if (frame.role === 'system' && frame.content === 'authed' && typeof frame.agent_name === 'string') return frame.agent_name;
  if (frame.role === 'app_state' || frame.role === 'app_delta') {
    const name = frame.data?.health?.settings?.agent_name;
    if (typeof name === 'string') return name;
  }
  return undefined;
}
