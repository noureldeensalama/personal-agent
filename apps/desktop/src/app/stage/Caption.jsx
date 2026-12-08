// Under the orb while work is in flight, three short lines and never more (stage/caption.js decides the words):
// the state's word in the orb's colour with how long it has been at it; what it is doing now, with its Stop;
// the last thing it said, two lines at most (click: the whole reply in Chat). More than one thing in flight shows
// as chips under them, each with its Stop. And at the top of the stage, the line's health as a small pill.
//
// The phone's home screen reads the same way.
import React, { useEffect, useState } from 'react';
import { useAct, nowSec } from '../hooks.js';
import { toast } from '../ui.jsx';
import { StopIcon } from '../appIcons.jsx';
import { chipRow, elapsed } from './caption.js';

/** Epoch seconds, once a second while `on` (only the caption re-renders, never the whole stage). */
function useSecond(on) {
  const [now, setNow] = useState(nowSec);
  useEffect(() => {
    if (!on) return undefined;
    setNow(nowSec());
    const t = setInterval(() => setNow(nowSec()), 1000);
    return () => clearInterval(t);
  }, [on]);
  return now;
}

/** Stop one live thing: the same `stop` the strip sends. A refusal says why, once, as a toast. */
function useStop() {
  const act = useAct();
  const stop = async chip => {
    const res = await act.run('stop', { target: chip.id });
    if (!res.ok) toast(res.message || `${chip.full} did not stop.`, { ok: false });
  };
  return { busy: act.busy, stop };
}

function StopButton({ chip, className = '' }) {
  const { busy, stop } = useStop();
  return (
    <button type="button" className={`cap-stop ${className}`} disabled={busy} onClick={() => stop(chip)} aria-label={`Stop ${chip.full}`} title={`Stop ${chip.full}`}>
      <StopIcon size={10} />
    </button>
  );
}

// The words under the orb. `status` is the stage's statusLine (glance.js): while it says "working" the headline
// is that word and the time; any other word (not answering, needs you) keeps its own detail.
// With nothing said yet, the chips of parallel work take the said line's place, close under the doing line.
export function Caption({ caption, status, rect, ink, onOpenReply, onOpenWork, chips = null, on = true }) {
  const now = useSecond(on && caption.started > 0);
  const timed = status.word === 'working';
  const since = timed ? elapsed(caption.started, now) : '';
  const style = { width: rect.w, height: rect.h, transform: `translate3d(${rect.x}px, ${rect.y}px, 0)` };
  const current = caption.current;
  return (
    <section className={`cap${on ? ' cap-on' : ''}`} style={style} aria-label="What it is doing now" aria-hidden={!on}>
      <p className={`cap-head${status.bad ? ' cap-head-bad' : ''}`} style={{ color: ink }}>
        <b>{status.word}</b>
        {timed
          ? since && <span className="cap-since num">{`  ·  ${since}`}</span>
          : status.detail && <span className="cap-detail">{`${status.join}${status.detail}`}</span>}
      </p>
      <p className="cap-doing">
        <button type="button" className="cap-doing-text" onClick={onOpenWork} tabIndex={on ? 0 : -1} title={caption.doing} aria-live="polite">{caption.doing}</button>
        {current?.canStop && caption.chips.length === 0 && on && <StopButton chip={current} />}
      </p>
      {caption.said ? (
        <button type="button" className={`cap-said${caption.saying ? ' cap-saying' : ''}`} onClick={onOpenReply} tabIndex={on ? 0 : -1} aria-label={`It said: ${caption.said}. Opens the chat`}>
          {caption.said}
        </button>
      ) : chips}
    </section>
  );
}

// Everything in flight, as small chips under the caption: at most two, then "+N" (opens Chat).
export function WorkChips({ chips, rect, inks = {}, onOpenWork, on = true }) {
  const row = chipRow(chips, 2);
  if (!on || row.shown.length === 0) return null;
  // Placed on the stage by `rect`, or in the caption's own flow without one.
  const style = rect ? { width: rect.w, transform: `translate3d(${rect.x}px, ${rect.y}px, 0)` } : undefined;
  return (
    <ul className={`cap-chips${rect ? '' : ' cap-chips-inline'}`} style={style} aria-label="In flight">
      {row.shown.map(chip => (
        <li key={chip.id || chip.full} className="cap-chip cap-chip-work" style={{ '--chip-ink': inks.work }}>
          <button type="button" className="cap-chip-open" onClick={onOpenWork} title={chip.full} aria-label={`${chip.full}. Opens Chat`}>
            <i aria-hidden="true" /><span>{chip.title}</span>
          </button>
          {chip.canStop && <StopButton chip={chip} className="cap-chip-stop" />}
        </li>
      ))}
      {row.more > 0 && (
        <li className="cap-chip cap-chip-more">
          <button type="button" className="cap-chip-open num" onClick={onOpenWork} aria-label={`${row.more} more in flight. Opens Chat`}>+{row.more}</button>
        </li>
      )}
    </ul>
  );
}

// The line's health, top right of the stage: a dot in the tone's colour and the true words. Click: Settings,
// where the health rows are. A "waiting" dot breathes slowly (never a blink); with Reduce Motion it holds still.
export function HealthPill({ pill, rect, onOpen }) {
  // Anchored by its right edge, so a longer text ("Last seen 3 h ago") grows to the left, away from the tools.
  const style = rect ? { maxWidth: rect.w, transform: `translate3d(${rect.x}px, ${rect.y}px, 0) translateX(-100%)` } : undefined;
  return (
    <button type="button" className={`stage-pill stage-pill-${pill.tone}`} style={style} onClick={onOpen} aria-label={`${pill.label}. Opens Settings`} title="Health, in Settings">
      <i aria-hidden="true" />
      <span>{pill.text}</span>
    </button>
  );
}
