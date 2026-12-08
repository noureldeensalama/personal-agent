// The Memory view's mode (List or Brain, remembered in this window) and the
// last memory graph the core sent (`app_get memory_graph`), kept between
// visits so coming back to the Brain does not start from nothing.
import { createStore } from '../../store.js';
import { socket } from '../../socket.js';

export const MODE_KEY = 'pa-memory-mode';
export const MODES = Object.freeze(['list', 'brain']);

function saved() {
  try {
    return globalThis.localStorage?.getItem(MODE_KEY) === 'brain' ? 'brain' : 'list';
  } catch {
    return 'list';
  }
}

export const modeStore = createStore({ mode: saved() });

export function setMemoryMode(mode) {
  const next = mode === 'brain' ? 'brain' : 'list';
  modeStore.replace({ mode: next });
  try { globalThis.localStorage?.setItem(MODE_KEY, next); } catch {}
}

/** Read the saved choice again (a test, or another window wrote it). */
export function reloadMemoryMode() {
  modeStore.replace({ mode: saved() });
}

// status: idle | loading | ready | error. `graph` stays while a refresh is in flight or fails.
export const graphStore = createStore({ status: 'idle', graph: null, error: '' });

// Where the brain was when it was last left (engine.snapshot()), so it comes back as it was.
export const brainMemo = { layout: null, camera: null, touched: false };

let inflight = null;

export function loadGraph() {
  if (inflight) return inflight;
  const had = graphStore.getState().graph;
  if (!had) graphStore.patch({ status: 'loading', error: '' });
  inflight = socket.appGet('memory_graph', '').then(res => {
    inflight = null;
    if (res.ok && res.data && Array.isArray(res.data.nodes)) graphStore.replace({ status: 'ready', graph: res.data, error: '' });
    else if (had) graphStore.patch({ status: 'ready' });
    else graphStore.replace({ status: 'error', graph: null, error: res.message || 'Nothing came back for this.' });
    return res;
  });
  return inflight;
}
