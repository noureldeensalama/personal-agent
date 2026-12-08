// Error boundaries for the parts of the window.
//
// The window's own boundary is in main.jsx. `PaneBoundary` wraps one part of it: a
// view, the stage, a card. A crash in one view or one card then costs that part
// only; the conversation and every event subscription beside it keep running.
//
// Retrying remounts the subtree rather than leaving a dead part on screen.
import React, { useEffect, useId, useRef } from 'react';
import { assistantName } from '../app/assistant.js';

function report(error, info, where) {
  try {
    console.error(`${where}: ${error?.stack || error}\n${info?.componentStack || ''}`.slice(0, 2000));
  } catch { /* logging must never be the second failure */ }
}

class Boundary extends React.Component {
  state = { error: null, key: 0 };

  static getDerivedStateFromError(error) { return { error }; }

  retry = () => this.setState((state) => ({ error: null, key: state.key + 1 }));

  componentDidCatch(error, info) { report(error, info, this.props.name || 'part'); }

  render() {
    const { error, key } = this.state;
    if (!error) return <React.Fragment key={key}>{this.props.children}</React.Fragment>;
    return this.props.fallback({ error, retry: this.retry });
  }
}

// A part that floats over the window (the palette) fails over the window too. Drawn in place,
// its fallback would be a child of the app's one-row, overflow-hidden grid and land off screen,
// so ⌘K would seem to do nothing. Escape, Close or a click outside puts it away; ⌘K too,
// since the shell unmounts the palette and its boundary with it.
export function OverlayFallback({ what, retry, onClose }) {
  const id = useId();
  const reload = useRef(null);
  useEffect(() => {
    reload.current?.focus?.();
    const onKey = (e) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div className="pal-veil" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="pal" role="alertdialog" aria-modal="true" aria-labelledby={id}>
        <div className="err-pane">
          <span id={id}>{what} hit an error. The rest of {assistantName()} is fine.</span>
          <button type="button" className="chip" ref={reload} onClick={retry}>Reload it</button>
          <button type="button" className="chip" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}

// `what` names the part in the user's words: "Today", "This card", "The stage".
// `onClose`: the part floats over the window; so does its fallback (OverlayFallback).
export function PaneBoundary({ what = 'This part', compact = false, onClose, children }) {
  return (
    <Boundary
      name={what}
      fallback={({ retry }) => (onClose ? <OverlayFallback what={what} retry={retry} onClose={onClose} /> : (
        <div className="err-pane" data-compact={compact ? '1' : undefined} role="alert">
          <span>{what} hit an error. The rest of {assistantName()} is fine.</span>
          <button type="button" className="chip" onClick={retry}>Reload it</button>
        </div>
      ))}
    >
      {children}
    </Boundary>
  );
}
