// Where the user is in the app: the view, and the thing open inside it (a memory
// file, a chat turn). Kept in the hash so a reload, a deep link and the
// screenshots all land on the same place.
import { createStore, useStore } from './store.js';

// In rail order. `key` is the view's ⌘ key; Chat is ⌘J, and ⌘0 is the stage.
// The ids are also in actions.json (`views`) and in the core's stage.VIEWS,
// which is what the agent may ask the stage to show.
export const VIEWS = [
  { id: 'today', label: 'Today', key: 1 },
  { id: 'chat', label: 'Chat', key: 'J' },
  { id: 'life', label: 'Life', key: 2 },
  { id: 'memory', label: 'Memory', key: 3 },
  { id: 'settings', label: 'Settings', key: 4 },
];

/** The view on ⌘<digit or letter> (a letter in either case), or undefined. */
export function viewForKey(key) {
  const want = String(key ?? '').toUpperCase();
  return want ? VIEWS.find(v => String(v.key).toUpperCase() === want) : undefined;
}

const ids = new Set(VIEWS.map(v => v.id));

export function parseHash(hash) {
  const raw = String(hash || '').replace(/^#\/?/, '');
  const slash = raw.indexOf('/');
  const view = slash < 0 ? raw : raw.slice(0, slash);
  let sel = '';
  if (slash >= 0) {
    try { sel = decodeURIComponent(raw.slice(slash + 1)); } catch { sel = raw.slice(slash + 1); }
  }
  return { view: ids.has(view) ? view : 'today', sel: ids.has(view) ? sel : '' };
}

export function toHash({ view, sel }) {
  return `#${view}${sel ? `/${encodeURIComponent(sel)}` : ''}`;
}

// `seq` counts requests to go somewhere again (see `go`); views that place something keyed on `sel`
// (the Chat's turn) key on it too, so the same place asked for twice is placed twice.
function initial() {
  if (typeof window === 'undefined' || !window.location) return { view: 'today', sel: '', seq: 0 };
  return { ...parseHash(window.location.hash), seq: 0 };
}

export const navStore = createStore(initial());

// `{ again: true }`: a request to go there even if already there (an answer the Chat already shows,
// after the user scrolled away), so it bumps `seq`.
export function go(view, sel = '', { again = false } = {}) {
  if (!ids.has(view)) return;
  navStore.patch(again ? { view, sel, seq: (navStore.getState().seq || 0) + 1 } : { view, sel });
  try { window.history.replaceState(null, '', toHash({ view, sel })); } catch {}
}

export function useNav() {
  return useStore(navStore, s => s);
}
