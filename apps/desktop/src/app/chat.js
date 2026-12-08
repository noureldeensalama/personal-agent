// Reading the conversation for the Chat view: the newest page, the page before,
// and the newest again a moment after a reply is final (the history is what
// stays). The state itself is chatLogic.js; this only talks to the core.
import { socket } from './socket.js';
import { chatEvent, chatStore } from './chatLogic.js';

let latest = null;

/** The newest page (`app_get chat`, id ""). One at a time; a second call waits on the first. */
export function loadLatest() {
  if (latest) return latest;
  chatEvent({ type: 'load', page: 'latest' });
  latest = socket.appGet('chat', '').then(res => {
    chatEvent(res.ok ? { type: 'loaded', page: 'latest', data: res.data } : { type: 'failed', page: 'latest', message: res.message });
    return res;
  }).finally(() => { latest = null; });
  return latest;
}

/** The page before the oldest row held (the cursor travels as the id). */
export function loadOlder() {
  const s = chatStore.getState();
  if (!s.more || s.older === 'loading' || !s.history.length) return Promise.resolve(null);
  const before = s.history[0].n;
  chatEvent({ type: 'load', page: 'older' });
  return socket.appGet('chat', String(before)).then(res => {
    chatEvent(res.ok ? { type: 'loaded', page: 'older', data: res.data } : { type: 'failed', page: 'older', message: res.message });
    return res;
  });
}
