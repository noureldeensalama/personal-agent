// The notch: a small always-on-top pill at the top centre of the screen, just under the menu bar. At rest it is
// the agent's presence (a small orb and one line); when an approval is waiting it grows into a card with the exact
// action and Allow once / Deny, so the user can answer without opening the main window; while a reply streams it
// shows the reply's newest line. Clicking the pill (not a button) brings the main window forward.
//
// Its own window, its own core connection (client.js), none of the main window's views. Design mode: open
// notch.html?fixture=1 in a browser (calm | empty | long | offline as the main window has them; &ask=<words> plays
// a streamed reply; &theme=light).
import React, { useCallback, useEffect, useLayoutEffect, useReducer, useRef, useState, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import '../tokens.css';
import './notch.css';
import { createNotchClient } from './client.js';
import { CARD, cardLines, clockLeft, notchView, replyPhase, resizePlan, SETTLE_MS, windowSize } from './notchLogic.js';
import { assistantName, subscribeAssistantName } from '../app/assistant.js';
import { ACCENT_KEY, applyAccent, bootAccent } from '../accent.js';

const THEME_KEY = 'pa-theme';
const isTauri = typeof window !== 'undefined' && !!window.__TAURI_INTERNALS__;
const params = (() => { try { return new URLSearchParams(window.location.search); } catch { return new URLSearchParams(); } })();

async function invoke(cmd, args) {
  if (!isTauri) return null;
  const { invoke: call } = await import('@tauri-apps/api/core');
  return call(cmd, args);
}

// The same choice the main window makes (the two windows share localStorage), followed live when it changes there.
function applyTheme() {
  const mq = window.matchMedia('(prefers-color-scheme: dark)');
  const set = () => {
    let choice = 'dark';
    try { choice = params.get('theme') || localStorage.getItem(THEME_KEY) || 'dark'; } catch {}
    const light = choice === 'light' || (choice === 'auto' && !mq.matches);
    document.documentElement.dataset.theme = light ? 'light' : 'dark';
  };
  set();
  mq.addEventListener?.('change', set);
  window.addEventListener('storage', e => { if (e.key === THEME_KEY) set(); });
}

// The accent: the cached one at once, then the core's (client.js), and the main window's change as it happens (the
// two windows share localStorage, and a write there is a `storage` event here).
function applyAccentNow() {
  bootAccent();
  window.addEventListener('storage', e => { if (e.key === ACCENT_KEY && e.newValue) applyAccent(e.newValue); });
}

async function pickTransport() {
  const fixture = params.get('fixture') || '';
  if (fixture || (!isTauri && !params.get('token'))) {
    const { fixtureTransport } = await import('../app/fixtures/transport.js');
    return { transport: await fixtureTransport(fixture || '1'), design: true };
  }
  const { coreTransport } = await import('../app/coreTransport.js');
  return { transport: coreTransport(), design: false };
}

function useName() {
  return useSyncExternalStore(subscribeAssistantName, assistantName, assistantName);
}

// The clock: read fresh at every render, and a render forced once a second only while something on the pill
// counts down or times out.
function useNow(active) {
  const [, tick] = useReducer(n => n + 1, 0);
  useEffect(() => {
    if (!active) return undefined;
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [active]);
  return Date.now();
}

// The native window follows the pill: grown before the pill grows, shrunk after it has settled (resizePlan).
function useWindowSize(size) {
  const last = useRef(null);
  const later = useRef(0);
  useEffect(() => {
    const target = windowSize(size);
    clearTimeout(later.current);
    const plan = resizePlan(last.current, target);
    const apply = box => {
      last.current = box;
      invoke('notch_resize', { width: box.w, height: box.h }).catch(() => {});
    };
    if (plan.now) apply(plan.now);
    if (plan.later) later.current = setTimeout(() => apply(plan.later), SETTLE_MS);
    return () => clearTimeout(later.current);
  }, [size.w, size.h]);
}

function ShieldIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3l7 3v5.5c0 4.3-2.9 8.1-7 9.5-4.1-1.4-7-5.2-7-9.5V6z" />
      <path d="M9 12l2 2 4-4" />
    </svg>
  );
}

// The approval as a card under the pill's own row. It stays mounted through the collapse (the last one shown),
// clipped by the shrinking pill, and is inert while closed so the keyboard never lands in it.
function ApprovalBody({ item, size, open, expired, busy, onAnswer, titleRef }) {
  const high = item.risk === 'high';
  const titleId = `notch-title-${item.id}`;
  const box = { '--body-w': `${size.w - 2}px`, '--body-h': `${size.h - CARD.head}px` };
  return (
    <div className="notch-body" style={box} aria-hidden={open ? undefined : 'true'} inert={open ? undefined : ''}>
      {high && <p className="notch-risk"><ShieldIcon />High risk</p>}
      <p className="notch-title" id={titleId} title={item.title} ref={titleRef}>{item.title}</p>
      {item.detail ? (
        // Exactly what will happen, word for word: this is what is approved.
        <pre className="notch-detail" tabIndex={0} aria-label="Exactly what will happen">{item.detail}</pre>
      ) : null}
      <div className="notch-actions">
        <button type="button" className="notch-btn notch-btn-primary" disabled={busy || expired} aria-describedby={titleId}
          onClick={() => onAnswer('approve', item)}>Allow once</button>
        <button type="button" className="notch-btn" disabled={busy || expired} aria-describedby={titleId}
          onClick={() => onAnswer('deny', item)}>Deny</button>
      </div>
    </div>
  );
}

function Notch({ client, design }) {
  const model = useSyncExternalStore(client.subscribe, client.getModel, client.getModel);
  const name = useName();
  const [note, setNote] = useState(null);
  const [answered, setAnswered] = useState(() => new Set());
  const [busy, setBusy] = useState(false);
  const [ticking, setTicking] = useState(true);
  const now = useNow(ticking);
  const view = notchView({ model, name, nowMs: now, note, answered });
  // The card's height is estimated from the title's length; the title is then measured as drawn (at the card's
  // final width) and the card takes the difference, so a title that wraps sooner never pushes the buttons out.
  const titleRef = useRef(null);
  const [drawn, setDrawn] = useState({ id: '', title: '', lines: 0 });
  if (view.mode === 'approval' && drawn.id === view.approval.id && drawn.title === view.approval.title) {
    const fix = (drawn.lines - cardLines(view.approval).titleLines) * CARD.titleLine;
    if (fix) view.size = { ...view.size, h: view.size.h + fix };
  }
  // Tick while a clock or a timeout is on screen (an approval's time left, a note, a reply on hold); at rest the
  // pill changes only when a frame arrives.
  const needsClock = view.mode !== 'rest' || replyPhase(model.reply, now) !== '';
  useEffect(() => { setTicking(needsClock); }, [needsClock]);
  useWindowSize(view.size);

  // The last approval stays drawn (and sized) through the collapse, clipped by the shrinking pill.
  const lastApproval = useRef(null);
  if (view.approval) lastApproval.current = { item: view.approval, size: view.size };
  const shown = lastApproval.current;
  useLayoutEffect(() => {
    const el = titleRef.current;
    if (!shown || !el) return;
    const lines = Math.max(1, Math.min(CARD.titleMax, Math.round(el.getBoundingClientRect().height / CARD.titleLine)));
    if (drawn.id !== shown.item.id || drawn.title !== shown.item.title || drawn.lines !== lines) {
      setDrawn({ id: shown.item.id, title: shown.item.title, lines });
    }
  });

  const answer = useCallback(async (action, item) => {
    setBusy(true);
    const res = await client.appDo(action, { target: item.id, scope: 'once' });
    setBusy(false);
    const message = res.message || (res.ok ? (action === 'approve' ? 'Allowed once.' : 'Denied.') : 'That did not go through.');
    if (res.ok) setAnswered(prev => new Set(prev).add(item.id));
    setNote({ ok: res.ok, message, at: Date.now() });
  }, [client]);

  const openMain = () => { invoke('show_main').catch(() => {}); };

  const aside = view.mode === 'approval' && view.left !== null
    ? <span className={`notch-aside${view.left < 60 ? ' notch-aside-low' : ''}`}>{view.expired ? 'expired' : `${clockLeft(view.left)} left`}</span>
    : null;
  const high = view.mode === 'approval' && view.approval.risk === 'high';

  return (
    <div className="notch-frame">
      <div
        className={`notch${high ? ' notch-high' : ''}`}
        data-mode={view.mode}
        data-state={view.state}
        style={{ '--w': `${view.size.w}px`, '--h': `${view.size.h}px` }}
      >
        <button type="button" className="notch-head" onClick={openMain} title={`Open ${name}`}>
          <span className="notch-orb" aria-hidden="true" />
          <span
            className={`notch-line${view.tone ? ` notch-line-${view.tone}` : ''}`}
            role={view.tone === 'bad' ? 'alert' : undefined}
            aria-live={view.mode === 'reply' ? 'off' : 'polite'}
          >
            {view.line}
          </span>
          {aside}
          <span className="visually-hidden">. Open {name}</span>
        </button>
        {shown && (
          <ApprovalBody
            item={shown.item}
            size={shown.size}
            titleRef={titleRef}
            open={view.mode === 'approval'}
            expired={view.mode === 'approval' && view.expired}
            busy={busy}
            onAnswer={answer}
          />
        )}
      </div>
      {design && <span className="notch-design-tag" aria-hidden="true">design mode</span>}
    </div>
  );
}

async function main() {
  applyTheme();
  applyAccentNow();
  const { transport, design } = await pickTransport();
  if (design) document.documentElement.classList.add('notch-design');
  const client = createNotchClient(transport, design ? { offlineAfterMs: 0 } : {});
  createRoot(document.getElementById('root')).render(<Notch client={client} design={design} />);
  await client.start();
  // Design mode: `&ask=<words>` asks the fixture once the document is in, to play a streamed reply.
  const ask = design ? params.get('ask') : '';
  if (ask) {
    const off = client.subscribe(m => {
      if (!m.data) return;
      off();
      client.appDo('ask', { text: ask });
    });
  }
}

main().catch(error => { console.error(`notch: ${error?.stack || error}`); });
