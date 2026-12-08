// The transcript: a few small lines directly under the orb (transcript.js
// decides which). The user's line dim with a "you", the agent's brighter, the sentence
// being spoken lit a little more; the turn before fades up and away as a new
// one starts. The whole reply is never drawn here: "full reply ↗" opens the
// Chat view at that turn.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { transcriptOf, leavingOf } from './transcript.js';

const LEAVE_MS = 900;

export default function Transcript({ voice, rect, on, onFull }) {
  const lines = useMemo(() => transcriptOf(voice, rect.w), [voice, rect.w]);
  const has = !!(lines.you || lines.agent);
  // The turn before leaves upward, but only if it was on screen when this one began.
  const [leaving, setLeaving] = useState(null);
  const shown = useRef({ turn: voice.turn, on: false });
  useEffect(() => {
    const was = shown.current;
    shown.current = { turn: voice.turn, on: on && has };
    if (voice.turn === was.turn || !was.on) return;
    const prev = leavingOf(voice, rect.w);
    if (prev) setLeaving({ ...prev, turn: voice.turn });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [voice.turn, on, has]);
  useEffect(() => {
    if (!leaving) return undefined;
    const t = setTimeout(() => setLeaving(null), LEAVE_MS);
    return () => clearTimeout(t);
  }, [leaving]);

  const style = { width: rect.w, height: rect.h, transform: `translate3d(${rect.x}px, ${rect.y}px, 0)` };
  const visible = on && (has || !!leaving);
  return (
    <section className={`tx${visible ? ' tx-on' : ''}`} style={style} aria-label="Conversation" aria-hidden={!visible}>
      {visible && leaving && (
        <div className="tx-leaving" key={`leave-${leaving.turn}`} aria-hidden="true">
          {leaving.heard && <p className="tx-line tx-you"><i className="tx-who">you</i><span>{leaving.heard}</span></p>}
          {leaving.reply && <p className="tx-line tx-agent tx-past">{leaving.reply}</p>}
        </div>
      )}
      {visible && (
        <div className="tx-now" role="log" aria-live="polite" aria-relevant="additions text">
          {lines.you && (
            <p className={`tx-line tx-you${lines.you.live ? ' tx-partial' : ''}`} key={`you-${voice.turn}`} aria-live={lines.you.live ? 'off' : undefined}>
              <i className="tx-who">you</i><span>{lines.you.text}</span>
            </p>
          )}
          {lines.agent && (
            <div className={`tx-agent${lines.agent.note ? ' tx-note' : ''}`} key={`agent-${voice.turn}`}>
              <p className="tx-reply">
                {lines.agent.past && <span className="tx-past">{lines.agent.past} </span>}
                <span className={`tx-said${lines.agent.live ? ' tx-live' : ''}`}>{lines.agent.now}</span>
              </p>
            </div>
          )}
          {lines.more && (
            <button type="button" className="tx-more" onClick={onFull}>full reply <span aria-hidden="true">↗</span></button>
          )}
        </div>
      )}
    </section>
  );
}
