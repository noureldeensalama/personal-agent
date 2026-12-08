// Chat: the whole conversation with the agent (its one session), with what you
// say by voice and every live turn's reply as it streams. Your words show the
// moment you send them; the agent's reply replaces itself frame by frame; a
// running turn shows its step and one Stop. The list stays at its end unless
// you scroll up, and then a "New reply" pill brings you back. The stage's
// "full reply ↗" opens this view at that turn.
import React, { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { shallowEqual, useAppState, useLink, useStore } from '../store.js';
import { ScrollContext, useAct, useAssistantName, useNow, useWindowed } from '../hooks.js';
import { Btn, LinkState, Note, Skeleton } from '../ui.jsx';
import { hhmm, span } from '../format.js';
import { useNav } from '../nav.js';
import { ask, composeStore } from '../ask.js';
import { chatEvent, chatFocusKey, chatRows, chatStore, followUps, pinAfterScroll, turnOf } from '../chatLogic.js';
import { loadLatest, loadOlder } from '../chat.js';
import { replyBody } from '../chatText.jsx';
import { replyPlainText } from '../../cards.js';
import { CardContext, CardScope, openExternal } from '../../uiContext.js';
import { startFeed } from '../stage/feed.js';
import { ArrowIcon, CheckIcon, CopyIcon, StopIcon } from '../appIcons.jsx';
import TurnPlan from '../StepPlan.jsx';
import { planStore } from '../turnPlan.js';

const plansOf = s => s.turns;

const EMPTY = Object.freeze([]);
const ORIGIN = { voice: 'voice', phone: 'phone' };
const FROM_VIEW = '[from view] ';
const REFRESH_MS = 1200; //  after a final reply, the history is read again (Hermes writes it as the turn ends)
const OLDER_PX = 160; //     this close to the top, the page before is read
const FIELD_MAX_PX = 200;
const CHAT_WINDOW_OVER = 400; // rows before the list windows itself

// Put the held row `a` ({key, top}) `top` px below the scroller's top: exactly when it is mounted, else from the
// window's measured or estimated offsets (the next render, with the row mounted, corrects it).
function placeRow(el, a, w, rows) {
  const box = el.getBoundingClientRect();
  const node = el.querySelector(`[data-key="${a.key}"]`);
  if (node) {
    const delta = node.getBoundingClientRect().top - box.top - a.top;
    if (Math.abs(delta) >= 1) el.scrollTop += delta;
    return;
  }
  const i = rows.findIndex(r => r.key === a.key);
  if (i < 0 || !w || !w.windowed) return;
  const list = w.listRef.current;
  const listTop = list ? list.getBoundingClientRect().top - box.top + el.scrollTop : 0;
  el.scrollTop = Math.max(0, listTop + w.offsetOf(i) - a.top);
}

// The message at the top of the view, to hold: the first one on screen, else (scrolled into rows not mounted yet)
// the one the window's offsets put there. Only a message: a day line moves when an earlier page brings its day.
function rowAtTop(el, w, rows) {
  const box = el.getBoundingClientRect();
  const seen = [...el.querySelectorAll('.chat-li-msg[data-key]')].find(n => {
    const r = n.getBoundingClientRect();
    return r.bottom > box.top && r.top < box.bottom;
  });
  if (seen) return { key: seen.dataset.key, top: seen.getBoundingClientRect().top - box.top };
  if (!w || !w.windowed || !rows.length) return null;
  const list = w.listRef.current;
  const listTop = list ? list.getBoundingClientRect().top - box.top + el.scrollTop : 0;
  let i = 0;
  while (i + 1 < rows.length && listTop + w.offsetOf(i + 1) <= el.scrollTop) i += 1;
  while (i < rows.length && rows[i].kind !== 'msg') i += 1;
  return i < rows.length ? { key: rows[i].key, top: listTop + w.offsetOf(i) - el.scrollTop } : null;
}

const useIsoLayoutEffect = typeof window !== 'undefined' && window.document?.createElement && !globalThis.process?.versions?.node ? useLayoutEffect : useEffect;

function reducedMotion() {
  try { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch { return false; }
}

// Row objects are rebuilt on every change; the ones that did not change keep
// their identity so a memoised row does not draw again while another streams.
function useStableRows(rows) {
  const cache = useRef(new Map());
  return useMemo(() => {
    const next = new Map();
    const out = rows.map(row => {
      const had = cache.current.get(row.key);
      const keep = had && shallowEqual(had, row) ? had : row;
      next.set(row.key, keep);
      return keep;
    });
    cache.current = next;
    return out;
  }, [rows]);
}

function Meta({ row, children }) {
  const origin = ORIGIN[row.origin];
  if (!row.at && !origin && !children) return null;
  return (
    <div className="chat-meta">
      {row.at > 0 && <time className="num" dateTime={new Date(row.at * 1000).toISOString()}>{hhmm(row.at)}</time>}
      {origin && <span className="chat-origin">{origin}</span>}
      {children}
    </div>
  );
}

function CopyBtn({ text }) {
  const [done, setDone] = useState(false);
  useEffect(() => {
    if (!done) return undefined;
    const t = setTimeout(() => setDone(false), 1500);
    return () => clearTimeout(t);
  }, [done]);
  const copy = () => {
    try {
      const out = navigator.clipboard && navigator.clipboard.writeText(replyPlainText(text));
      if (out && typeof out.catch === 'function') out.catch(() => {});
    } catch { /* no clipboard */ }
    setDone(true);
  };
  return (
    <button type="button" className="chat-act" onClick={copy} aria-label={done ? 'Copied' : 'Copy reply'} title="Copy">
      {done ? <CheckIcon /> : <CopyIcon />}
    </button>
  );
}

const Mine = memo(function Mine({ row, focused }) {
  const view = row.text.startsWith(FROM_VIEW);
  const text = view ? row.text.slice(FROM_VIEW.length) : row.text;
  const retry = () => {
    chatEvent({ type: 'drop', id: row.id });
    ask(text);
  };
  return (
    <div className={`chat-msg chat-you${focused ? ' chat-focus' : ''}${row.state === 'sending' ? ' chat-sending' : ''}`} data-turn={row.turn || undefined}>
      <div className="chat-bubble">
        <p className="chat-you-text">{text}</p>
      </div>
      <Meta row={row}>
        {view && <span className="chat-origin">from a view</span>}
        {row.state === 'sending' && <span className="chat-wait">Sending…</span>}
      </Meta>
      {row.state === 'failed' && (
        <p className="chat-failed" role="alert">
          <span>{`Not sent: ${row.message}`}</span>
          <Btn small kind="quiet" onClick={retry}>Try again</Btn>
        </p>
      )}
    </div>
  );
});

const Reply = memo(function Reply({ row, focused }) {
  const body = useMemo(() => replyBody(row.text, !!row.streaming), [row.text, row.streaming]);
  return (
    <div className={`chat-msg chat-agent${row.streaming ? ' chat-streaming' : ''}${focused ? ' chat-focus' : ''}`} data-turn={row.turn || undefined}>
      {/* The steps it took, folded to one line once the turn is done (while it runs, the working row has them). */}
      {!row.streaming && row.turn && <TurnPlan turn={row.turn} />}
      <div className="chat-body">
        <CardScope.Provider value={row.key}>{body}</CardScope.Provider>
        {row.streaming && <span className="chat-caret" aria-hidden="true" />}
      </div>
      {row.cut && <p className="chat-cut">The rest of this reply is too long for the window; it is all in the conversation itself.</p>}
      {!row.streaming && (
        <Meta row={row}>
          <CopyBtn text={row.text} />
        </Meta>
      )}
    </div>
  );
});

function Working({ row }) {
  const act = useAct();
  const name = useAssistantName();
  const now = useNow(1);
  return (
    <>
      <div className="chat-working" role="status" aria-label={`${name} is working: ${row.step || 'thinking'}`}>
        <span className="live-dot" aria-hidden="true" />
        <span className="chat-step">{row.step || 'Thinking'}</span>
        {row.started > 0 && now - row.started >= 2 && <span className="chat-elapsed num">{span(now - row.started)}</span>}
        {row.stop && (
          <Btn small kind="quiet" disabled={act.busy} onClick={() => act.run('stop', { target: row.stop })} aria-label="Stop this turn">
            <StopIcon /> Stop
          </Btn>
        )}
        {act.note && !act.note.ok && <Note note={act.note} />}
      </div>
      {/* The plan for a job of three or more steps, as the agent works through it. */}
      {row.turn && <TurnPlan turn={row.turn} live />}
    </>
  );
}

function Row({ row, focused }) {
  if (row.kind === 'day') return <div className="chat-day" role="separator" aria-label={row.label}><span>{row.label}</span></div>;
  if (row.kind === 'working') return <Working row={row} />;
  return row.role === 'user' ? <Mine row={row} focused={focused} /> : <Reply row={row} focused={focused} />;
}

function ChatList({ rows, focusKey, onWindow }) {
  // Windowed only when very long: rows mounting and measuring above the view mean scroll corrections, and in
  // WebKit's web view a correction stops a trackpad fling dead.
  const keys = useMemo(() => rows.map(r => r.key), [rows]);
  const w = useWindowed(rows.length, 96, 6, true, { keys, over: CHAT_WINDOW_OVER });
  // Before the parent's layout effect, which places rows with it.
  useIsoLayoutEffect(() => { onWindow(w); });
  const slice = w.windowed ? rows.slice(w.start, w.end) : rows;
  return (
    <ol className="chat-list" ref={w.listRef} aria-label="Conversation" data-windowed={w.windowed ? '1' : undefined} data-total={rows.length}>
      {w.padTop > 0 && <li className="rows-pad" style={{ height: w.padTop }} aria-hidden="true" />}
      {slice.map((row, i) => (
        <li key={row.key} className={`chat-li chat-li-${row.kind}`} data-key={row.key} ref={w.windowed ? w.measure(w.start + i) : undefined}>
          <Row row={row} focused={row.key === focusKey} />
        </li>
      ))}
      {w.padBottom > 0 && <li className="rows-pad" style={{ height: w.padBottom }} aria-hidden="true" />}
    </ol>
  );
}

function Composer({ live, onSend }) {
  const name = useAssistantName();
  const [text, setText] = useState('');
  const field = useRef(null);
  const compose = useStore(composeStore, s => s);
  // Space, "/" and a prefilled sentence land here while the chat is open (the strip's line steps aside).
  useEffect(() => {
    if (compose.key === 0) return;
    if (compose.text !== null) setText(compose.text);
    const el = field.current;
    if (!el) return;
    el.focus();
    const end = compose.text !== null ? compose.text.length : el.value.length;
    try { el.setSelectionRange(end, end); } catch {}
  }, [compose]);
  useIsoLayoutEffect(() => {
    const el = field.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, FIELD_MAX_PX)}px`;
  }, [text]);
  const send = () => {
    const words = text.trim();
    if (!words) return;
    // The words are in the list at once (ask -> chatEvent); a refusal shows there with Try again.
    setText('');
    onSend?.();
    ask(words);
  };
  return (
    <form className="chat-composer" onSubmit={e => { e.preventDefault(); send(); }}>
      <div className="chat-field-wrap">
        <textarea
          id="pa-chat-field"
          ref={field}
          className="chat-field"
          rows={1}
          value={text}
          onChange={e => setText(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter' && !e.shiftKey && !e.altKey && !e.metaKey && !e.ctrlKey && !e.nativeEvent?.isComposing) {
              e.preventDefault();
              send();
            } else if (e.key === 'Escape') {
              e.preventDefault();
              e.currentTarget.blur();
            }
          }}
          placeholder={live ? `Message ${name} (it takes this after the current one)` : `Message ${name}`}
          aria-label={`Write to ${name}`}
          aria-keyshortcuts="Space /"
          autoComplete="off"
        />
        <button type="submit" className="chat-send" disabled={!text.trim()} aria-label="Send" title="Send (↵)">
          <ArrowIcon />
        </button>
      </div>
      <p className="chat-hint" aria-hidden="true"><kbd>↵</kbd> send <kbd>⇧↵</kbd> new line <kbd>esc</kbd> leave</p>
    </form>
  );
}

/**
 * The conversation and its composer, without the page frame: the Chat view's
 * body, and what the stage shows beside the orb for "show chat".
 */
export function ChatContent() {
  const name = useAssistantName();
  const chat = useStore(chatStore, s => s);
  const live = useAppState(d => d.strip?.live) || EMPTY;
  const { link } = useLink();
  const { view, sel, seq } = useNav();
  const target = view === 'chat' ? sel : '';
  // Asked for again (a second click on the same answer) places it again: the key carries nav's `seq`.
  const targetKey = chatFocusKey(target, seq);
  const minute = useNow(60);
  const built = useMemo(() => chatRows(chat, live, minute), [chat, live, minute]);
  const rows = useStableRows(built);
  // A plan step moving grows the running turn's row: drawn again here so the end stays in view while pinned.
  useStore(planStore, plansOf);
  const scroller = useRef(null);
  const pinned = useRef(true);
  const windowRef = useRef(null);
  const [unseen, setUnseen] = useState(false);
  const [focusKey, setFocusKey] = useState('');
  const focused = useRef('');
  // Scroll anchoring of its own (WKWebView has none): while the user is not at the end, the row at the top of the view
  // ({key, top: px below the scroller's top}) is noted after every scroll and every render, and put back where it
  // was after the next render, so an earlier page going in above, rows measured as they mount, or a reply growing
  // below never moves what the user is reading. A turn from the stage is brought in the same way.
  const anchor = useRef(null);
  const rowsRef = useRef(rows);
  rowsRef.current = rows;
  const note = () => {
    const el = scroller.current;
    anchor.current = el && !pinned.current ? rowAtTop(el, windowRef.current, rowsRef.current) : null;
  };

  // Read the newest page when the chat opens, when the link comes back, and a moment after a reply is final.
  useEffect(() => { startFeed(); loadLatest(); }, []);
  const wasOffline = useRef(false);
  useEffect(() => {
    if (link === 'offline') { wasOffline.current = true; return; }
    if (link === 'ready' && wasOffline.current) { wasOffline.current = false; loadLatest(); }
  }, [link]);
  const firstStale = useRef(chat.stale);
  useEffect(() => {
    if (chat.stale === firstStale.current) return undefined;
    const t = setTimeout(loadLatest, REFRESH_MS);
    return () => clearTimeout(t);
  }, [chat.stale]);

  const follow = useMemo(() => followUps(rows), [rows]);
  const cardApi = useMemo(() => ({
    send: text => ask(text).then(r => r.ok),
    followUpFor: key => follow.after.get(key),
    askFor: key => follow.before.get(key) || '',
    openUrl: openExternal,
  }), [follow]);

  // The end of the list: what is new, and how far the newest reply has got.
  const last = rows[rows.length - 1];
  const tip = last ? `${last.key}:${last.kind === 'msg' ? last.text.length : last.step}` : '';

  const toBottom = useCallback((smooth = false) => {
    const el = scroller.current;
    if (!el) return;
    pinned.current = true;
    anchor.current = null;
    setUnseen(false);
    if (smooth && !reducedMotion() && typeof el.scrollTo === 'function') el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    else el.scrollTop = el.scrollHeight;
  }, []);

  // Pinned to the end, every render keeps the end in view (a reply growing, a row measured); else the noted row
  // goes back where it was.
  useIsoLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const a = anchor.current;
    if (pinned.current) el.scrollTop = el.scrollHeight;
    else if (a && rows.some(r => r.key === a.key)) placeRow(el, a, windowRef.current, rows);
    note();
  });
  // Scrolled up while something new arrived: a pill says so.
  const lastTip = useRef(tip);
  useEffect(() => {
    if (tip === lastTip.current) return;
    lastTip.current = tip;
    if (!pinned.current) setUnseen(true);
  }, [tip]);

  // "Full reply ↗" on the stage: open at that turn, and mark it for a moment. It is placed at once (a scroll event
  // still on its way must find it there, not at the end) and again once the rows round it are mounted and measured.
  useEffect(() => {
    if (!target || focused.current === targetKey) return;
    const row = turnOf(rows, target);
    if (!row) return;
    focused.current = targetKey;
    pinned.current = false;
    setUnseen(false);
    const place = () => {
      const el = scroller.current;
      if (!el) return;
      anchor.current = { key: row.key, top: 24 };
      placeRow(el, anchor.current, windowRef.current, rowsRef.current);
    };
    place();
    const frame = typeof requestAnimationFrame === 'function' ? requestAnimationFrame : fn => setTimeout(fn, 16);
    frame(() => frame(place));
    setFocusKey(row.key);
  }, [target, targetKey, rows]);
  useEffect(() => {
    if (!focusKey) return undefined;
    const t = setTimeout(() => setFocusKey(''), 3200);
    return () => clearTimeout(t);
  }, [focusKey]);

  // The page before; the row at the top stays put while it goes in above (the anchoring above).
  const earlier = () => { loadOlder(); };
  // A move up lets go of the end at once: within 80 px of the end it would still count as "at the end", so while a
  // reply streamed every render would pull the view back down and there would be no scrolling up at all.
  const lastTop = useRef(0);
  const letGo = () => {
    pinned.current = false;
    note();
  };
  const onWheel = e => { if (e.deltaY < 0) letGo(); };
  const onKeyDown = e => { if (e.key === 'PageUp' || e.key === 'ArrowUp' || e.key === 'Home') letGo(); };
  const onScroll = () => {
    const el = scroller.current;
    if (!el) return;
    pinned.current = pinAfterScroll(pinned.current, lastTop.current, el);
    lastTop.current = el.scrollTop;
    if (pinned.current) setUnseen(false);
    note();
    if (el.scrollTop < OLDER_PX && chat.more && chat.older !== 'loading' && chat.older !== 'error') earlier();
  };

  const hasRows = rows.some(r => r.kind === 'msg');
  const running = rows.some(r => r.kind === 'working');
  let body;
  if (!hasRows && (chat.status === 'idle' || chat.status === 'loading')) {
    body = <div className="chat-state" role="status" aria-label="Loading the conversation"><Skeleton rows={6} /></div>;
  } else if (!hasRows && chat.status === 'error') {
    body = (
      <div className="view-state chat-state" role="alert">
        <h2>Could not load the conversation</h2>
        <p>{chat.error}</p>
        <Btn onClick={() => loadLatest()}>Try again</Btn>
      </div>
    );
  } else if (!hasRows && !running) {
    body = (
      <div className="chat-empty">
        <p className="chat-empty-line">Nothing said yet.</p>
        <p className="chat-empty-sub">Ask {name} anything below. What you say aloud and send from your phone lands here too.</p>
      </div>
    );
  } else {
    body = (
      <>
        {chat.more && (
          <div className="chat-older">
            {chat.older === 'error'
              ? <><span>Earlier messages could not be read.</span><Btn small kind="quiet" onClick={earlier}>Try again</Btn></>
              : <Btn small kind="quiet" disabled={chat.older === 'loading'} onClick={earlier}>{chat.older === 'loading' ? 'Reading earlier messages…' : 'Earlier messages'}</Btn>}
          </div>
        )}
        {chat.error && chat.status === 'ready' && (
          <p className="chat-stale" role="status">{`Could not refresh: ${chat.error}`} <Btn small kind="quiet" onClick={() => loadLatest()}>Try again</Btn></p>
        )}
        <CardContext.Provider value={cardApi}>
          <ChatList rows={rows} focusKey={focusKey} onWindow={w => { windowRef.current = w; }} />
        </CardContext.Provider>
      </>
    );
  }

  return (
    <div className="vc vc-split chat">
      <div className="chat-scroll" ref={scroller} onScroll={onScroll} onWheel={onWheel} onKeyDown={onKeyDown} tabIndex={-1}>
        <ScrollContext.Provider value={scroller}>
          <div className="chat-col">{body}</div>
        </ScrollContext.Provider>
      </div>
      {unseen && (
        <button type="button" className="chat-pill" onClick={() => toBottom(true)}>
          New reply <span aria-hidden="true">↓</span>
        </button>
      )}
      <Composer live={running} onSend={() => toBottom(false)} />
    </div>
  );
}

export default function Chat() {
  const { link, has } = useLink();
  const name = useAssistantName();
  return (
    <div className="view chat-page">
      <header className="view-head">
        <div className="view-titles">
          <h1 className="view-title">Chat</h1>
          <p className="view-sub">The same conversation as your voice and your phone</p>
        </div>
      </header>
      {has && link === 'offline' && (
        <p className="view-banner" role="status">Offline. This is what {name} last sent; what you write cannot reach it until it is back.</p>
      )}
      {has ? <ChatContent /> : <div className="view-scroll"><LinkState title="Chat" /></div>}
    </div>
  );
}
