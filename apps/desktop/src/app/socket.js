// The app window's side of the app document protocol (core/app_state.py): `app_state` once, then
// `app_delta` with only the top-level keys that changed; `app_get` for detail, `app_do` for actions.
//
// This module only knows a transport: `send(frame)`, and callbacks for frames
// and for the link going up or down. Three transports exist: the core's
// WebSocket (coreTransport.js, the real one), a fixture (a plain browser,
// `?fixture=1`), and whatever a test passes.
import { appStore } from './store.js';
import { direct, restoreStage, setStageTeller } from './stage/bus.js';
import { feedVoice } from './stage/voice.js';
import { nowSec } from './clock.js';
import { isAction, isGet } from './actions.js';
import { chatReply, startChatFeed } from './chatLogic.js';
import { noteRecall } from './recall.js';
import { notePlan } from './turnPlan.js';
import { assistantName, nameFromFrame, setAssistantName } from './assistant.js';
import { accentFrame } from '../accent.js';

export const DO_TIMEOUT_MS = 10000;
// Off screen longer than this (a lid closed, a night), the document is read
// again on the way back: a delta lost while the computer slept would otherwise
// leave the window showing the old state with nothing to say it is old.
export const STALE_AFTER_HIDDEN_MS = 60000;

export function createAppSocket(transport, store = appStore, opts = {}) {
  const timeoutMs = opts.timeoutMs ?? DO_TIMEOUT_MS;
  const setTimer = opts.setTimeout || ((fn, ms) => setTimeout(fn, ms));
  const clearTimer = opts.clearTimeout || (id => clearTimeout(id));
  const now = opts.now || (() => Date.now());
  const pending = new Map(); // id -> {resolve, timer}
  let hiddenAt = 0;
  const waiting = new Map(); // "what:id" -> [{resolve, timer}]
  let seq = 0;

  function set(patch) {
    store.patch(patch);
  }

  function send(frame) {
    try {
      const out = transport.send(frame);
      if (out && typeof out.catch === 'function') return out.then(() => true, () => false);
      return Promise.resolve(out !== false);
    } catch {
      return Promise.resolve(false);
    }
  }

  function requestState() {
    return send({ cmd: 'app_state', window: 'app' });
  }

  function onFrame(frame) {
    if (!frame || typeof frame !== 'object') return;
    const { role } = frame;
    // The assistant's name rides the document (health.settings.agent_name): a rename shows everywhere at once.
    const name = nameFromFrame(frame);
    if (name !== undefined) setAssistantName(name);
    // So does the accent colour (health.settings.accent): Settings and the wizard change it for every window.
    accentFrame(frame);
    if (role === 'app_state') {
      if (frame.data && typeof frame.data === 'object') {
        set({ data: frame.data, link: 'ready', error: '', linkUp: true });
        // What the agent left on stage is drawn again (the window was closed, or the link dropped).
        if (opts.stage !== false) restoreStage(frame.data.stage);
      }
    } else if (role === 'app_delta') {
      const current = store.getState().data;
      // A delta before the first document has nothing to patch; ask for it.
      if (!current) { requestState(); return; }
      const delta = frame.data;
      if (!delta || typeof delta !== 'object') return;
      let changed = false;
      const next = { ...current };
      for (const k of Object.keys(delta)) {
        if (!Object.is(next[k], delta[k])) { next[k] = delta[k]; changed = true; }
      }
      if (changed) set({ data: next });
    } else if (role === 'app_item') {
      const key = `${frame.what}:${frame.id}`;
      const list = waiting.get(key);
      if (!list) return;
      waiting.delete(key);
      for (const w of list) {
        clearTimer(w.timer);
        w.resolve({
          ok: !frame.error && !!frame.data,
          data: frame.data || null,
          message: typeof frame.error === 'string' ? frame.error : (frame.data ? '' : 'Nothing came back for this.'),
        });
      }
    } else if (role === 'app_done') {
      const p = pending.get(frame.id);
      if (!p) return;
      pending.delete(frame.id);
      clearTimer(p.timer);
      p.resolve({
        ok: frame.ok === true,
        message: typeof frame.message === 'string' ? frame.message : '',
        undo: typeof frame.undo === 'string' ? frame.undo : '',
        turn: typeof frame.turn === 'string' ? frame.turn : '',
      });
    } else if (role === 'app_show' || role === 'app_scene' || role === 'app_clear') {
      // The agent directing the stage (core/stage.py; src/app/stage/bus.js).
      //   {"role":"app_show","what":"view|task|text","id":"…","data":{…},"card":{…},"ttl":0}
      //   {"role":"app_scene","scene":"calm"}   {"role":"app_clear","what":"view","id":"today"}
      // A view arrives with its part of STATE: that is the freshest copy there is.
      if (role === 'app_show' && frame.what === 'view' && frame.data && typeof frame.data === 'object' && !Array.isArray(frame.data)) {
        const current = store.getState().data;
        const key = frame.id === 'settings' ? 'health' : frame.id;
        if (current && typeof key === 'string' && key in current && Object.keys(frame.data).length > 0) set({ data: { ...current, [key]: frame.data } });
      }
      if (opts.stage !== false) direct(frame);
    } else if (role === 'app_reply') {
      // A live turn's reply (app_reply): `text` is the whole reply so far, about
      // ten frames a second, then one with `final: true`. `turn` matches
      // app_done.turn for an `ask`; `origin` is app | voice | phone. Kept beside
      // the document so it survives a delta.
      if (typeof frame.text === 'string') {
        const origin = typeof frame.origin === 'string' ? frame.origin : '';
        set({ reply: { id: frame.id || '', turn: frame.turn || '', text: frame.text, final: frame.final === true, origin, at: nowSec() } });
        // Every live turn's reply is a row of the Chat view (several turns may stream at once).
        if (opts.chat !== false) chatReply(frame, nowSec());
        // The same frame is the conversation on the stage, for a turn from anywhere.
        if (opts.stage !== false) feedVoice({ k: 'answer', turn: frame.turn || '', text: frame.text, final: frame.final === true, origin });
      }
    } else if (role === 'memory_used') {
      // The agent used these memories in a live turn: the Brain lights them (recall.js).
      noteRecall(frame);
    } else if (role === 'turn_plan') {
      // A live turn's step plan, whole, on every update; `done: true` once it ended (turnPlan.js).
      notePlan(frame);
    }
  }

  function onLink(up) {
    if (up) {
      // Every (re)connect starts from the whole document: deltas sent while the
      // link was down are gone. Until it arrives the line is up but not current
      // (the stage's pill says "Reconnecting").
      if (store.getState().link !== 'ready') set({ linkUp: true });
      requestState();
    } else {
      // When the line dropped: the pill's "Last seen 12 min ago" (stage/caption.js healthPill).
      set({ link: 'offline', linkUp: false, downAt: now() });
      for (const [id, p] of pending) {
        clearTimer(p.timer);
        p.resolve({ ok: false, message: `${assistantName()} went offline before it answered.`, undo: '' });
        pending.delete(id);
      }
    }
  }

  // Resolves, never rejects: {ok, message, undo}. A caller shows `message`
  // either way, so a refusal and a timeout read the same as a success does.
  function appDo(action, fields = {}) {
    // A name that is not in actions.json is not sent: the core has no such action.
    if (!isAction(action)) return Promise.resolve({ ok: false, message: `${assistantName()} has no action called "${action}".`, undo: '' });
    seq += 1;
    const id = `req-${Date.now().toString(36)}-${seq}`;
    // The frame's `id` is only the request id (echoed in app_done). What the
    // action acts on travels as `target`. A caller that still says `id` means
    // the target, so it is moved rather than allowed to overwrite the request id.
    const { id: legacy, target = legacy, ...rest } = fields;
    const frame = { cmd: 'app_do', action, id, ...rest };
    if (target !== undefined) frame.target = target;
    return new Promise(resolve => {
      const timer = setTimer(() => {
        if (!pending.delete(id)) return;
        resolve({ ok: false, message: `No answer from ${assistantName()} after 10 seconds.`, undo: '' });
      }, timeoutMs);
      pending.set(id, { resolve, timer });
      send(frame).then(sent => {
        if (sent || !pending.delete(id)) return;
        clearTimer(timer);
        resolve({ ok: false, message: `${assistantName()} is offline.`, undo: '' });
      });
    });
  }

  function appGet(what, id) {
    if (!isGet(what)) return Promise.resolve({ ok: false, data: null, message: `${assistantName()} has nothing called "${what}" to open.` });
    const key = `${what}:${id}`;
    return new Promise(resolve => {
      const timer = setTimer(() => {
        const list = (waiting.get(key) || []).filter(w => w.resolve !== resolve);
        if (list.length) waiting.set(key, list); else waiting.delete(key);
        resolve({ ok: false, data: null, message: `No answer from ${assistantName()} after 10 seconds.` });
      }, timeoutMs);
      const list = waiting.get(key) || [];
      const first = list.length === 0;
      list.push({ resolve, timer });
      waiting.set(key, list);
      if (!first) return;
      send({ cmd: 'app_get', what, id }).then(sent => {
        if (sent) return;
        const all = waiting.get(key) || [];
        waiting.delete(key);
        for (const w of all) {
          clearTimer(w.timer);
          w.resolve({ ok: false, data: null, message: `${assistantName()} is offline.` });
        }
      });
    });
  }

  // The user is looking now (the window came to the front, or back on screen).
  function seen() {
    const away = hiddenAt ? now() - hiddenAt : 0;
    hiddenAt = 0;
    if (away > STALE_AFTER_HIDDEN_MS && store.getState().link !== 'offline') requestState();
    return send({ cmd: 'app_seen', window: 'app', open: true });
  }

  // The window went off screen (closed to the tray, minimised): the core stops
  // counting it as looked at until `seen()` says it is back.
  function hidden() {
    if (!hiddenAt) hiddenAt = now();
    return send({ cmd: 'app_seen', window: 'app', open: false });
  }

  // The user closed something the agent had put on the stage (a panel's ×, Esc,
  // "That's all"): the core takes it off its own list, so a reconnect does not
  // draw it again. `window: "app"` tells the core not to send the clear back.
  // With no `what`, everything.
  function clearStage(what = '', id = '') {
    const frame = { cmd: 'app_clear', window: 'app' };
    if (what) { frame.what = String(what); frame.id = String(id || ''); }
    return send(frame);
  }

  function start() {
    transport.onFrame?.(onFrame);
    transport.onLink?.(onLink);
    return Promise.resolve(transport.start?.()).then(up => {
      if (up === false) set({ link: 'offline' });
      else requestState();
    });
  }

  return { start, onFrame, onLink, requestState, appDo, appGet, seen, hidden, clearStage, pendingCount: () => pending.size };
}

// The live socket for the window. `connect` picks the transport once; views
// import `socket` and call `socket.appDo(...)`.
export const socket = {
  impl: null,
  transport: null,
  // Raw frames for features outside the app document (setup wizard, push-to-talk).
  send: frame => (socket.transport ? socket.transport.send(frame) : false),
  listen: fn => (socket.transport?.listen ? socket.transport.listen(fn) : () => {}),
  appDo: (action, fields) => (socket.impl ? socket.impl.appDo(action, fields)
    : Promise.resolve({ ok: false, message: `${assistantName()} is not connected yet.`, undo: '' })),
  appGet: (what, id) => (socket.impl ? socket.impl.appGet(what, id)
    : Promise.resolve({ ok: false, data: null, message: `${assistantName()} is not connected yet.` })),
  seen: () => socket.impl?.seen(),
  hidden: () => socket.impl?.hidden(),
  requestState: () => socket.impl?.requestState(),
};

export function hasTauri() {
  return typeof window !== 'undefined' && !!window.__TAURI_INTERNALS__;
}

export function wantsFixture() {
  if (typeof window === 'undefined') return true;
  let q = '';
  try { q = new URLSearchParams(window.location.search).get('fixture') || ''; } catch {}
  let token = '';
  try { token = new URLSearchParams(window.location.search).get('token') || ''; } catch {}
  return q !== '' || (!hasTauri() && !token);       // ?token= in a plain browser talks to the real core
}

export async function connect(store = appStore) {
  let transport;
  if (wantsFixture()) {
    const { fixtureTransport } = await import('./fixtures/transport.js');
    let name = '1';
    try { name = new URLSearchParams(window.location.search).get('fixture') || '1'; } catch {}
    transport = await fixtureTransport(name);
  } else {
    const { coreTransport } = await import('./coreTransport.js');
    transport = coreTransport();
  }
  socket.transport = transport;
  // The `authed` frame (the name the user gave the agent) reaches only `listen` subscribers, never
  // onFrame, so this subscribes before the transport starts.
  transport.listen?.(frame => {
    const name = nameFromFrame(frame);
    if (name !== undefined) setAssistantName(name);
  });
  socket.impl = createAppSocket(transport, store);
  setStageTeller((what, id) => socket.impl?.clearStage(what, id));
  // The user's spoken words become rows of the Chat view as the voice feed hears them.
  startChatFeed(nowSec);
  await socket.impl.start();
  // Tell the core when this window stops being on screen and when it is
  // back: "while you were away" moves forward only while the user looks.
  if (typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'hidden') socket.impl?.hidden();
      else socket.impl?.seen();
    });
    // Focus says the same thing as becoming visible: a window raised from behind
    // another never fires visibilitychange.
    window.addEventListener?.('focus', () => socket.impl?.seen());
  }
  return socket.impl;
}
