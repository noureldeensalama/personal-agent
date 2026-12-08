// Where the stage's voice events come from: push-to-talk in this window (ptt.js) and the core's
// voice frames. The talk key (Option+Space) is a global shortcut the Tauri shell turns into `ptt`
// events: "down" starts listening, "up" sends.
import { hasTauri, socket } from '../socket.js';
import { onVoiceFrame, setVoiceSender, startTalking, stopTalking } from '../ptt.js';

let started = false;

export function startFeed() {
  if (started) return;
  started = true;
  setVoiceSender(frame => socket.send(frame));
  socket.listen(onVoiceFrame);
  if (!hasTauri()) return;
  import('@tauri-apps/api/event')
    .then(({ listen }) => listen('ptt', e => (e.payload === 'down' ? startTalking() : stopTalking())))
    .catch(() => { started = false; });
}

// Hold-to-talk from the window's own mic button.
export async function pushToTalk(down) {
  return down ? startTalking() : stopTalking();
}

/** Calls back with true/false as the window becomes visible or not (minimised, hidden, occluded). */
export function watchWindow(onVisible, onFocus) {
  const read = () => onVisible(document.visibilityState !== 'hidden');
  const focus = () => { onFocus(true); read(); };
  const blur = () => { onFocus(false); probe(); };
  let win = null;
  // Page Visibility covers a hidden or occluded WKWebView; a minimised window is asked for directly.
  function probe() {
    if (!win) { read(); return; }
    Promise.all([win.isVisible().catch(() => true), win.isMinimized().catch(() => false)])
      .then(([visible, minimized]) => onVisible(visible && !minimized && document.visibilityState !== 'hidden'))
      .catch(read);
  }
  document.addEventListener('visibilitychange', probe);
  window.addEventListener('focus', focus);
  window.addEventListener('blur', blur);
  const offs = [];
  if (hasTauri()) {
    import('@tauri-apps/api/window').then(({ getCurrentWindow }) => {
      win = getCurrentWindow();
      win.onFocusChanged(({ payload }) => (payload ? focus() : blur())).then(off => offs.push(off)).catch(() => {});
      probe();
    }).catch(() => {});
  }
  read();
  onFocus(document.hasFocus?.() !== false);
  return () => {
    document.removeEventListener('visibilitychange', probe);
    window.removeEventListener('focus', focus);
    window.removeEventListener('blur', blur);
    offs.forEach(off => off());
  };
}
