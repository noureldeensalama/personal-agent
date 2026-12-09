// The notch's own line to the core: the same transport and the same app document frames as the main window
// (`app_state` once, then `app_delta`; `app_reply` while a reply streams; `app_do` / `app_done` for an answer),
// and nothing else. It never sends `app_seen`: the notch is always on screen, and "while you were away" must keep
// counting from when the user last looked at the main window.
//
// It asks for the document as window "notch", not "app": the core counts sockets that registered as "app" to
// decide whether the app window is open (core/stage.py app_open), and an always-visible notch would make that
// always true.
import { initialModel, reduce, wantsState, withLink } from './notchLogic.js';
import { isAction } from '../app/actions.js';
import { assistantName, nameFromFrame, setAssistantName } from '../app/assistant.js';
import { accentFrame } from '../accent.js';

export const WINDOW = 'notch';
export const DO_TIMEOUT_MS = 10000;
// coreTransport only reports the link once it is up; without a word by then, say it is offline.
export const OFFLINE_AFTER_MS = 6000;

export function createNotchClient(transport, opts = {}) {
  const now = opts.now || (() => Date.now());
  const setTimer = opts.setTimeout || ((fn, ms) => setTimeout(fn, ms));
  const clearTimer = opts.clearTimeout || (id => clearTimeout(id));
  const timeoutMs = opts.timeoutMs ?? DO_TIMEOUT_MS;
  const offlineAfterMs = opts.offlineAfterMs ?? OFFLINE_AFTER_MS;
  const listeners = new Set();
  const pending = new Map();
  let model = initialModel();
  let seq = 0;

  function set(next) {
    if (next === model) return;
    model = next;
    for (const fn of [...listeners]) fn(model);
  }

  function send(frame) {
    try { return transport.send(frame) !== false; } catch { return false; }
  }

  function requestState() {
    return send({ cmd: 'app_state', window: WINDOW });
  }

  function onFrame(frame) {
    if (!frame || typeof frame !== 'object') return;
    const name = nameFromFrame(frame);
    if (name !== undefined) setAssistantName(name);
    accentFrame(frame);
    if (frame.role === 'app_done') {
      const p = pending.get(frame.id);
      if (!p) return;
      pending.delete(frame.id);
      clearTimer(p.timer);
      p.resolve({ ok: frame.ok === true, message: typeof frame.message === 'string' ? frame.message : '' });
      return;
    }
    if (wantsState(model, frame)) { requestState(); return; }
    set(reduce(model, frame, now()));
  }

  function onLink(up) {
    set(withLink(model, up));
    if (up) { requestState(); return; }
    for (const [id, p] of pending) {
      clearTimer(p.timer);
      p.resolve({ ok: false, message: `${assistantName()} went offline before it answered.` });
      pending.delete(id);
    }
  }

  // Resolves, never rejects: {ok, message}.
  function appDo(action, fields = {}) {
    if (!isAction(action)) return Promise.resolve({ ok: false, message: `${assistantName()} has no action called "${action}".` });
    seq += 1;
    const id = `notch-${now().toString(36)}-${seq}`;
    return new Promise(resolve => {
      const timer = setTimer(() => {
        if (!pending.delete(id)) return;
        resolve({ ok: false, message: `No answer from ${assistantName()} after 10 seconds.` });
      }, timeoutMs);
      pending.set(id, { resolve, timer });
      if (!send({ cmd: 'app_do', action, id, ...fields })) {
        pending.delete(id);
        clearTimer(timer);
        resolve({ ok: false, message: `${assistantName()} is offline.` });
      }
    });
  }

  async function start() {
    transport.onFrame?.(onFrame);
    transport.onLink?.(onLink);
    // The `authed` frame (the name the user gave the agent) reaches only `listen` subscribers.
    transport.listen?.(frame => {
      if (frame?.role === 'system') {
        const name = nameFromFrame(frame);
        if (name !== undefined) setAssistantName(name);
      }
    });
    const up = await transport.start?.();
    if (up === false) {
      // The real transport answers false and reports the link when it comes up; a fixture's false means offline.
      setTimer(() => { if (model.link === 'connecting') set(withLink(model, false)); }, offlineAfterMs);
    } else {
      set(withLink(model, true));
      requestState();
    }
  }

  return {
    start,
    appDo,
    requestState,
    onFrame,
    onLink,
    getModel: () => model,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    pendingCount: () => pending.size,
  };
}
