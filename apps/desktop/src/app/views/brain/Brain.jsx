// The Memory view's Brain mode: what the agent knows, laid out inside a brain
// you can turn in 3-D (two hemispheres, the kinds in their lobes; shape.js).
// Every point is something on file and every line a link the text really makes
// (the core's `memory_graph`). It turns like a 3-D viewer: drag to orbit (a
// flick keeps it turning), pinch or the wheel to zoom, two fingers, shift or
// the right button to move it, double-click empty space to reset, the arrow
// keys to turn it. At rest it spins slowly (still, with reduced motion). Hover
// lights a thing and its neighbours, a click flies to it and opens it where the
// List view would, search lights what matches. When the agent uses a memory in
// a live turn (the `memory_used` frame, recall.js) the matching nodes ring and
// send signals along their links. The drawing is engine.js; this is the page
// round it.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useAppState, useStore } from '../../store.js';
import { Btn, Empty } from '../../ui.jsx';
import { go } from '../../nav.js';
import { prefill } from '../../ask.js';
import { watchWindow } from '../../stage/feed.js';
import { SearchIcon } from '../../../icons.jsx';
import { createBrain } from './engine.js';
import { KIND_PLURALS, kindColor, toModel, counts, describe, matchQuery, openTarget } from './model.js';
import { graphStore, loadGraph, brainMemo, setMemoryMode } from './store.js';
import { recallStore } from '../../recall.js';
import { useAssistantName } from '../../hooks.js';

const REFRESH_MS = 700;
const PAN_STEP = 60;
const TURN_STEP = 40;   // an arrow key turns it as a 40 px drag would

function query(name) {
  try { return new URLSearchParams(window.location.search).get(name); } catch { return null; }
}

function useTheme() {
  const read = () => (typeof document !== 'undefined' && document.documentElement?.dataset?.theme === 'light' ? 'light' : 'dark');
  const [theme, setTheme] = useState(read);
  useEffect(() => {
    if (typeof MutationObserver === 'undefined') return undefined;
    const mo = new MutationObserver(() => setTheme(read()));
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => mo.disconnect();
  }, []);
  return theme;
}

function Legend({ model, theme }) {
  const rows = Object.entries(counts(model));
  if (!rows.length) return null;
  return (
    <ul className="brain-legend" aria-label="What the colours are">
      {rows.map(([kind, n]) => (
        <li key={kind} className="brain-key">
          <i className="brain-dot" style={{ background: kindColor(kind, theme), color: kindColor(kind, theme) }} aria-hidden="true" />
          <span>{KIND_PLURALS[kind]}</span>
          <span className="num brain-key-n">{n}</span>
        </li>
      ))}
    </ul>
  );
}

export default function Brain() {
  const { status, graph, error } = useStore(graphStore, s => s);
  const name = useAssistantName();
  const memory = useAppState(d => d.memory);
  const theme = useTheme();
  const model = useMemo(() => toModel(graph), [graph]);
  const stageRef = useRef(null);
  const canvasRef = useRef(null);
  const tipRef = useRef(null);
  const engineRef = useRef(null);
  const modelRef = useRef(model);
  modelRef.current = model;
  const [tip, setTip] = useState(null);
  const [selected, setSelected] = useState(-1);
  const [text, setText] = useState('');
  const [found, setFound] = useState(-1);
  const [stats, setStats] = useState('');
  const [fallback, setFallback] = useState('');

  // The map is read when the Brain opens, and again shortly after the memory changes.
  const first = useRef(true);
  useEffect(() => {
    const wait = first.current ? 0 : REFRESH_MS;
    first.current = false;
    const t = setTimeout(() => { loadGraph(); }, wait);
    return () => clearTimeout(t);
  }, [memory]);

  // Put the tooltip over the node it describes; called by the engine whenever the picture moves.
  const tipAt = useRef(-1);
  function place() {
    const el = tipRef.current;
    const engine = engineRef.current;
    const box = stageRef.current;
    if (!el || !engine || !box || tipAt.current < 0) return;
    const at = engine.screenOf(tipAt.current);
    if (!at) return;
    const w = box.clientWidth;
    const left = at.x > w - 260;
    el.style.transform = `translate3d(${Math.round(left ? at.x - at.r - 12 : at.x + at.r + 12)}px, ${Math.round(at.y)}px, 0) translate(${left ? '-100%' : '0'}, -50%)`;
  }

  // The engine lives as long as the Brain is on screen.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const engine = createBrain(canvas, { theme, forceCanvas: query('brain') === '2d', onView: place });
    if (!engine) { setFallback('This computer cannot draw the map here. The List shows everything that is remembered.'); return undefined; }
    engineRef.current = engine;
    const motion = window.matchMedia?.('(prefers-reduced-motion: reduce)');
    const onMotion = () => engine.setEnv({ reducedMotion: !!motion?.matches });
    onMotion();
    motion?.addEventListener?.('change', onMotion);
    const unwatch = watchWindow(visible => engine.setEnv({ visible }), focused => engine.setEnv({ focused }));
    const box = stageRef.current;
    const size = () => {
      const r = box.getBoundingClientRect();
      engine.resize(r.width, r.height, window.devicePixelRatio || 1);
    };
    size();
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(size) : null;
    ro?.observe(box);
    let timer = 0;
    if (query('brainstats') === '1') timer = setInterval(() => {
      const s = engine.stats;
      setStats(`${s.kind} · ${s.nodes} nodes · ${s.links} links · ${s.policy} · ${s.fps} fps · ${s.ms.toFixed(2)} ms · ${s.settled ? `settled in ${s.steps}` : 'settling'}`);
    }, 500);
    if (typeof window !== 'undefined') window.__brain = engine;
    return () => {
      clearInterval(timer);
      ro?.disconnect();
      unwatch();
      motion?.removeEventListener?.('change', onMotion);
      const snap = engine.snapshot();
      if (snap.layout.ids.length) Object.assign(brainMemo, snap);
      engine.destroy();
      engineRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => { engineRef.current?.setTheme(theme); }, [theme]);

  // A new tooltip is put in place at once: a still brain (reduced motion) never moves to place it.
  useEffect(() => { if (tip) place(); });

  // A new map: the engine keeps what it already placed; the search is run again on it.
  useEffect(() => {
    const engine = engineRef.current;
    if (!engine || !graph) return;
    engine.setGraph(model, brainMemo.layout ? brainMemo : null);
    brainMemo.layout = null;
    const q = matchQuery(model, text);
    engine.setFocus({ query: q.count >= 0 ? q : null });
    setFound(q.count);
    setSelected(engine.focus.selected);
    setTip(null);
    tipAt.current = -1;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model]);

  function hover(i) {
    const engine = engineRef.current;
    if (!engine || engine.focus.hover === i) return;
    engine.setFocus({ hover: i });
    tipAt.current = i;
    setTip(i >= 0 ? describe(modelRef.current, i) : null);
    if (stageRef.current) stageRef.current.style.cursor = i >= 0 ? 'pointer' : '';
  }

  // A click flies to the node, then opens it where the List view would (its memory file beside the cloud).
  // A node with no file of its own has nothing to open: it is lit and the flight is all.
  function choose(i) {
    const engine = engineRef.current;
    if (!engine) return;
    engine.setFocus({ selected: i });
    setSelected(i);
    const target = openTarget(modelRef.current, i);
    engine.flyTo(i, () => { if (target) go(target.view, target.sel); });
  }

  function clear() {
    const engine = engineRef.current;
    engine?.setFocus({ selected: -1, hover: -1 });
    setSelected(-1);
    tipAt.current = -1;
    setTip(null);
  }

  function search(value) {
    setText(value);
    const q = matchQuery(modelRef.current, value);
    setFound(q.count);
    engineRef.current?.setFocus({ query: q.count >= 0 ? q : null });
    return q;
  }

  // Pointer: a drag orbits (shift or the right button moves it instead), a quick release keeps it turning, a
  // click without a drag flies to what is under it, a double click on empty space puts it back as it was.
  useEffect(() => {
    const el = stageRef.current;
    if (!el) return undefined;
    let down = null;
    const local = e => {
      const r = el.getBoundingClientRect();
      return [e.clientX - r.left, e.clientY - r.top];
    };
    const onDown = e => {
      if ((e.button !== 0 && e.button !== 2) || e.target !== canvasRef.current) return;
      const [x, y] = local(e);
      down = { id: e.pointerId, x, y, lx: x, ly: y, t: e.timeStamp, moved: false, pan: e.button === 2 || e.shiftKey };
      el.setPointerCapture?.(e.pointerId);
    };
    const onMove = e => {
      const engine = engineRef.current;
      if (!engine) return;
      const [x, y] = local(e);
      if (down && down.id === e.pointerId) {
        if (!down.moved && Math.hypot(x - down.x, y - down.y) > 4) {
          down.moved = true;
          if (!down.pan) engine.dragStart();
          hover(-1);
          el.classList.add(down.pan ? 'brain-panning' : 'brain-dragging');
        }
        if (down.moved) {
          if (down.pan) engine.panDrag(x - down.lx, y - down.ly);
          else engine.orbitBy(x - down.lx, y - down.ly);
        }
        down.lx = x;
        down.ly = y;
        down.t = e.timeStamp;
        return;
      }
      hover(engine.pickAt(x, y));
    };
    const onUp = e => {
      const engine = engineRef.current;
      if (!down || down.id !== e.pointerId || !engine) return;
      const was = down;
      down = null;
      el.releasePointerCapture?.(e.pointerId);
      el.classList.remove('brain-dragging', 'brain-panning');
      if (was.moved) { if (!was.pan) engine.dragEnd(); return; }
      if (e.button === 2) return;
      const [x, y] = local(e);
      const i = engine.pickAt(x, y);
      if (i >= 0) choose(i); else clear();
    };
    const onDouble = e => {
      const engine = engineRef.current;
      if (!engine || e.target !== canvasRef.current) return;
      const [x, y] = local(e);
      if (engine.pickAt(x, y) < 0) engine.reset();
    };
    const onLeave = () => { if (!down) hover(-1); };
    const onMenu = e => { if (e.target === canvasRef.current) e.preventDefault(); };
    const onWheel = e => {
      const engine = engineRef.current;
      if (!engine) return;
      e.preventDefault();
      const [x, y] = local(e);
      // A pinch arrives as a wheel with ctrl (Chrome) or as gesture events (Safari, below). A mouse wheel (line
      // steps, or whole notches of 120) zooms too. Two fingers on the trackpad move the cloud, as in a 3-D viewer.
      const notch = e.wheelDeltaY && e.deltaX === 0 && Math.abs(e.wheelDeltaY) % 120 === 0;
      if (e.ctrlKey || e.metaKey || e.deltaMode !== 0 || notch) {
        const lines = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1;
        engine.zoomBy(Math.exp((-e.deltaY * lines) / (e.ctrlKey ? 110 : 320)), x, y);
      } else {
        engine.panDrag(-e.deltaX, -e.deltaY);
      }
    };
    let pinch = 1;
    const onGestureStart = e => { e.preventDefault(); pinch = 1; };
    const onGesture = e => {
      e.preventDefault();
      const engine = engineRef.current;
      if (!engine || !e.scale) return;
      const [x, y] = local(e);
      engine.zoomBy(e.scale / pinch, x, y);
      pinch = e.scale;
    };
    el.addEventListener('pointerdown', onDown);
    el.addEventListener('pointermove', onMove, { passive: true });
    el.addEventListener('pointerup', onUp);
    el.addEventListener('pointercancel', onUp);
    el.addEventListener('pointerleave', onLeave);
    el.addEventListener('dblclick', onDouble);
    el.addEventListener('contextmenu', onMenu);
    el.addEventListener('wheel', onWheel, { passive: false });
    el.addEventListener('gesturestart', onGestureStart);
    el.addEventListener('gesturechange', onGesture);
    return () => {
      el.removeEventListener('pointerdown', onDown);
      el.removeEventListener('pointermove', onMove);
      el.removeEventListener('pointerup', onUp);
      el.removeEventListener('pointercancel', onUp);
      el.removeEventListener('pointerleave', onLeave);
      el.removeEventListener('dblclick', onDouble);
      el.removeEventListener('contextmenu', onMenu);
      el.removeEventListener('wheel', onWheel);
      el.removeEventListener('gesturestart', onGestureStart);
      el.removeEventListener('gesturechange', onGesture);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The agent used these memories in a live turn: they ring and send signals out (recall.js).
  const recalled = useRef(recallStore.getState().seq);
  useEffect(() => recallStore.subscribe(() => {
    const { seq, ids } = recallStore.getState();
    if (seq === recalled.current) return;
    recalled.current = seq;
    engineRef.current?.recall(ids);
  }), []);

  function onKey(e) {
    const engine = engineRef.current;
    if (!engine || e.metaKey || e.ctrlKey || e.altKey) return;
    // The arrow keys turn it (shift + arrows move it), as a drag would.
    const turns = { ArrowLeft: [-TURN_STEP, 0], ArrowRight: [TURN_STEP, 0], ArrowUp: [0, -TURN_STEP], ArrowDown: [0, TURN_STEP] };
    const moves = { ArrowLeft: [PAN_STEP, 0], ArrowRight: [-PAN_STEP, 0], ArrowUp: [0, PAN_STEP], ArrowDown: [0, -PAN_STEP] };
    if (e.key === 'Escape') { if (selected >= 0 || tip) { e.stopPropagation(); clear(); } return; }
    if (e.key === '+' || e.key === '=') engine.zoomBy(1.3);
    else if (e.key === '-' || e.key === '_') engine.zoomBy(1 / 1.3);
    else if (e.key === '0') engine.reset();
    else if (turns[e.key] && e.shiftKey) engine.panStep(...moves[e.key]);
    else if (turns[e.key]) engine.orbitStep(...turns[e.key]);
    else if (e.key === 'Enter' && selected >= 0) choose(selected);
    else return;
    e.preventDefault();
  }

  const empty = graph && model.n === 0;
  const loading = !graph && (status === 'loading' || status === 'idle');
  const failed = !graph && status === 'error';
  const label = graph
    ? `Map of what ${name} knows: ${model.n} ${model.n === 1 ? 'thing' : 'things'} and ${model.e} ${model.e === 1 ? 'link' : 'links'}. Drag or use the arrow keys to turn it, shift with them to move it, pinch or plus and minus to zoom, 0 to reset, Escape to clear.`
    : `Map of what ${name} knows`;
  const said = tip ? `${tip.label}, ${tip.kind.toLowerCase()}${tip.date ? `, ${tip.date}` : ''}, ${tip.links} ${tip.links === 1 ? 'link' : 'links'}.` : '';

  return (
    <div className="brain" data-status={status} data-nodes={model.n} data-links={model.e}>
      <div
        className="brain-stage"
        ref={stageRef}
        tabIndex={0}
        role="application"
        aria-roledescription="memory map"
        aria-label={label}
        onKeyDown={onKey}
      >
        <canvas ref={canvasRef} className="brain-canvas" aria-hidden="true" />
        <div ref={tipRef} className="brain-tip" role="tooltip" hidden={!tip}>
          {tip && (
            <>
              <span className="brain-tip-label">{tip.label}</span>
              <span className="brain-tip-meta">
                <span>{tip.kind}</span>
                {tip.date && <span className="num">{tip.date}</span>}
                <span className="num">{tip.links} {tip.links === 1 ? 'link' : 'links'}</span>
              </span>
            </>
          )}
        </div>
      </div>

      <div className="brain-top">
        <label className="search brain-search">
          <SearchIcon size={14} />
          <input
            className="search-field"
            type="search"
            value={text}
            onChange={e => search(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Escape') { e.stopPropagation(); search(''); e.currentTarget.blur(); }
              if (e.key === 'Enter') {
                const q = matchQuery(modelRef.current, text);
                if (q.first >= 0) { engineRef.current?.centerOn(q.first); engineRef.current?.setFocus({ selected: q.first }); setSelected(q.first); }
              }
            }}
            placeholder={`Search what ${name} knows`}
            aria-label="Search the memory map"
            spellCheck={false}
            disabled={!model.n}
          />
          {found >= 0 && <span className="search-count num" aria-live="polite">{found}</span>}
        </label>
      </div>

      {model.n > 0 && <Legend model={model} theme={theme} />}

      {model.n > 0 && (
        <div className="brain-zoom" role="group" aria-label="Zoom">
          <button type="button" className="brain-zoom-btn" onClick={() => engineRef.current?.zoomBy(1 / 1.4)} aria-label="Zoom out" title="Zoom out (−)">−</button>
          <button type="button" className="brain-zoom-btn" onClick={() => engineRef.current?.reset()} aria-label="Fit the whole map" title="Fit the whole map (0, or double-click)">Fit</button>
          <button type="button" className="brain-zoom-btn" onClick={() => engineRef.current?.zoomBy(1.4)} aria-label="Zoom in" title="Zoom in (+)">+</button>
        </div>
      )}

      {model.n > 0 && <p className="brain-hint">Drag to turn · pinch to zoom · click to fly in · double-click to reset</p>}

      {loading && <p className="brain-note" role="status" aria-label="Loading the memory map">Mapping what {name} knows…</p>}
      {failed && (
        <div className="brain-note" role="status">
          <Empty action={<><Btn small onClick={() => setMemoryMode('list')}>Show the list</Btn> <Btn small kind="quiet" onClick={() => loadGraph()}>Try again</Btn></>}>
            The memory map isn’t available yet. The list shows everything {name} remembers.
          </Empty>
          {error && <p className="brain-why">{error}</p>}
        </div>
      )}
      {empty && (
        <div className="brain-note">
          <Empty action={<Btn small onClick={() => prefill('remember that ')}>Tell {name} something to remember</Btn>}>
            Nothing to map yet. When {name} remembers something, it appears here, linked to what it names.
          </Empty>
        </div>
      )}
      {fallback && <p className="brain-note" role="status">{fallback}</p>}
      {stats && <pre className="brain-stats">{stats}</pre>}
      <p className="sr" aria-live="polite">{said}</p>
    </div>
  );
}

