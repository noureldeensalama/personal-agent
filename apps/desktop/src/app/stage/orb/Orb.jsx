// The orb on the page: a canvas the engine draws into, a round button over it
// (click to ask), a thin ring for trouble, the ring of a turn's plan, and a
// line of text that says what the canvas shows for anyone who cannot see it.
import React, { useEffect, useRef, useState } from 'react';
import { createOrb, BOX } from './engine.js';
import { createEnvelope } from './envelope.js';
import { stateWord } from './states.js';
import { paletteState, rgb } from './palette.js';
import { kindColor } from '../../views/brain/model.js';
import { ringSegments, arcPath } from '../inner.js';
import { levels, onVoiceEvent, voiceStore } from '../voice.js';
import { watchWindow } from '../feed.js';
import { stripCardFences } from '../../../cards.js';
import { useAssistantName } from '../../hooks.js';

const MOVE_MS = 520;
// The plan's ring, in the canvas box's own units (the box is BOX diameters, 160 units): the orb's radius is 50;
// the ring sits just outside the surface and inside the circle the layout keeps for the orb (layout.js ORB_REACH).
const UNITS = 160;
const RING_R = 57.5;

/** A recalled memory's colour for the engine: the Brain's legend, 0..1. */
const moteColor = (kind, theme) => rgb(kindColor(kind, theme));

function planWords(view) {
  const now = view.doing >= 0 ? `. Now: ${view.items[view.doing].text}` : '';
  const failed = view.failed ? `, ${view.failed} failed` : '';
  return `Plan: ${view.done} of ${view.of} ${view.of === 1 ? 'step' : 'steps'} done${failed}${now}`;
}

// A turn's plan (stage/inner.js planView): one thin arc per step, clockwise from twelve. Done arcs are the accent,
// the one in hand breathes in the orb's colour, a failed one is the danger colour, the rest a faint track.
export function PlanRing({ view, size, ink }) {
  if (!view || !view.show) return null;
  const segs = ringSegments(view.of);
  const h = UNITS / 2;
  return (
    <svg className={`orb-plan${view.fading ? ' orb-plan-out' : ''}`} width={size} height={size} viewBox={`${-h} ${-h} ${UNITS} ${UNITS}`} style={ink ? { color: ink } : undefined} role="img" aria-label={planWords(view)}>
      {segs.map((seg, i) => <path key={i} className={`orb-plan-seg orb-plan-${view.items[i].state}`} d={arcPath(seg.a0, seg.a1, RING_R)} />)}
    </svg>
  );
}

function debugOn() {
  try { return new URLSearchParams(window.location.search).get('orbdebug') === '1'; } catch { return false; }
}
function forceCanvas() {
  try { return new URLSearchParams(window.location.search).get('orb') === '2d'; } catch { return false; }
}

export default function Orb({ state, orb, theme, accent = 'teal', ambient = 0, shown = true, streams = 0, steps = 0, activity = '', recall = null, plan = null, ink = '', onAsk, stageRef, label }) {
  const name = useAssistantName();
  const canvasRef = useRef(null);
  const engineRef = useRef(null);
  const geo = useRef(orb);
  geo.current = orb;
  const [debug, setDebug] = useState('');
  const size = Math.round(orb.d0 * BOX);

  // The engine lives as long as the stage is on screen.
  useEffect(() => {
    const engine = createOrb(canvasRef.current, { state, theme, forceCanvas: forceCanvas(), kindColor: moteColor });
    if (!engine) return undefined;
    engineRef.current = engine;
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const onMotion = () => engine.setEnv({ reducedMotion: motion.matches });
    onMotion();
    motion.addEventListener?.('change', onMotion);
    const unwatch = watchWindow(visible => engine.setEnv({ visible }), focused => engine.setEnv({ focused }));

    // The agent's voice: the envelope is fed the words as they are spoken (or streamed).
    const envelope = createEnvelope();
    let sentences = false;
    const off = onVoiceEvent((ev, after, before) => {
      const now = performance.now();
      if (ev.k === 'sentence' && ev.text) { sentences = true; envelope.say(ev.text, now); }
      else if (ev.k === 'token' && !sentences) {
        if (ev.started) envelope.reset();
        // A card's JSON is not spoken.
        if (!/[`{}[\]"]/.test(ev.delta || '')) envelope.push(ev.delta, now);
      } else if (ev.k === 'voice' && ev.v === 'speaking' && !sentences && envelope.done(now)) {
        envelope.say(stripCardFences(after.reply), now);
      } else if (ev.k === 'reply') envelope.flush(now);
      if (after.turn !== before.turn) { sentences = false; envelope.reset(); }
    });
    engine.signals.sampleVoice = now => {
      // A mic meter that stopped sending falls quiet by itself.
      engine.signals.level = Date.now() - levels.micAt > 400 ? engine.signals.level * 0.9 : levels.mic;
      const v = envelope.sample(now);
      if (v > 0 || !envelope.done(now)) return v;
      // The voice outlasted the words we timed: keep a low murmur rather than a dead orb.
      return voiceStore.getState().phase === 'speaking' ? 0.22 + 0.3 * Math.abs(Math.sin(now / 150) * Math.sin(now / 470)) : 0;
    };

    let timer = 0;
    if (debugOn()) timer = setInterval(() => {
      const s = engine.stats;
      setDebug(`${s.kind} · ${s.dots} dots · ${s.px}px · ${s.policy} · ${s.fps} fps · ${s.ms.toFixed(2)} ms · ${engine.state} · ${engine.palette}${s.activity ? ` · ${s.activity}` : ''} · ${s.moments} recalls`);
    }, 500);
    if (typeof window !== 'undefined') window.__orb = engine;

    return () => {
      clearInterval(timer);
      off();
      unwatch();
      motion.removeEventListener?.('change', onMotion);
      engine.destroy();
      engineRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => { engineRef.current?.setState(state); }, [state]);
  // A theme or an accent change: the engine re-reads the tokens and cross-fades to the new colours.
  useEffect(() => { engineRef.current?.setTheme(theme); }, [theme, accent]);
  // The world changed (stage/glance.js worldKey): one soft light crosses the surface.
  const lastAmbient = useRef(ambient);
  useEffect(() => {
    if (ambient !== lastAmbient.current) engineRef.current?.ambient();
    lastAmbient.current = ambient;
  }, [ambient]);
  useEffect(() => { engineRef.current?.setEnv({ shown }); }, [shown]);
  useEffect(() => { if (engineRef.current) engineRef.current.signals.streams = streams; }, [streams]);
  // The kind of work in flight (stage/inner.js activityOf): a tool, the web, the screen. Thinking is the state's own swirl.
  useEffect(() => { engineRef.current?.setActivity(activity); }, [activity]);
  // The agent recalled memories: motes drift in and ripple where they land. The moment is timed on the window's clock.
  useEffect(() => {
    if (recall) engineRef.current?.recall(recall, performance.now() - Date.now());
  }, [recall]);
  // Each finished step is one pulse.
  const lastSteps = useRef(steps);
  useEffect(() => {
    if (steps > lastSteps.current) engineRef.current?.pulse();
    lastSteps.current = steps;
  }, [steps]);

  // The backing store follows the orb's on-screen size: at once when it grows
  // (so it is never soft), after the glide when it shrinks.
  const drawn = useRef(0);
  useEffect(() => {
    const engine = engineRef.current;
    if (!engine) return undefined;
    const dpr = window.devicePixelRatio || 1;
    const apply = () => { drawn.current = orb.scale; engine.resize(size, orb.d0, orb.scale, dpr); engine.setEnv({ moving: false }); };
    if (drawn.current === 0 || orb.scale > drawn.current) { drawn.current = Math.max(orb.scale, drawn.current); engine.resize(size, orb.d0, drawn.current, dpr); }
    engine.setEnv({ moving: true });
    const t = setTimeout(apply, MOVE_MS);
    return () => clearTimeout(t);
  }, [size, orb.d0, orb.scale, orb.cx, orb.cy]);

  // The cursor: dots near it lean toward it. Written straight to the engine, never to React.
  useEffect(() => {
    const el = stageRef?.current;
    if (!el) return undefined;
    const move = e => {
      const engine = engineRef.current;
      if (!engine) return;
      const box = el.getBoundingClientRect();
      const g = geo.current;
      const x = (e.clientX - box.left - g.cx) / g.r;
      const y = -(e.clientY - box.top - g.cy) / g.r;
      engine.signals.pointerX = x;
      engine.signals.pointerY = y;
      engine.signals.pointerOn = x * x + y * y < 1.6 * 1.6;
    };
    const leave = () => { if (engineRef.current) engineRef.current.signals.pointerOn = false; };
    el.addEventListener('pointermove', move, { passive: true });
    el.addEventListener('pointerleave', leave);
    return () => { el.removeEventListener('pointermove', move); el.removeEventListener('pointerleave', leave); };
  }, [stageRef]);

  const style = { width: size, height: size, transform: `translate3d(${orb.cx - size / 2}px, ${orb.cy - size / 2}px, 0) scale(${orb.scale})` };
  return (
    <div className="orb" style={style} data-state={state} data-palette={paletteState(state)}>
      {/* The light the orb throws on the stage: two soft layers under the dots, in the accent's gradient and in the
          state's own colour, breathing at the state's pace (stage.css). Gradients and opacity only, never a blur. */}
      <i className="orb-aura" aria-hidden="true" style={{ width: orb.d0 * 1.7, height: orb.d0 * 1.7 }} />
      <canvas ref={canvasRef} className="orb-canvas" aria-hidden="true" />
      <i className="orb-ring" aria-hidden="true" style={{ width: orb.d0 * 1.02, height: orb.d0 * 1.02 }} />
      <PlanRing view={plan} size={size} ink={ink} />
      <button type="button" className="orb-hit" style={{ width: orb.d0 * 0.9, height: orb.d0 * 0.9 }} onClick={onAsk} aria-label={`Ask ${name} anything`} title="Ask anything (Space)" />
      <span className="sr" role="status" aria-live="polite">{label || stateWord(state, name)}</span>
      {debug && <pre className="orb-debug">{debug}</pre>}
    </div>
  );
}
