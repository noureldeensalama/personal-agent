// What the stage can show beside the orb: one of the app's views, a card from
// a reply, one task, what happened while you were away, and the thing that
// needs you. Each is the app's own component or data in a plain frame: a
// title, a hairline, the content. No box inside a box.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useAppState, useStore } from '../store.js';
import { voiceStore } from './voice.js';
import { stripCardFences } from '../../cards.js';
import { useAct, useAssistantName, useItem, useNow, ScrollContext } from '../hooks.js';
import { Btn, Note, Chip, ItemState, doWithUndo } from '../ui.jsx';
import { clock, hhmm, groupByHour } from '../format.js';
import { cleanAway, needsRows } from '../logic.js';
import { ask } from '../ask.js';
import { VIEWS } from '../nav.js';
import { TodayContent } from '../views/Today.jsx';
import { MemoryContent } from '../views/Memory.jsx';
import { SettingsContent } from '../views/Settings.jsx';
import { LifeContent } from '../views/Life.jsx';
import { ChatContent } from '../views/Chat.jsx';
import Card from '../../Card.jsx';
import { CardContext, openExternal } from '../../uiContext.js';

const CONTENT = { today: TodayContent, memory: MemoryContent, settings: SettingsContent, life: LifeContent, chat: ChatContent };
const SPLIT = new Set(['memory', 'chat']);
const cardApi = { send: text => ask(text).then(r => r.ok), followUpFor: () => undefined, askFor: () => '', openUrl: openExternal };

export function panelTitle(panel) {
  if (panel.title) return panel.title;
  if (panel.kind === 'view') return VIEWS.find(v => v.id === panel.id)?.label || panel.id;
  if (panel.kind === 'card') return panel.card?.title || 'Card';
  if (panel.kind === 'task') return 'Task';
  if (panel.kind === 'away') return 'While you were away';
  if (panel.kind === 'reply') return 'Full reply';
  return '';
}

/** The full-page view a panel belongs to, for "Open in full". */
export function panelHome(panel) {
  if (panel.kind === 'view') return { view: panel.id, sel: '' };
  return null;
}

function ViewBody({ id }) {
  const Content = CONTENT[id];
  const scroller = useRef(null);
  if (!Content) return <p className="empty">There is no view called {id}.</p>;
  return (
    <div className={`stage-view${SPLIT.has(id) ? ' stage-view-split' : ''}`} ref={scroller} tabIndex={-1}>
      <ScrollContext.Provider value={scroller}><Content /></ScrollContext.Provider>
    </div>
  );
}

function TaskBody({ id, data }) {
  const asked = useItem('task', data ? '' : id);
  const item = data ? { loading: false, data, error: '', reload: () => {} } : asked;
  // The strip's live row for this task (`task:<id>`), while it runs: its step and progress.
  const live = useAppState(d => d.strip?.live)?.find(t => t.id === `task:${id}` || t.id === id);
  const act = useAct();
  const task = item.data;
  if (!task) return <div className="stage-pad"><ItemState item={item} idle="Choose a task." what="task" /></div>;
  const state = live ? 'running' : task.state;
  const done = live?.steps_done ?? 0;
  const total = live?.steps_total ?? 0;
  return (
    <div className="stage-pad stage-scroll">
      <p className="stage-lede">{task.goal}</p>
      <p className="stage-meta num">
        <Chip tone={state === 'failed' ? 'bad' : state === 'running' ? 'accent' : 'dim'}>{state}</Chip>
        {total > 0 && <span>{done} of {total} steps</span>}
        {live?.step && <span>{live.step}</span>}
      </p>
      {total > 0 && <div className="stage-bar" role="progressbar" aria-valuemin={0} aria-valuemax={total} aria-valuenow={done}><i style={{ transform: `scaleX(${Math.min(1, done / total)})` }} /></div>}
      {task.result && <p className="stage-result">{task.result}</p>}
      <ol className="stage-legs">
        {(task.legs || []).map(leg => (
          <li key={leg.n}>
            <span className="num faint">{leg.n}</span>
            <div><b>{leg.title}</b>{leg.summary && <p>{leg.summary}</p>}</div>
            <span className="faint">{leg.state}</span>
          </li>
        ))}
      </ol>
      {(state === 'running' || state === 'paused' || state === 'waiting') && (
        <p className="stage-acts">
          {state === 'running' && <Btn small disabled={act.busy} onClick={() => act.run('stop', { target: `task:${id}` })}>Pause task</Btn>}
          {/* Ending is final after five seconds: the toast's Undo is the way back until then. */}
          <Btn small kind="quiet" disabled={act.busy} onClick={() => doWithUndo('end_task', { target: id })}>End task</Btn>
          <Note note={act.note} />
        </p>
      )}
    </div>
  );
}

const KIND = { job: 'Routine', task: 'Task', alarm: 'Alarm', learned: 'Learned', note: 'Note' };

function AwayBody() {
  const away = useAppState(d => d.strip?.away);
  const lastSeen = useAppState(d => d.last_seen || 0);
  const groups = useMemo(() => groupByHour((away || []).map(cleanAway).filter(a => a.text)), [away]);
  if (groups.length === 0) return <p className="empty stage-pad">Nothing happened since you last looked.</p>;
  return (
    <div className="stage-pad stage-scroll">
      {lastSeen > 0 && <p className="stage-meta num">Since {hhmm(lastSeen)}</p>}
      <ol className="stage-away">
        {groups.flatMap(g => g.items.map((item, i) => (
          <li key={`${g.key}-${i}`} className={item.kind === 'alarm' ? 'stage-away-alarm' : undefined}>
            <span className="num faint">{hhmm(item.at)}</span>
            <div>
              <b>{item.title || KIND[item.kind] || item.kind}</b>
              <p>{item.text}</p>
            </div>
          </li>
        )))}
      </ol>
    </div>
  );
}

// The whole reply the transcript under the orb showed only the end of. While its
// turn is still the live one, it follows the reply as it grows.
function ReplyBody({ panel }) {
  const voice = useStore(voiceStore, s => s);
  const live = panel.turn && voice.turn === panel.turn && voice.reply ? stripCardFences(voice.reply).trim() : '';
  const text = live || panel.text;
  const heard = (panel.turn && voice.turn === panel.turn && voice.heard) || panel.heard;
  return (
    <div className="stage-pad stage-scroll stage-reply">
      {heard && <p className="stage-reply-you"><i className="tx-who">you</i>{heard}</p>}
      <p className="stage-reply-text">{text}</p>
    </div>
  );
}

// A panel's clock moving (scenes.js) changes the panel object, not what it shows: the body is not drawn again.
const sameBody = (a, b) => a.panel === b.panel || (a.panel.kind === b.panel.kind && a.panel.id === b.panel.id && a.panel.card === b.panel.card
  && a.panel.text === b.panel.text && a.panel.heard === b.panel.heard && a.panel.data === b.panel.data && a.panel.turn === b.panel.turn);

const PanelBody = React.memo(function PanelBody({ panel }) {
  if (panel.kind === 'view') return <ViewBody id={panel.id} />;
  if (panel.kind === 'task') return <TaskBody id={panel.id} data={panel.data} />;
  if (panel.kind === 'away') return <AwayBody />;
  if (panel.kind === 'reply') return <ReplyBody panel={panel} />;
  if (panel.kind === 'card') {
    return (
      <div className="stage-pad stage-scroll stage-card">
        <CardContext.Provider value={cardApi}><Card spec={panel.card} variant="reply" /></CardContext.Provider>
      </div>
    );
  }
  return null;
}, sameBody);

// Everything beside the orb leaves by itself (scenes.js "Clocks"); the pin keeps one there until it is closed.
// Reading it (the pointer over it, a scroll, a click, a key in it) starts its clock again (`onTouch`).
export const Panel = React.memo(function Panel({ panel, rect, onClose, onFull, onPin, onTouch, entering }) {
  const title = panelTitle(panel);
  const home = panelHome(panel);
  const key = `${panel.kind}:${panel.id || ''}`;
  const style = { width: rect.w, height: rect.h, transform: `translate3d(${rect.x}px, ${rect.y}px, 0)` };
  const touch = onTouch ? () => onTouch(key) : undefined;
  return (
    <section className={`stage-panel${entering ? ' stage-panel-in' : ''}${panel.pinned ? ' stage-panel-pinned' : ''}`} style={style} aria-label={title} onPointerMove={touch} onPointerDown={touch} onWheel={touch} onKeyDown={touch}>
      <header className="stage-panel-head">
        <h2>{title}</h2>
        {home && <button type="button" className="stage-link" onClick={() => onFull(home)}>Open in full</button>}
        {onPin && (
          <button type="button" className={`stage-pin${panel.pinned ? ' stage-pin-on' : ''}`} onClick={onPin} aria-pressed={!!panel.pinned} aria-label={panel.pinned ? `Unpin ${title}` : `Pin ${title}`} title={panel.pinned ? 'Pinned: it stays until you close it' : 'Pin: keep it here (otherwise it leaves by itself)'}>
            <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M4.25 1.5h3.5M4.75 1.5v3.25L3 6.75h6L7.25 4.75V1.5M6 6.75v3.75" fill={panel.pinned ? 'currentColor' : 'none'} stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round" /></svg>
          </button>
        )}
        <button type="button" className="stage-x" onClick={onClose} aria-label={`Close ${title}`} title="Close (Esc closes all)">
          <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 2.5l7 7M9.5 2.5l-7 7" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" /></svg>
        </button>
      </header>
      <div className="stage-panel-body"><PanelBody panel={panel} /></div>
    </section>
  );
});

// ── Needs you ────────────────────────────────────────────────────────────

/** The needs-you list as the stage shows it: approvals first, then questions. */
export function stageNeeds(needs) {
  const list = needsRows(needs);
  const rank = { approval: 0, question: 1 };
  return list.map((n, i) => ({ n, i })).sort((a, b) => rank[a.n.kind] - rank[b.n.kind] || a.i - b.i).map(x => x.n);
}

export function needLabel(item) {
  if (item.kind === 'approval') return item.risk === 'high' ? 'High-risk approval' : 'Approval';
  return 'Question';
}

const Key = ({ children }) => <kbd className="stage-key">{children}</kbd>;

// What a need became once the user answered it, while the stage still holds it:
// a word, then it steps back.
export function NeedDone({ done, rect }) {
  const word = done.verb === 'deny' ? 'Denied' : done.kind === 'question' ? 'Answered' : 'Allowed';
  const style = { width: rect.w, transform: `translate3d(${rect.x}px, ${rect.y + rect.h / 2}px, 0) translateY(-50%)` };
  return (
    <section className="stage-need stage-need-done" style={style} aria-label={`${word}: ${done.title}`} role="status">
      <p className="stage-eyebrow">{word}</p>
      <h2 className="stage-need-title">{done.title}</h2>
      {done.message && <p className="stage-need-note"><span className="note note-ok">{done.message}</span></p>}
    </section>
  );
}

export function NeedPanel({ item, rect, onLater, onDone }) {
  const act = useAct();
  const name = useAssistantName();
  const [words, setWords] = useState('');
  const timed = item.kind === 'approval';
  const now = useNow(1, timed);
  const left = timed ? item.expires - now : 1;
  const expired = timed && left <= 0;
  const options = Array.isArray(item.options) ? item.options : [];
  const ref = useRef(null);

  // The answer is told to the stage before the core takes the item off the list, so the
  // card can stay a moment. A refusal stays on the card, with its reason.
  const told = (res, verb) => { if (res.ok) onDone?.({ id: item.id, kind: item.kind, title: item.title, verb, message: res.message || '' }); return res; };
  const primary = async () => {
    if (act.busy || expired) return;
    if (item.kind === 'approval') told(await act.run('approve', { target: item.id, scope: 'once' }), 'allow');
  };
  const deny = async () => { if (!act.busy && !expired && item.kind === 'approval') told(await act.run('deny', { target: item.id, scope: 'once' }), 'deny'); };
  const answer = async option => told(await act.run('answer', { target: item.id, answer: option }), 'answer');

  // The keys shown on the buttons. They only act while nothing is being typed.
  useEffect(() => {
    const onKey = e => {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return;
      const t = e.target?.tagName;
      if (t === 'INPUT' || t === 'TEXTAREA' || t === 'SELECT' || e.target?.isContentEditable) return;
      if (document.querySelector('.pal-veil')) return;
      const k = e.key.toLowerCase();
      if (e.key === 'Enter' && t !== 'BUTTON') { e.preventDefault(); primary(); }
      else if ((e.key === 'Backspace' || e.key === 'Delete' || k === 'd') && item.kind === 'approval') { e.preventDefault(); deny(); }
      else if (k === 'l') { e.preventDefault(); onLater(); }
      else if (item.kind === 'question' && /^[1-9]$/.test(e.key)) {
        const option = options[Number(e.key) - 1];
        if (option) { e.preventDefault(); answer(option); }
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  });

  useEffect(() => { ref.current?.focus?.({ preventScroll: true }); }, [item.id]);

  const style = { width: rect.w, transform: `translate3d(${rect.x}px, ${rect.y + rect.h / 2}px, 0) translateY(-50%)` };
  return (
    <section className="stage-need" style={style} aria-label={`${needLabel(item)}: ${item.title}`} ref={ref} tabIndex={-1}>
      <p className={`stage-eyebrow${item.kind === 'approval' && item.risk === 'high' ? ' stage-eyebrow-bad' : ''}`}>
        {needLabel(item)}
        {timed && <span className={`num${left < 60 ? ' stage-low' : ''}`} aria-label={expired ? 'Expired' : `Expires in ${clock(left)}`}>{expired ? 'expired' : clock(left)}</span>}
      </p>
      <h2 className="stage-need-title">{item.title}</h2>
      <div className="stage-need-acts">
        {item.kind === 'approval' && (
          <>
            <Btn kind="primary" disabled={act.busy || expired} onClick={primary}>Allow once <Key>↵</Key></Btn>
            <Btn disabled={act.busy || expired} onClick={deny}>Deny <Key>⌫</Key></Btn>
          </>
        )}
        {item.kind === 'question' && options.map((option, i) => (
          <Btn key={option} kind={i === 0 ? 'primary' : 'plain'} disabled={act.busy} onClick={() => answer(option)}>{option} <Key>{i + 1}</Key></Btn>
        ))}
        {item.kind === 'question' && options.length === 0 && (
          <form className="need-answer" onSubmit={e => { e.preventDefault(); if (words.trim()) answer(words.trim()); }}>
            <input className="field field-grow" value={words} onChange={e => setWords(e.target.value)} placeholder="Your answer" aria-label={`Answer: ${item.title}`} autoComplete="off" />
            <Btn kind="primary" type="submit" disabled={act.busy || !words.trim()}>Answer</Btn>
          </form>
        )}
        <Btn kind="quiet" onClick={onLater}>Later <Key>L</Key></Btn>
      </div>
      <p className="stage-need-note" aria-live="polite">
        {act.busy ? <span className="note">{`Telling ${name}…`}</span> : act.note && !act.note.ok ? <span className="note note-bad" role="alert">That did not go through: {act.note.message}</span> : <Note note={act.note} />}
      </p>
    </section>
  );
}
