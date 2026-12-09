// The accent colour the user picked: one name, set on the document root as `data-accent`, and tokens.css holds the
// shades for each name in both themes. Read by the main window, the setup wizard and the notch.
//
// The choice lives in the core (`health.settings.accent` in the app document, `accent` in the setup state). Each
// window also keeps the last name it saw in localStorage, so the next start paints the right colour before the
// core has answered: no teal flash for someone who picked violet. Precedence: `?accent=` in the URL (design work
// and screenshots), then what the core says, then the cached name, then teal.
//
// Free of React and of the DOM at import (the node tests import it); `applyAccent` takes its root and storage.
export const ACCENTS = Object.freeze(['teal', 'violet', 'blue', 'amber', 'rose', 'lime']);
export const DEFAULT_ACCENT = 'teal';
export const ACCENT_KEY = 'pa-accent';

/** The names as the swatches say them (label and tooltip). */
export const ACCENT_LABELS = Object.freeze({ teal: 'Teal', violet: 'Violet', blue: 'Blue', amber: 'Amber', rose: 'Rose', lime: 'Lime' });

/** A known accent name, or the default for anything else. */
export function cleanAccent(value) {
  const name = typeof value === 'string' ? value.trim().toLowerCase() : '';
  return ACCENTS.includes(name) ? name : DEFAULT_ACCENT;
}

/** The accent a settings object carries (`health.settings` or the setup state), or undefined when it carries none. */
export function accentOfSettings(settings) {
  const value = settings && typeof settings === 'object' ? settings.accent : undefined;
  return typeof value === 'string' && ACCENTS.includes(value) ? value : undefined;
}

/** The accent a frame carries, if any: an app document or delta with `health`, or a setup answer with `accent`. */
export function accentFromFrame(frame) {
  if (!frame || typeof frame !== 'object') return undefined;
  if (frame.role === 'app_state' || frame.role === 'app_delta') return accentOfSettings(frame.data?.health?.settings);
  if (frame.role === 'setup') return accentOfSettings(frame);
  return undefined;
}

/** The URL's `?accent=` (design mode), or '' when there is none or it names no accent. */
export function accentFromSearch(search) {
  let value = '';
  try { value = new URLSearchParams(search || '').get('accent') || ''; } catch { return ''; }
  return ACCENTS.includes(value) ? value : '';
}

function cached(storage) {
  try { return storage?.getItem(ACCENT_KEY) || ''; } catch { return ''; }
}

/** What to paint before the core answers: the URL's choice, then the cached one, then teal. */
export function initialAccent({ search = '', storage = null } = {}) {
  return accentFromSearch(search) || cleanAccent(cached(storage));
}

let current = DEFAULT_ACCENT;
let pinned = '';                       // a `?accent=` in the URL wins over everything the core says
const listeners = new Set();

/** The accent on screen now. */
export function currentAccent() {
  return current;
}

/** Called with the new name on every change; returns the unsubscribe. */
export function subscribeAccent(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/**
 * Put an accent on the page: `data-accent` on the root (teal is the tokens' default and takes no attribute), and the
 * cache for the next start. Unknown names fall back to teal. -> true when what is on screen changed.
 */
export function applyAccent(value, { root = globalThis.document?.documentElement, storage = globalThis.localStorage } = {}) {
  const name = pinned || cleanAccent(value);
  if (root?.dataset) {
    if (name === DEFAULT_ACCENT) delete root.dataset.accent;
    else root.dataset.accent = name;
  }
  if (!pinned) {
    try { storage?.setItem(ACCENT_KEY, name); } catch { /* private mode: no cache, the core still says it */ }
  }
  if (name === current) return false;
  current = name;
  for (const fn of [...listeners]) {
    try { fn(name); } catch { /* one listener's fault is its own */ }
  }
  return true;
}

/** At start, before the first paint: the URL's or the cached accent. */
export function bootAccent({ search = globalThis.location?.search || '', storage = globalThis.localStorage, root } = {}) {
  pinned = accentFromSearch(search);
  return applyAccent(initialAccent({ search, storage }), { root, storage });
}

/** Take the accent a frame carries, if it carries one. */
export function accentFrame(frame, opts) {
  const name = accentFromFrame(frame);
  return name === undefined ? false : applyAccent(name, opts);
}

/** For the tests: forget the pinned URL choice and the name on screen. */
export function resetAccent() {
  pinned = '';
  current = DEFAULT_ACCENT;
}
