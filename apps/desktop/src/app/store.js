// The app window's one store.
//
// The core pushes a whole document (`app_state`) and then only the top-level
// keys that changed (`app_delta`). Keeping the store keyed the same way means a
// view that reads `today` is not re-rendered when `strip` moves: a delta
// replaces a top-level value, every other key keeps its identity, and the
// selector's result compares equal.
import { useSyncExternalStore, useRef, useCallback } from 'react';

export function shallowEqual(a, b) {
  if (Object.is(a, b)) return true;
  if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  const ka = Object.keys(a);
  const kb = Object.keys(b);
  if (ka.length !== kb.length) return false;
  for (const k of ka) {
    if (!Object.prototype.hasOwnProperty.call(b, k) || !Object.is(a[k], b[k])) return false;
  }
  return true;
}

export function createStore(initial = {}) {
  let state = initial;
  const listeners = new Set();
  const notify = () => { for (const l of [...listeners]) l(); };
  return {
    getState: () => state,
    // Replace the whole document (app_state).
    replace(next) {
      state = { ...next };
      notify();
    },
    // Replace only the given top-level keys (app_delta). A key whose value is
    // identical is left alone so nothing is notified for a no-op delta.
    patch(delta) {
      if (!delta || typeof delta !== 'object') return;
      let changed = false;
      const next = { ...state };
      for (const k of Object.keys(delta)) {
        if (!Object.is(next[k], delta[k])) {
          next[k] = delta[k];
          changed = true;
        }
      }
      if (!changed) return;
      state = next;
      notify();
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

// The app's state lives under `data` (the core document) beside the link's
// own facts (`link`: loading | ready | offline, and `error`), so a view can tell
// "nothing yet" from "nothing there".
// `linkUp`: the socket is open (the document may still be on its way); `downAt`: when the link last dropped
// (epoch ms, 0 = not on this run), for the stage's health pill.
export const appStore = createStore({ link: 'loading', error: '', data: null, linkUp: false, downAt: 0 });

// A selector that returns the previous result while it is shallow-equal, so a
// selector building a small object does not re-render on every store change.
export function memoSelector(selector) {
  let has = false;
  let last;
  return state => {
    const next = selector(state);
    if (has && shallowEqual(last, next)) return last;
    has = true;
    last = next;
    return next;
  };
}

export function useStore(store, selector) {
  const ref = useRef(null);
  if (!ref.current || ref.current.selector !== selector) {
    ref.current = { selector, memo: memoSelector(selector) };
  }
  const get = useCallback(() => ref.current.memo(store.getState()), [store]);
  return useSyncExternalStore(store.subscribe, get, get);
}

// `useAppState(d => d.today)`: the selector sees the core document (or an
// empty object before it arrives).
const EMPTY = Object.freeze({});
export function useAppState(selector) {
  return useStore(appStore, s => selector(s.data || EMPTY));
}

export function useLink() {
  return useStore(appStore, s => ({ link: s.link, error: s.error, has: !!s.data }));
}
