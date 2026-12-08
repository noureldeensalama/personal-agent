// The few React contexts the cards share.
//
// PanelOpenContext: whether the cards are on screen. Anything that ticks or
// animates in JS (a stat tile's count-up) asks this before it starts. The
// default is true; a surface that keeps cards mounted while hidden provides false.
//
// CardContext: what a card can do -- send a message through the composer's
// path, open a link, look up the question that produced a reply. Each surface
// that draws cards (the Chat view, the stage) provides its own; the defaults
// keep a card drawable anywhere (tests, previews).
//
// CardScope: the id of the message a card sits in, so a choice card can tell
// whether the user has already answered it.
import { createContext } from 'react';
import { invoke } from '@tauri-apps/api/core';

export const PanelOpenContext = createContext(true);

function copyLink(url) {
  try {
    const done = navigator.clipboard && navigator.clipboard.writeText(url);
    if (done && typeof done.catch === 'function') done.catch(() => {});
  } catch { /* no clipboard */ }
}

/** Only https links leave the app for the browser; anything else is copied instead. */
export const isOpenable = (url) => typeof url === 'string' && /^https:\/\//i.test(url.trim());

// The webview has no way to open a browser itself, so in the app a link goes to the shell's
// `open_external` command, which opens https links in the default browser and refuses anything else.
// Outside the app (a plain browser for design work, tests) the browser's own window.open.
//
// When opening fails -- a link that is not https, the shell refusing it, no window could be
// opened -- the link is copied instead and `onFail` is called once, possibly after this returns,
// so the caller can say "Link copied" where it was clicked. Returns false when it already knows.
export function openExternal(url, onFail) {
  const failed = () => {
    copyLink(url);
    if (typeof onFail === 'function') {
      try { onFail(); } catch { /* the caller's problem */ }
    }
  };
  if (!isOpenable(url)) {
    failed();
    return false;
  }
  const link = url.trim();
  if (typeof window !== 'undefined' && window.__TAURI_INTERNALS__) {
    try {
      invoke('open_external', { url: link }).catch(failed);
    } catch {
      failed();
      return false;
    }
    return true;
  }
  try {
    const win = typeof window !== 'undefined' && typeof window.open === 'function' ? window.open(link, '_blank') : null;
    if (win) {
      try { win.opener = null; } catch { /* cross-origin */ }
      return true;
    }
  } catch { /* blocked */ }
  // No window to open into: hand the link over instead of doing nothing.
  failed();
  return false;
}

export const CardContext = createContext({
  send: () => {},
  followUpFor: () => undefined,
  askFor: () => '',
  openUrl: openExternal,
});

export const CardScope = createContext(null);
