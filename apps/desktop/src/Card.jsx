// The cards themselves: stats, chart, table, list, steps, choices, timeline,
// gauge, image, dashboard and the interactive-page stub.
//
// A card arrives as a validated spec from cards.js, so nothing here defends
// against model output -- it only draws. Everything is inline SVG and CSS:
// no chart library, and every animation is a CSS transform/opacity (see
// cards.css). The one piece of JS motion, the count-up on a stat tile, is a
// single 600 ms rAF run that plays once per tile, never while the card is off
// screen (PanelOpenContext) and never under reduced motion.
//
// Text from the model is only ever rendered as React text children, never as
// HTML.

import { PaneBoundary } from './panel/ErrorBoundary.jsx';
import React, {
  memo, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState,
} from 'react';

import {
  cardId, cardPlainText, chartDomain, compactNumber, drawableTable, formatNumberish, formatValue,
  parseNumberish, urlHost,
} from './cards.js';
import { CardContext, CardScope, PanelOpenContext } from './uiContext.js';
import { CheckIcon, CopyIcon } from './icons.jsx';
import './cards.css';

// Layout effects only exist in a real document. The render tests mount these
// in Node, where a layout effect would only produce a warning.
const useIsoLayoutEffect = typeof window !== 'undefined' && typeof document !== 'undefined'
  && window.document === document ? useLayoutEffect : useEffect;

let reducedQuery = null;
function reducedMotion() {
  try {
    if (!reducedQuery && typeof window !== 'undefined' && window.matchMedia) {
      reducedQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    }
    return !!(reducedQuery && reducedQuery.matches);
  } catch {
    return false;
  }
}

// Model numbers are validated in cards.js, but SVG takes no chances: a NaN in
// a path attribute blanks the whole chart.
const finite = (v, fallback) => (Number.isFinite(v) ? v : fallback);

// ── Count-up ────────────────────────────────────────────────────────────

const played = new Set();

// Writes into React's own text node, so the tree still holds the real value
// and a later render lands on exactly the string the model wrote.
function CountUp({ value, playKey }) {
  const ref = useRef(null);
  const open = useContext(PanelOpenContext);
  useIsoLayoutEffect(() => {
    if (!open || played.has(playKey)) return undefined;
    const parsed = parseNumberish(value);
    const node = ref.current && ref.current.firstChild;
    if (played.size > 500) played.clear();
    played.add(playKey);
    if (!parsed || parsed.value === 0 || !node || node.nodeType !== 3 || reducedMotion()
      || typeof requestAnimationFrame !== 'function') return undefined;
    const start = typeof performance !== 'undefined' ? performance.now() : Date.now();
    let frame = 0;
    const tick = (t) => {
      const k = Math.min(1, Math.max(0, (t - start) / 600));
      const eased = 1 - (1 - k) ** 3;
      node.nodeValue = k >= 1 ? value : formatNumberish(parsed, parsed.value * eased);
      if (k < 1) frame = requestAnimationFrame(tick);
    };
    node.nodeValue = formatNumberish(parsed, 0);
    frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
      node.nodeValue = value;
    };
  }, [open, playKey, value]);
  return <span ref={ref}>{value}</span>;
}

// ── Stats ───────────────────────────────────────────────────────────────

function Sparkline({ values: raw }) {
  const values = raw.filter(Number.isFinite);
  if (values.length < 2) return null;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = finite(hi - lo, 0) || 1;
  const pts = values.map((v, i) => [(i / (values.length - 1)) * 100, finite(22 - ((v - lo) / span) * 20, 22)]);
  const line = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(2)} ${y.toFixed(2)}`).join(' ');
  return (
    <svg className="card-spark" viewBox="0 0 100 24" preserveAspectRatio="none" aria-hidden="true" focusable="false">
      <path className="card-spark-area" d={`${line} L100 24 L0 24 Z`} />
      <path className="card-spark-line" d={line} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

const ARROW = { up: '▲', down: '▼', flat: '■' };

// How far a row of stat values has to step its type down so the longest one
// still fits its tile: '' (as designed), 'm' or 's'. A long number used to
// spill past the tile's edge; a smaller one beside short ones reads fine.
// Character budgets are for the narrowest place a tile is drawn (a stage
// panel, a dashboard tile).
const FIT_AT = { 1: [22, 30], 2: [11, 14], 3: [7, 9], 4: [6, 8] };
export function statFit(values, cols) {
  const longest = Math.max(0, ...(values || []).map((v) => String(v ?? '').length));
  const [m, sm] = FIT_AT[cols] || FIT_AT[3];
  if (longest > sm) return 's';
  if (longest > m) return 'm';
  return '';
}

function StatsBody({ spec, id }) {
  const n = spec.items.length;
  const cols = n === 1 ? 1 : n === 2 || n === 4 ? 2 : 3;
  const fit = statFit(spec.items.map((it) => it.value), cols);
  return (
    <div className="card-stats" data-cols={cols} data-fit={fit || undefined}>
      {spec.items.map((it, i) => (
        <div className="card-tile" key={i} style={{ '--i': i }}>
          {it.label ? <div className="card-tile-label">{it.label}</div> : null}
          <div className="card-tile-value tabular" title={String(it.value)}><CountUp value={it.value} playKey={`${id}:${i}`} /></div>
          {it.delta ? (
            <div className="card-delta" data-tone={it.tone || 'flat'}>
              <span aria-hidden="true">{ARROW[it.tone] || ARROW.flat}</span>
              {it.delta}
            </div>
          ) : null}
          {it.trend ? <Sparkline values={it.trend} /> : null}
          {it.hint ? <div className="card-tile-hint">{it.hint}</div> : null}
        </div>
      ))}
    </div>
  );
}

// ── Chart ───────────────────────────────────────────────────────────────

const CW = 320;
const CH = 148;
const TOP = 10;
const BOTTOM = 118;
const AXIS_UNITS = new Set(['%', '$', '€', '£', '¥']);

function barPath(x, w, base, top) {
  const h = Math.abs(base - top);
  if (h < 1) return `M${x} ${base - 0.5}h${w}v1h${-w}Z`;
  const r = Math.min(3, w / 2, h);
  const up = top < base;
  const yr = up ? top + r : top - r;
  return `M${x} ${base}V${yr}Q${x} ${top} ${x + r} ${top}H${x + w - r}Q${x + w} ${top} ${x + w} ${yr}V${base}Z`;
}

function xLabelIndices(n) {
  if (n <= 7) return Array.from({ length: n }, (_, i) => i);
  const set = new Set();
  for (let j = 0; j < 5; j += 1) set.add(Math.round((j * (n - 1)) / 4));
  return [...set];
}

const clip = (s, max) => (s.length > max ? `${s.slice(0, Math.max(1, max - 1))}…` : s);

// In a reply a chart draws at a fixed 320x148 (the transcript is one width).
// As a dashboard tile it measures its tile and draws at that size, so text
// stays text-sized instead of being scaled up with the picture.
function useChartSize(fluid) {
  const ref = useRef(null);
  const [width, setWidth] = useState(CW);
  useEffect(() => {
    if (!fluid || !ref.current || typeof ResizeObserver !== 'function') return undefined;
    const node = ref.current;
    const measure = () => {
      const px = Math.round(node.clientWidth);
      if (px > 0) setWidth((old) => (Math.abs(old - px) >= 2 ? Math.max(240, px) : old));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [fluid]);
  const W = fluid ? width : CW;
  const H = !fluid ? CH : Math.round(Math.min(320, Math.max(170, W * 0.42)));
  return { ref, W, H, TOP, BOTTOM: H - (CH - BOTTOM) };
}

function useChartGeometry(spec, W, BOTTOM) {
  return useMemo(() => {
    const { kind, labels, series, unit } = spec;
    const n = labels.length;
    const { lo, hi } = chartDomain(series, kind);
    const axisUnit = AXIS_UNITS.has(unit) ? unit : '';
    const hiLabel = formatValue(hi, axisUnit);
    const loLabel = formatValue(lo, axisUnit);
    const left = Math.min(56, Math.max(24, Math.max(hiLabel.length, loLabel.length) * 5.8 + 8));
    const plotW = W - left - 6;
    const y = (v) => finite(TOP + ((hi - v) / (hi - lo)) * (BOTTOM - TOP), BOTTOM);
    const band = kind === 'bar' ? plotW / n : (n > 1 ? plotW / (n - 1) : plotW);
    const xs = labels.map((_, i) => (kind === 'bar'
      ? left + (i + 0.5) * band
      : left + (n === 1 ? plotW / 2 : i * band)));
    return { n, lo, hi, left, plotW, y, band, xs, hiLabel, loLabel };
  }, [spec, W, BOTTOM]);
}

function ChartBody({ spec, fluid = false }) {
  const { kind, labels, series, unit } = spec;
  const size = useChartSize(fluid);
  const { W, H, BOTTOM } = size;
  const g = useChartGeometry(spec, W, BOTTOM);
  const [active, setActive] = useState(-1);
  const gid = `cardg${useId().replace(/[^A-Za-z0-9_-]/g, '')}`;
  const single = series.length === 1;
  const zeroY = g.lo < 0 && g.hi > 0 ? g.y(0) : null;
  const baseY = kind === 'bar' ? g.y(Math.min(Math.max(0, g.lo), g.hi)) : BOTTOM;

  const marks = [];
  if (kind === 'bar') {
    const k = series.length;
    const gap = 2;
    const groupW = Math.min(g.band * 0.72, k * 24 + (k - 1) * gap);
    const barW = Math.max(2, (groupW - (k - 1) * gap) / k);
    series.forEach((s, j) => s.values.forEach((v, i) => {
      if (v === null) return;
      const x = g.xs[i] - groupW / 2 + j * (barW + gap);
      marks.push(
        <path
          key={`b${j}-${i}`}
          className={`card-bar card-s${j}`}
          d={barPath(x, barW, baseY, g.y(v))}
          data-neg={v < 0 ? '1' : undefined}
          data-dim={active >= 0 && active !== i ? '1' : undefined}
          style={{ '--i': i }}
        />,
      );
    }));
  } else {
    series.forEach((s, j) => {
      let d = '';
      let area = '';
      let run = [];
      const flush = () => {
        if (run.length > 1) {
          area += `M${run[0][0]} ${BOTTOM}${run.map(([x, yy]) => `L${x} ${yy}`).join('')}L${run[run.length - 1][0]} ${BOTTOM}Z`;
        }
        run = [];
      };
      s.values.forEach((v, i) => {
        if (v === null) { flush(); return; }
        const pt = [Number(g.xs[i].toFixed(2)), Number(g.y(v).toFixed(2))];
        d += `${run.length ? 'L' : 'M'}${pt[0]} ${pt[1]}`;
        run.push(pt);
      });
      flush();
      if (single && area) marks.push(<path key={`a${j}`} className="card-area" d={area} fill={`url(#${gid})`} />);
      marks.push(<path key={`l${j}`} className={`card-line card-s${j}`} d={d} pathLength="1" />);
      let last = s.values.length - 1;
      while (last >= 0 && s.values[last] === null) last -= 1;
      if (last >= 0) {
        marks.push(<circle key={`e${j}`} className={`card-dot card-s${j}`} data-end="1" cx={g.xs[last]} cy={g.y(s.values[last])} r="3.5" />);
      }
    });
  }

  const shown = xLabelIndices(g.n);
  const spacing = shown.length > 1 ? (g.xs[shown[1]] - g.xs[shown[0]]) : g.plotW;
  const maxChars = Math.max(3, Math.floor(spacing / 5.6));
  const axisFmt = (v) => formatValue(v, AXIS_UNITS.has(unit) ? unit : '');

  const hitW = g.band;
  const tipX = active >= 0 ? g.xs[active] : 0;
  // Beside the point, inside the plot, on whichever side has room: never
  // above the chart, where a scrolled transcript would hide it.
  const align = tipX < W * 0.5 ? 'right' : 'left';

  const onKey = (e) => {
    if (e.key === 'ArrowRight') { e.preventDefault(); setActive((a) => Math.min(g.n - 1, a + 1)); }
    if (e.key === 'ArrowLeft') { e.preventDefault(); setActive((a) => (a < 0 ? g.n - 1 : Math.max(0, a - 1))); }
    if (e.key === 'Escape') setActive(-1);
  };

  return (
    <div
      ref={size.ref}
      className="card-chart"
      data-kind={kind}
      data-fluid={fluid ? '1' : undefined}
      data-single={single ? '1' : undefined}
      tabIndex={0}
      role="group"
      aria-label={`${kind === 'line' ? 'Line' : 'Bar'} chart, ${g.n} points. Use the arrow keys to read values.`}
      onKeyDown={onKey}
      onBlur={() => setActive(-1)}
      onMouseLeave={() => setActive(-1)}
    >
      <svg viewBox={`0 0 ${W} ${H}`} className="card-svg" aria-hidden="true" focusable="false">
        {single && kind === 'line' ? (
          <defs>
            <linearGradient id={gid} className="card-s0" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor="currentColor" stopOpacity="0.26" />
              <stop offset="1" stopColor="currentColor" stopOpacity="0" />
            </linearGradient>
          </defs>
        ) : null}
        <g className="card-grid">
          <line x1={g.left} x2={W - 6} y1={TOP} y2={TOP} />
          <line x1={g.left} x2={W - 6} y1={(TOP + BOTTOM) / 2} y2={(TOP + BOTTOM) / 2} />
          <line x1={g.left} x2={W - 6} y1={BOTTOM} y2={BOTTOM} data-base="1" />
          {zeroY !== null ? <line x1={g.left} x2={W - 6} y1={zeroY} y2={zeroY} data-base="1" /> : null}
        </g>
        <g className="card-axis">
          <text x={g.left - 6} y={TOP + 3} textAnchor="end">{axisFmt(g.hi)}</text>
          <text x={g.left - 6} y={BOTTOM + 3} textAnchor="end">{axisFmt(g.lo)}</text>
          {zeroY !== null ? <text x={g.left - 6} y={zeroY + 3} textAnchor="end">0</text> : null}
          {shown.map((i, at) => {
            const anchor = kind === 'line' && g.n > 1 ? (at === 0 ? 'start' : at === shown.length - 1 ? 'end' : 'middle') : 'middle';
            return labels[i] ? (
              <text key={i} x={g.xs[i]} y={H - 12} textAnchor={anchor} data-on={active === i ? '1' : undefined}>
                {clip(labels[i], maxChars)}
              </text>
            ) : null;
          })}
        </g>
        {kind === 'line' && active >= 0 ? (
          <line className="card-cross" x1={tipX} x2={tipX} y1={TOP} y2={BOTTOM} />
        ) : null}
        <g className="card-marks">{marks}</g>
        {kind === 'line' && active >= 0 ? series.map((s, j) => (s.values[active] === null ? null : (
          <circle key={`h${j}`} className={`card-dot card-s${j}`} cx={tipX} cy={g.y(s.values[active])} r="4" />
        ))) : null}
        <g className="card-hits">
          {labels.map((_, i) => {
            const x = Math.max(g.left, g.xs[i] - hitW / 2);
            const w = Math.min(g.left + g.plotW, g.xs[i] + hitW / 2) - x;
            return (
              <rect
                key={i}
                x={x}
                y={0}
                width={Math.max(4, w)}
                height={H - 4}
                onMouseEnter={() => setActive(i)}
                onClick={() => setActive((a) => (a === i ? -1 : i))}
              />
            );
          })}
        </g>
      </svg>
      {active >= 0 ? (
        <div className="card-tip" data-align={align} style={{ left: `${(tipX / W) * 100}%` }} role="status">
          {labels[active] ? <b>{labels[active]}</b> : null}
          {series.map((s, j) => (
            <span key={j}>
              {series.length > 1 ? <i className={`card-sw card-s${j}`} aria-hidden="true" /> : null}
              {s.name && series.length > 1 ? `${s.name} ` : ''}
              <strong className="tabular">{formatValue(s.values[active], unit)}</strong>
            </span>
          ))}
        </div>
      ) : null}
      {series.length > 1 ? (
        <ul className="card-legend">
          {series.map((s, j) => (
            <li key={j}><i className={`card-sw card-s${j}`} aria-hidden="true" />{s.name}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

// ── Table ───────────────────────────────────────────────────────────────

function TableBody({ spec }) {
  const api = useContext(CardContext);
  const showHead = spec.columns.some(Boolean);
  const numeric = Array.isArray(spec.numeric) ? spec.numeric : [];
  const ask = (row) => { if (row[0]) api.send(`Tell me more about ${row[0]}`); };
  return (
    <div className="card-table-wrap scroll-quiet" tabIndex={0} role="region" aria-label={spec.title || 'Table'}>
      <table className="card-table">
        {showHead ? (
          <thead>
            <tr>{spec.columns.map((c, i) => <th key={i} data-num={numeric[i] ? '1' : undefined}>{c}</th>)}</tr>
          </thead>
        ) : null}
        <tbody>
          {spec.rows.map((row, r) => (
            <tr
              key={r}
              style={{ '--i': Math.min(r, 12) }}
              tabIndex={row[0] ? 0 : -1}
              data-click={row[0] ? '1' : undefined}
              title={row[0] ? `Tell me more about ${row[0]}` : undefined}
              onClick={() => ask(row)}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); ask(row); } }}
            >
              {row.map((cell, c) => <td key={c} data-num={numeric[c] ? '1' : undefined}>{cell}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ── List ────────────────────────────────────────────────────────────────

function ListBody({ spec }) {
  const api = useContext(CardContext);
  const [copiedAt, setCopiedAt] = useState(-1);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  // openUrl reports a failure (no window, the app refusing the link) through
  // the callback, after it has copied the link: say so where it was clicked.
  const open = (url, i) => {
    api.openUrl(url, () => {
      setCopiedAt(i);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopiedAt(-1), 1600);
    });
  };
  return (
    <ul className="card-list">
      {spec.items.map((it, i) => {
        const inner = (
          <>
            <span className="card-li-main">
              <b>{it.title}</b>
              {it.sub || it.url ? <i>{copiedAt === i ? 'Link copied' : (it.sub || urlHost(it.url))}</i> : null}
              {/* A draft: the words that would be sent, in full. */}
              {it.body ? <span className="card-li-body">{it.body}</span> : null}
            </span>
            {it.meta ? <span className="card-li-meta tabular">{it.meta}</span> : null}
            {it.url ? <span className="card-li-go" aria-hidden="true">↗</span> : null}
          </>
        );
        return (
          <li key={i} style={{ '--i': i }}>
            {it.url ? (
              <button type="button" className="card-li" data-link="1" title={it.url} onClick={() => open(it.url, i)}>{inner}</button>
            ) : (
              <div className="card-li">{inner}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

// ── Steps ───────────────────────────────────────────────────────────────

const STEP_WORD = { done: 'done', doing: 'in progress', todo: 'to do', failed: 'failed' };

function StepsBody({ spec }) {
  return (
    <ol className="card-steps">
      {spec.items.map((it, i) => (
        <li key={i} data-state={it.state} style={{ '--i': i }}>
          <span className="card-step-dot" aria-hidden="true">
            {it.state === 'done' ? <CheckIcon size={9} /> : it.state === 'failed' ? '!' : null}
          </span>
          <span className="card-step-text">{it.text}</span>
          <span className="visually-hidden">{` (${STEP_WORD[it.state]})`}</span>
        </li>
      ))}
    </ol>
  );
}

// ── Choices ─────────────────────────────────────────────────────────────

const same = (a, b) => String(a).trim().toLowerCase() === String(b).trim().toLowerCase();

// The rules a row of choice chips follows, pure so they can be tested without
// a DOM. One tap locks the row and says what to send; a second tap -- a double
// click, a tap while the first is in flight -- sends nothing. If the send
// fails, the row unlocks so the choice can be made again.
export const CHOICES_OPEN = Object.freeze({ locked: false, picked: '' });

export function choicePick(state, choice) {
  if (!choice || state.locked) return { state, send: null };
  return { state: { locked: true, picked: choice.label }, send: choice.say || choice.label };
}

export function choiceSettle(state, ok) {
  return ok === false ? CHOICES_OPEN : state;
}

// `send` may return a promise of false (a surface's send does, when the
// message could not even be handed to the core); anything else counts as sent.
function useChoiceLock(send) {
  const [state, setState] = useState(CHOICES_OPEN);
  const ref = useRef(CHOICES_OPEN);
  const pick = (choice) => {
    const step = choicePick(ref.current, choice);
    if (!step.send) return;
    ref.current = step.state;
    setState(step.state);
    const unlock = () => {
      ref.current = choiceSettle(ref.current, false);
      setState(ref.current);
    };
    try {
      Promise.resolve(send(step.send)).then((ok) => { if (ok === false) unlock(); }, unlock);
    } catch {
      unlock();
    }
  };
  return [state, pick];
}

function ChoicesBody({ spec, messageId }) {
  const api = useContext(CardContext);
  const [lock, pick] = useChoiceLock(api.send);
  // Answered already -- by a click here, or by any message the user sent after
  // this reply. A newer message that matches a choice (its label or what it
  // sends) highlights it, so the answer still shows after a restart.
  const follow = messageId !== null && messageId !== undefined ? api.followUpFor(messageId) : undefined;
  const answered = typeof follow === 'string';
  const matched = answered ? spec.items.find((c) => same(c.label, follow) || same(c.say, follow)) : null;
  const chosen = lock.picked || (matched ? matched.label : '');
  const locked = lock.locked || answered;
  return (
    <div className="card-choices" role="group" aria-label={spec.title || 'Choices'}>
      {spec.items.map((c, i) => (
        <button
          key={c.label}
          type="button"
          className="card-choice"
          style={{ '--i': i }}
          title={c.say !== c.label ? c.say : undefined}
          data-chosen={chosen && same(chosen, c.label) ? '1' : undefined}
          aria-pressed={chosen ? same(chosen, c.label) : undefined}
          disabled={locked}
          onClick={() => { if (!locked) pick(c); }}
        >
          {c.label}
        </button>
      ))}
    </div>
  );
}

// ── Timeline ────────────────────────────────────────────────────────────

const TL_WORD = { done: 'done', now: 'happening now', next: 'coming up' };

function TimelineBody({ spec }) {
  return (
    <ol className="card-timeline">
      {spec.items.map((it, i) => (
        <li key={i} data-state={it.state} style={{ '--i': i }}>
          <span className="card-tl-time tabular">{it.time}</span>
          <span className="card-tl-dot" aria-hidden="true" />
          <span className="card-tl-copy">
            <b>{it.title}</b>
            {it.sub ? <i>{it.sub}</i> : null}
          </span>
          {it.state === 'now' ? <span className="card-tl-now">Now</span> : null}
          <span className="visually-hidden">{` (${TL_WORD[it.state] || ''})`}</span>
        </li>
      ))}
    </ol>
  );
}

// ── Gauge ───────────────────────────────────────────────────────────────

// A 270° ring opening at the bottom, drawn as one path so its length is 1
// (pathLength) and the filled part is just a dash of length value/max.
const GAUGE_ARC = (() => {
  const cx = 60;
  const cy = 56;
  const r = 44;
  const at = (deg) => [cx + r * Math.cos((deg * Math.PI) / 180), cy + r * Math.sin((deg * Math.PI) / 180)];
  const [x0, y0] = at(135);
  const [x1, y1] = at(405);
  return `M${x0.toFixed(2)} ${y0.toFixed(2)}A${r} ${r} 0 1 1 ${x1.toFixed(2)} ${y1.toFixed(2)}`;
})();

export function gaugeRatio(spec) {
  const r = spec.value / spec.max;
  return Number.isFinite(r) ? Math.max(0, Math.min(1, r)) : 0;
}

const gaugeNumber = (v) => (Math.abs(v) >= 10000 ? compactNumber(v) : String(Number(v.toFixed(2))));

function GaugeBody({ spec, id }) {
  const ratio = gaugeRatio(spec);
  return (
    <div className="card-gauge" data-tone={spec.tone} role="meter" aria-valuemin={0} aria-valuemax={spec.max} aria-valuenow={spec.value} aria-label={spec.label || spec.title || 'Gauge'}>
      <div className="card-gauge-ring">
        <svg viewBox="0 0 120 104" aria-hidden="true" focusable="false">
          <path className="card-gauge-track" d={GAUGE_ARC} pathLength="1" />
          {ratio > 0 ? (
            <path className="card-gauge-fill" d={GAUGE_ARC} pathLength="1" style={{ strokeDasharray: `${ratio.toFixed(4)} 1`, '--r': ratio.toFixed(4) }} />
          ) : null}
        </svg>
        <div className="card-gauge-value tabular">
          <CountUp value={gaugeNumber(spec.value)} playKey={`${id}:gauge`} />
          {spec.unit ? <small>{spec.unit}</small> : null}
        </div>
      </div>
      {spec.label ? <div className="card-gauge-label">{spec.label}</div> : null}
      <div className="card-gauge-max tabular">of {gaugeNumber(spec.max)}{spec.unit ? ` ${spec.unit}` : ''}</div>
    </div>
  );
}

// ── Image ───────────────────────────────────────────────────────────────

// Only a picture the card carries (data:) is drawn. A web address is never
// loaded by the window: a model-written https image would be a beacon, its
// URL able to carry anything out. It shows as a link instead, opened in the
// browser (uiContext.openExternal) only when the user clicks it.
export const imageIsInline = (url) => typeof url === 'string' && url.startsWith('data:image/');

function ImageBody({ spec }) {
  const api = useContext(CardContext);
  const [failed, setFailed] = useState(false);
  const [copied, setCopied] = useState(false);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  if (!imageIsInline(spec.url)) {
    const open = () => api.openUrl(spec.url, () => {
      setCopied(true);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 1600);
    });
    return (
      <figure className="card-figure">
        <button type="button" className="card-img-link" onClick={open} title={spec.url}>
          <span className="card-img-link-icon" aria-hidden="true">▣</span>
          <span className="card-img-link-copy">
            <b>Image · {urlHost(spec.url) || 'web'}</b>
            <i>{copied ? 'Link copied' : (spec.alt || 'Opens in your browser')}</i>
          </span>
          <span className="card-img-link-go">Open ↗</span>
        </button>
        {spec.caption ? <figcaption>{spec.caption}</figcaption> : null}
      </figure>
    );
  }
  return (
    <figure className="card-figure">
      {failed ? (
        <div className="card-img-fail" role="img" aria-label={spec.alt || 'Image unavailable'}>Image unavailable</div>
      ) : (
        <img
          src={spec.url}
          alt={spec.alt || spec.caption || ''}
          decoding="async"
          onError={() => setFailed(true)}
        />
      )}
      {spec.caption ? <figcaption>{spec.caption}</figcaption> : null}
    </figure>
  );
}

// ── Interactive view (```html) ──────────────────────────────────────────

// A page the model wrote. The window never runs model-written HTML (it would
// run with the app's own rights), so the card names the page and Copy hands
// over its source, to open in a browser if the user wants to.
function HtmlBody({ spec }) {
  const kb = Math.max(1, Math.round(spec.html.length / 1024));
  return (
    <div className="card-html">
      <span className="card-html-icon" aria-hidden="true">&lt;/&gt;</span>
      <span className="card-html-copy">
        <b>Interactive page</b>
        <i>{spec.title} · {kb} KB · Copy to keep its source</i>
      </span>
    </div>
  );
}

// ── Dashboard: its widgets as tiles of one grid ─────────────────────────

function DashboardBody({ spec }) {
  return (
    <div className="card-dash">
      {spec.subtitle ? <p className="card-dash-sub">{spec.subtitle}</p> : null}
      <div className="card-dash-grid">
        {spec.widgets.map((w, i) => (
          <div key={i} className="card-dash-tile" data-span={w.span > 1 ? w.span : undefined} style={{ '--i': i }}>
            <Card spec={w} variant="widget" />
          </div>
        ))}
      </div>
    </div>
  );
}

// ── The card ────────────────────────────────────────────────────────────

function headMeta(spec) {
  if (spec.type === 'chart' && spec.unit && !AXIS_UNITS.has(spec.unit)) return spec.unit;
  if (spec.type === 'steps') {
    const done = spec.items.filter((s) => s.state === 'done').length;
    return `${done} of ${spec.items.length}`;
  }
  if (spec.type === 'table') return `${spec.rows.length}${spec.more ? `+${spec.more}` : ''} row${spec.rows.length === 1 && !spec.more ? '' : 's'}`;
  if (spec.type === 'dashboard') return `${spec.widgets.length} widget${spec.widgets.length === 1 ? '' : 's'}`;
  if (spec.type === 'timeline') {
    const now = spec.items.find((it) => it.state === 'now');
    return now && now.time ? `now · ${now.time}` : `${spec.items.length} item${spec.items.length === 1 ? '' : 's'}`;
  }
  return '';
}

// Variants: 'reply' (in the transcript or on the stage) and 'widget' (a tile
// of a dashboard). A widget's chart measures its tile; its tools are the
// dashboard's.
function CardImpl({ spec: given, messageId = null, variant = 'reply' }) {
  // A table that reached here unbuilt is built once (drawableTable), so it draws instead of throwing.
  const spec = drawableTable(given);
  const api = useContext(CardContext);
  const id = useMemo(() => cardId(spec), [spec]);
  const [copied, setCopied] = useState(false);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);

  const copy = () => {
    try {
      const text = spec.type === 'html' ? spec.html : cardPlainText(spec);
      const done = navigator.clipboard && navigator.clipboard.writeText(text);
      if (done && typeof done.catch === 'function') done.catch(() => {});
    } catch { /* no clipboard */ }
    setCopied(true);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setCopied(false), 1500);
  };

  const meta = headMeta(spec);
  const widget = variant === 'widget';
  let body = null;
  if (spec.type === 'stats') body = <StatsBody spec={spec} id={id} />;
  else if (spec.type === 'chart') body = <ChartBody spec={spec} fluid={widget} />;
  else if (spec.type === 'table') body = <TableBody spec={spec} />;
  else if (spec.type === 'list') body = <ListBody spec={spec} />;
  else if (spec.type === 'steps') body = <StepsBody spec={spec} />;
  else if (spec.type === 'choices') body = <ChoicesBody spec={spec} messageId={messageId} />;
  else if (spec.type === 'timeline') body = <TimelineBody spec={spec} />;
  else if (spec.type === 'gauge') body = <GaugeBody spec={spec} id={id} />;
  else if (spec.type === 'image') body = <ImageBody spec={spec} />;
  else if (spec.type === 'html') body = <HtmlBody spec={spec} />;
  else if (spec.type === 'dashboard') body = <DashboardBody spec={spec} />;

  const actions = spec.actions && spec.actions.length ? spec.actions : null;
  return (
    <section className="card" data-type={spec.type} data-variant={variant} aria-label={spec.title || `${spec.type} card`}>
      {spec.type !== 'html' && (spec.title || meta) ? (
        <header className="card-head">
          {spec.title ? <h4 className="card-title">{spec.title}</h4> : <span />}
          {meta ? <span className="card-meta tabular">{meta}</span> : null}
        </header>
      ) : null}
      {body}
      {actions || !widget ? (
        <footer className="card-foot">
          {actions ? (
            <div className="card-acts">
              {actions.map((a, i) => (
                <button key={i} type="button" className="card-act" title={a.say} onClick={() => api.send(a.say)}>{a.label}</button>
              ))}
            </div>
          ) : null}
          {widget ? null : (
            <div className="card-tools">
              <button type="button" className="card-tool" data-on={copied ? '1' : undefined} onClick={copy} aria-label="Copy this card as text">
                {copied ? <CheckIcon size={11} /> : <CopyIcon size={11} />}{copied ? 'Copied' : 'Copy'}
              </button>
            </div>
          )}
        </footer>
      ) : null}
    </section>
  );
}

const CardBody = memo(CardImpl);
// One bad card must not take the conversation down with it.
const Card = memo((props) => (
  <PaneBoundary what="This card" compact><CardBody {...props} /></PaneBoundary>
));
export default Card;

// What a reply's body leaves in place of a `card` fence. The parsed spec is cached
// with the text; everything live (which message, what sending does) is read
// from context at render time, so the cached tree never holds a stale callback.
export const CardSlot = memo(function CardSlot({ spec }) {
  const messageId = useContext(CardScope);
  return <Card spec={spec} messageId={messageId} />;
});

export function CardSkeleton() {
  return (
    <div className="card card-skel" role="status" aria-live="polite">
      <div className="card-skel-head"><span className="card-skel-dot" aria-hidden="true" />Building view…</div>
      <div className="card-skel-rows" aria-hidden="true"><i /><i /><i /></div>
    </div>
  );
}
