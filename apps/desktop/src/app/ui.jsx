// The few shared pieces every view is built from. No component library: a
// button, a section with a hairline, a row, a note, a windowed list, a toast.
import React, { useEffect, useRef, useState } from 'react';
import { createStore, useStore, useLink } from './store.js';
import { socket } from './socket.js';
import { ScrollContext, useAssistantName, useWindowed } from './hooks.js';
import { markParts } from './logic.js';
import { ask } from './ask.js';

export function Btn({ kind = 'plain', small = false, className = '', children, ...rest }) {
  return (
    <button type="button" className={`btn btn-${kind}${small ? ' btn-s' : ''} ${className}`} {...rest}>
      {children}
    </button>
  );
}

// What an action said back, beside the control that ran it.
export function Note({ note, className = '' }) {
  if (!note || !note.message) return null;
  return (
    <span className={`note ${note.ok ? 'note-ok' : 'note-bad'} ${className}`} role={note.ok ? 'status' : 'alert'}>
      {note.message}
    </span>
  );
}

export function Section({ title, count, aside, hint, children, className = '', labelId }) {
  return (
    <section className={`sec ${className}`} aria-labelledby={labelId}>
      <header className="sec-head">
        <h2 className="sec-title" id={labelId}>{title}</h2>
        {count !== undefined && count !== null && <span className="sec-count num">{count}</span>}
        {hint && <span className="sec-hint num" title="This block may be out of date">{hint}</span>}
        {aside && <span className="sec-aside">{aside}</span>}
      </header>
      {children}
    </section>
  );
}

// An empty block: one real sentence and, when there is something to do about
// it, one action.
export function Empty({ children, action }) {
  return (
    <div className="empty">
      <p>{children}</p>
      {action}
    </div>
  );
}

// Text with the matched runs of a search marked.
export function Marked({ text, ranges }) {
  const parts = markParts(text, ranges);
  return <>{parts.map((p, i) => (p.hit ? <mark key={i}>{p.text}</mark> : <React.Fragment key={i}>{p.text}</React.Fragment>))}</>;
}

// A button that says something to the agent (the result shows under the composer).
export function AskBtn({ text, children, kind = 'plain', small = true, ...rest }) {
  const [busy, setBusy] = useState(false);
  const [bad, setBad] = useState('');
  const name = useAssistantName();
  const run = async () => {
    setBusy(true);
    setBad('');
    const res = await ask(text);
    setBusy(false);
    if (!res.ok) setBad(res.message || `That did not reach ${name}.`);
  };
  return (
    <>
      <Btn small={small} kind={kind} disabled={busy} onClick={run} {...rest}>{children}</Btn>
      {bad && <Note note={{ ok: false, message: bad }} />}
    </>
  );
}

// No document yet: the core is still starting, or cannot be reached.
export function LinkState({ full = false, title }) {
  const { link, error } = useLink();
  const name = useAssistantName();
  if (link !== 'offline') {
    return (
      <div className={`view-state${full ? ' view-state-full' : ''}`} role="status" aria-label={`Loading ${title || name}`}>
        {full && <h2>{name} is starting…</h2>}
        {full && <p>Reading your day, your memory and what is running.</p>}
        <Skeleton rows={full ? 5 : 8} />
      </div>
    );
  }
  return (
    <div className={`view-state${full ? ' view-state-full' : ''}`} role="alert">
      <h2>{name} is not connected</h2>
      {/* The core behind this window restarts by itself; quitting is the one thing left to do by hand. */}
      <p>The core on this computer is not answering. Nothing you did here was lost.</p>
      {error && <p className="view-why">Reason: {error}</p>}
      <p className="view-step"><b>One step:</b> wait a moment; it restarts by itself and this window reconnects. If it stays like this for a minute, run <code>pa start</code> in a terminal, or quit this app (⌘Q) and open it again.</p>
      <Btn onClick={() => socket.requestState()}>Try again now</Btn>
    </div>
  );
}

export function Chip({ tone = 'dim', children }) {
  return <span className={`tag tag-${tone}`}>{children}</span>;
}

export function Skeleton({ rows = 6 }) {
  return (
    <div className="skel" aria-hidden="true">
      {Array.from({ length: rows }, (_, i) => <i key={i} style={{ width: `${88 - (i % 4) * 14}%` }} />)}
    </div>
  );
}

// The frame every view sits in: its title row, then the body, or the reason
// there is no body yet (still loading, or the core cannot be reached). `head`
// replaces the title row's contents for a view that says more there (Today's
// greeting); `className` marks the frame for that view's own styles.
export function View({ title, sub, actions, children, wide = false, head = null, className = '' }) {
  const { link, has } = useLink();
  const name = useAssistantName();
  const scroller = useRef(null);
  let body = children;
  if (!has) body = <LinkState title={title} />;
  return (
    <div className={`view ${className}`}>
      <header className="view-head">
        {head || (
          <div className="view-titles">
            <h1 className="view-title">{title}</h1>
            {sub && <p className="view-sub">{sub}</p>}
          </div>
        )}
        {actions && <div className="view-actions">{actions}</div>}
      </header>
      {has && link === 'offline' && (
        <p className="view-banner" role="status">Offline. This is what {name} last sent; actions wait until it is back.</p>
      )}
      <div className={`view-scroll${wide ? ' view-wide' : ''}`} ref={scroller} tabIndex={-1}>
        <ScrollContext.Provider value={scroller}>{body}</ScrollContext.Provider>
      </div>
    </div>
  );
}

// A list that mounts only the rows near the viewport once it is long (over 100
// rows); short lists render plainly.
export function Rows({ items, render, estimate = 40, className = '', label, as = 'ul', keyOf }) {
  const w = useWindowed(items.length, estimate);
  const Tag = as;
  const slice = w.windowed ? items.slice(w.start, w.end) : items;
  return (
    <Tag className={`rows ${className}`} ref={w.listRef} aria-label={label} data-windowed={w.windowed ? '1' : undefined} data-total={items.length}>
      {w.padTop > 0 && <li className="rows-pad" style={{ height: w.padTop }} aria-hidden="true" />}
      {slice.map((item, i) => {
        const index = w.start + i;
        return (
          <li key={keyOf ? keyOf(item, index) : item.id ?? item.n ?? index} className="row" ref={w.windowed ? w.measure(index) : undefined}>
            {render(item, index)}
          </li>
        );
      })}
      {w.padBottom > 0 && <li className="rows-pad" style={{ height: w.padBottom }} aria-hidden="true" />}
    </Tag>
  );
}

// Toasts: one line, an optional Undo, gone after five seconds.
export const toastStore = createStore({ list: [] });
let toastSeq = 0;
export function toast(message, opts = {}) {
  toastSeq += 1;
  const item = { id: toastSeq, message, ok: opts.ok !== false, undoLabel: opts.undoLabel || 'Undo', onUndo: opts.onUndo || null, ms: opts.ms || 5000 };
  toastStore.patch({ list: [...toastStore.getState().list, item] });
  return item.id;
}
export function dismissToast(id) {
  toastStore.patch({ list: toastStore.getState().list.filter(t => t.id !== id) });
}

function Toast({ item }) {
  useEffect(() => {
    const t = setTimeout(() => dismissToast(item.id), item.ms);
    return () => clearTimeout(t);
  }, [item.id, item.ms]);
  return (
    <div className={`toast ${item.ok ? '' : 'toast-bad'}`} role={item.ok ? 'status' : 'alert'}>
      <span>{item.message}</span>
      {item.onUndo && (
        <Btn small kind="quiet" onClick={() => { dismissToast(item.id); item.onUndo(); }}>{item.undoLabel}</Btn>
      )}
    </div>
  );
}

export function Toasts() {
  const list = useStore(toastStore, s => s.list);
  if (!list.length) return null;
  return <div className="toasts">{list.map(t => <Toast key={t.id} item={t} />)}</div>;
}

// Run an action whose answer may carry an `undo` ("end_task:t42"): show the
// message as a toast with Undo for the five seconds the core allows.
export async function doWithUndo(action, fields) {
  const res = await socket.appDo(action, fields);
  if (!res.ok) {
    toast(res.message || 'That did not go through.', { ok: false });
    return res;
  }
  let onUndo = null;
  if (res.undo) {
    const cut = res.undo.indexOf(':');
    const undoAction = `undo_${cut < 0 ? res.undo : res.undo.slice(0, cut)}`;
    const target = cut < 0 ? (fields?.target ?? fields?.id) : res.undo.slice(cut + 1);
    onUndo = async () => {
      const back = await socket.appDo(undoAction, { target });
      toast(back.message || (back.ok ? 'Undone.' : 'Could not undo.'), { ok: back.ok });
    };
  }
  toast(res.message || 'Done.', { onUndo });
  return res;
}

// A two-step control for something that cannot be taken back: the first press
// arms it, the second (within four seconds) does it.
export function Confirm({ label, confirmLabel, onConfirm, kind = 'quiet', small = true, disabled = false }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return undefined;
    const t = setTimeout(() => setArmed(false), 4000);
    return () => clearTimeout(t);
  }, [armed]);
  return (
    <Btn
      small={small}
      kind={armed ? 'danger' : kind}
      disabled={disabled}
      onClick={() => { if (armed) { setArmed(false); onConfirm(); } else setArmed(true); }}
      onBlur={() => setArmed(false)}
    >
      {armed ? confirmLabel : label}
    </Btn>
  );
}

// One scrolling column of a two-column view (list beside detail). Each pane is
// the scroller its own long lists window against.
export function Pane({ className = '', label, children }) {
  const ref = useRef(null);
  return (
    <div className={`pane ${className}`} ref={ref} role="region" aria-label={label} tabIndex={-1}>
      <ScrollContext.Provider value={ref}>{children}</ScrollContext.Provider>
    </div>
  );
}

// The detail side's three non-content states.
export function ItemState({ item, idle, what }) {
  if (item.loading && !item.data) return <div role="status" aria-label={`Loading ${what}`}><Skeleton rows={6} /></div>;
  if (item.error) {
    return (
      <div className="view-state" role="alert">
        <h2>Could not open this {what}</h2>
        <p>{item.error}</p>
        <Btn onClick={item.reload}>Try again</Btn>
      </div>
    );
  }
  if (!item.data) return <Empty>{idle}</Empty>;
  return null;
}
