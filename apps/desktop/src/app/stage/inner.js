// The orb's inner life: what the agent is doing inside a turn, as moments the
// orb plays. Pure logic and one small store; the engine (orb/engine.js) and the
// stage (Stage.jsx, Orb.jsx) draw from it.
//
//   recall  `memory_used` (through recall.js): a few motes,
//           coloured by kind as in the Brain's legend, drift in from above and
//           the sides and are absorbed into the surface, which ripples where
//           each lands. The first thing's name shows over the orb for 1.5 s.
//           Recalls that come while one is playing join it: one moment.
//   plan    the newest turn's step plan (`turn_plan`, held by
//           turnPlan.js): a thin ring of arcs round the orb, one per step,
//           filling as they finish, fading a few seconds after the turn ends.
//   work    the live step's words ("Searching the web", "Clicking") pick the
//           kind of motion: thinking swirls, a tool sends quick sparks round,
//           the web turns a globe's meridians, the screen is scanned.
//
// Times are Date.now() milliseconds; the engine maps them to its own clock.
// Nothing here touches the DOM.
import { createStore } from '../store.js';
import { planStore } from '../turnPlan.js';

/* ---- recall ------------------------------------------------------------------ */

export const MOTES_MAX = 6;
export const MOTE_STAGGER = 150; //  ms between two motes leaving
export const MOTE_TRAVEL = 1150; //  ms from the edge to the surface
export const RIPPLE_MS = 1000; //    the ripple where one lands
export const LABEL_MS = 1500; //     the first thing's name over the orb
export const REPEAT_MS = 8000; //    the same memories again this soon are not played twice

const KIND_OF_PREFIX = { p: 'person', l: 'lesson', x: 'fact' };
const KINDS = new Set(['me', 'project', 'person', 'lesson', 'fact', 'file']);

function kindOf(id, node) {
  if (node && KINDS.has(node.kind)) return node.kind;
  if (id === 'me') return 'me';
  if (id.startsWith('f:')) return id.startsWith('f:projects/') ? 'project' : 'file';
  return KIND_OF_PREFIX[id.split(':', 1)[0]] || 'file';
}

function nameOf(id, node) {
  const label = typeof node?.label === 'string' ? node.label.trim() : '';
  if (label) return label;
  if (id === 'me') return 'You';
  const slug = id.replace(/^[a-z]:/, '').split('/').pop() || id;
  return slug.split(/[-_\s]+/).filter(Boolean).map(w => w[0].toUpperCase() + w.slice(1)).join(' ') || slug;
}

/** Recalled node ids (recall.js) -> [{id, kind, label}], each once, at most MOTES_MAX. The graph, when loaded, names them. */
export function recallItems(ids, graph) {
  const nodes = new Map();
  for (const n of Array.isArray(graph?.nodes) ? graph.nodes : []) if (n && typeof n.id === 'string') nodes.set(n.id, n);
  const out = [];
  const seen = new Set();
  for (const id of Array.isArray(ids) ? ids : []) {
    if (typeof id !== 'string' || !id || seen.has(id)) continue;
    seen.add(id);
    const node = nodes.get(id);
    out.push({ id, kind: kindOf(id, node), label: nameOf(id, node) });
    if (out.length === MOTES_MAX) break;
  }
  return out;
}

/**
 * The names the window already holds, as graph nodes, for when the Brain's graph was never loaded: the app
 * document's memory files (`memory.files[].title`).
 */
export function stateGraph(data) {
  const nodes = [];
  for (const f of Array.isArray(data?.memory?.files) ? data.memory.files : []) {
    if (!f || typeof f.id !== 'string' || !f.id) continue;
    const id = f.id === 'me' ? 'me' : `f:${f.id}`;
    nodes.push({ id, kind: kindOf(id, null), label: typeof f.title === 'string' ? f.title : '' });
  }
  return { nodes };
}

// The sides the motes come from, in degrees counter-clockwise from three o'clock: high up first, then
// lower, one side then the other. Never straight above (the name sits there), never from under the orb
// (the transcript does), and never through the calm stage's glanceables (layout.js RING: 23° above and
// below the horizon on each side); only between them, close to the horizon. Each moment turns the set a
// few degrees and every other one mirrors it, so no two look alike.
const SIDES = [58, 122, 44, 136, 0, 180];
/** The side mote `slot` of moment `seq` comes from: radians, counter-clockwise from three o'clock (y up). */
export function moteAngle(slot, seq = 1) {
  const base = SIDES[slot % SIDES.length];
  // The gap between the glanceables at the horizon is narrow: those two turn less.
  const turn = (((seq * 37) % 13) - 6) * (base === 0 || base === 180 ? 0.4 : 1);
  const deg = base + turn;
  const a = (deg * Math.PI) / 180;
  return seq % 2 === 0 ? Math.PI - a : a;
}

/** Where a mote from side `a` lands: on the face you see, toward that side. A unit vector, view space. */
export function landingOf(a, out = [0, 0, 0]) {
  const x = Math.cos(a) * 0.62;
  const y = Math.sin(a) * 0.62;
  const z = 0.79;
  const len = Math.hypot(x, y, z);
  out[0] = x / len; out[1] = y / len; out[2] = z / len;
  return out;
}

const FROM = [0, 0, 0];
/**
 * Where a mote from side `a` is at flight `t` (0..1), in orb radii, view space, before perspective: the
 * shader's path (shaders.js, role 4), written out for the tests and the canvas fallback. It starts just
 * outside the orb's circle, bows a little round it (the higher it comes from, the more; one near the
 * horizon comes straight in between the glanceables), slows at first and is drawn in at the end.
 */
export function motePoint(a, t, radius = 1, out = [0, 0, 0]) {
  const e = t * t * (2 - t);
  const sx = Math.cos(a);
  const sy = Math.sin(a);
  landingOf(a, FROM);
  const from = [sx * 1.42, sy * 1.42, 0.2];
  const bow = 0.26 * sy;
  const bend = [sx * 1.08 - sy * bow, sy * 1.08 + sx * bow, 0.62];
  const u = 1 - e;
  for (let i = 0; i < 3; i += 1) out[i] = u * u * from[i] + 2 * u * e * bend[i] + e * e * FROM[i] * radius;
  return out;
}

/** When a moment is over: its last mote has landed and its ripple has faded. */
export function recallEnds(burst) {
  if (!burst || !burst.motes.length) return 0;
  return burst.motes[burst.motes.length - 1].at + MOTE_TRAVEL + RIPPLE_MS;
}

/**
 * A recall: a new moment, or more motes for the one playing. Returns the same
 * object when there is nothing new to show. A moment:
 *   {seq, start, motes: [{id, kind, at, slot, angle}], label, labelKind, labelUntil, shown: [ids]}
 */
export function reduceRecall(burst, items, now) {
  if (!Array.isArray(items) || !items.length) return burst;
  const playing = burst && now < recallEnds(burst);
  if (playing) {
    const have = new Set(burst.motes.map(m => m.id));
    const fresh = items.filter(i => !have.has(i.id)).slice(0, MOTES_MAX - burst.motes.length);
    if (!fresh.length) return burst;
    const motes = [...burst.motes];
    let at = Math.max(now, motes[motes.length - 1].at + MOTE_STAGGER);
    for (const item of fresh) {
      const slot = motes.length;
      motes.push({ id: item.id, kind: item.kind, at, slot, angle: moteAngle(slot, burst.seq) });
      at += MOTE_STAGGER;
    }
    return { ...burst, motes, shown: [...burst.shown, ...fresh.map(i => i.id)] };
  }
  // Just played: what it showed is not shown again so soon.
  const recent = burst && now < recallEnds(burst) + REPEAT_MS ? new Set(burst.shown) : null;
  const fresh = recent ? items.filter(i => !recent.has(i.id)) : items;
  if (!fresh.length) return burst;
  const seq = (burst?.seq || 0) + 1;
  const motes = fresh.slice(0, MOTES_MAX).map((item, slot) => ({ id: item.id, kind: item.kind, at: now + slot * MOTE_STAGGER, slot, angle: moteAngle(slot, seq) }));
  const named = fresh.find(i => i.kind !== 'me');
  return {
    seq,
    start: now,
    motes,
    label: named ? named.label : '',
    labelKind: named ? named.kind : '',
    labelUntil: named ? now + LABEL_MS : 0,
    shown: motes.map(m => m.id),
  };
}

/** The name over the orb right now: {text, kind, seq}, or null. */
export function recallLabelOf(burst, now) {
  if (!burst || !burst.label || now >= burst.labelUntil) return null;
  return { text: burst.label, kind: burst.labelKind, seq: burst.seq };
}

const LAND = [0, 0, 0];
/**
 * The moment at `now`, as the shader reads it (four numbers per mote slot):
 *   mote  cos, sin of the side it comes from, its size, its flight 0..1 (-1: not flying)
 *   land  where it landed (unit, view space), the ripple's age 0..1 (-1: none)
 * Writes into the arrays it is given; allocates nothing.
 */
export function sampleRecall(burst, now, mote, land) {
  let flying = false;
  let rippling = false;
  const motes = burst ? burst.motes : [];
  for (let k = 0; k < MOTES_MAX; k += 1) {
    const i = k * 4;
    const m = motes[k];
    if (!m) { mote[i + 3] = -1; land[i + 3] = -1; continue; }
    const t = (now - m.at) / MOTE_TRAVEL;
    const age = (now - m.at - MOTE_TRAVEL) / RIPPLE_MS;
    mote[i] = Math.cos(m.angle);
    mote[i + 1] = Math.sin(m.angle);
    // The first is a touch larger: it carries the name.
    mote[i + 2] = k === 0 ? 1.15 : 1;
    mote[i + 3] = t >= 0 && t <= 1 ? t : -1;
    landingOf(m.angle, LAND);
    land[i] = LAND[0]; land[i + 1] = LAND[1]; land[i + 2] = LAND[2];
    land[i + 3] = age >= 0 && age < 1 ? age : -1;
    if (mote[i + 3] >= 0) flying = true;
    if (land[i + 3] >= 0) rippling = true;
  }
  return { flying, rippling, live: !!burst && now < recallEnds(burst) };
}

/* ---- what kind of work ---------------------------------------------------------- */

// The core says what a tool is doing in plain words (core/activity.py `describe`).
const WEB = /\b(web|brows\w*|page|site|online|url|links?|fetching)\b|\bsearch(ing|es)?\b(?!\s+(files|memory|skills))/i;
const SCREEN = /\b(screen|click\w*|typing|press\w* keys|scroll\w*|dragg\w*|switching apps|what['’]s open|setting a value|controlling an app|window|image|cursor|mouse)\b|^looking at\b/i;

/** 'web' | 'screen' | 'tool' for a live step's words. */
export function stepKind(text) {
  const s = String(text || '').trim();
  if (!s) return 'tool';
  if (WEB.test(s)) return 'web';
  if (SCREEN.test(s)) return 'screen';
  return 'tool';
}

/** The kind of motion: 'think' | 'tool' | 'web' | 'screen' | '' (none beyond the state's own). */
export function activityOf({ orbState, phase = '', step = '', live = [] } = {}) {
  if (orbState === 'thinking') return 'think';
  if (orbState !== 'working') return '';
  const text = phase === 'working' && step ? step : ((live || []).find(l => l && l.step)?.step || step || '');
  return stepKind(text);
}

/* ---- the plan --------------------------------------------------------------- */
//
// The plans themselves are turnPlan.js's (fed by socket.js, read by Chat and the
// strip). The ring follows the newest of them on the window's clock: when it was
// last seen to change, and when its turn ended (the core's closing `done: true`
// frame; or every step settled; or the voice's own turn over; or, as a last
// resort, nothing heard of it for PLAN_STALE).

export const PLAN_MAX = 30; //      as turnPlan.js holds
export const PLAN_LINGER = 3000; // the ring stays this long after the turn ends,
export const PLAN_FADE = 700; //    then fades out over this
export const PLAN_STALE = 180000; // a plan nothing has said anything about for this long has ended
const ENDED_KEEP = 8;

const settled = items => items.length > 0 && items.every(i => i.state === 'done' || i.state === 'failed');

export const PLAN_INITIAL = Object.freeze({ seq: 0, turn: '', items: [], src: null, at: 0, endedAt: 0, endedBy: '', ended: [] });

/** The plan of the turn that wrote last (turnPlan.js's store), or null. */
export function newestPlan(plans) {
  const order = Array.isArray(plans?.order) ? plans.order : [];
  const id = order[order.length - 1];
  return (id && plans.turns?.[id]) || null;
}

/**
 * The ring.
 *   {type: 'plan', plan, initial?}  turnPlan.js's newest plan, {turn, items, done}, as it changed;
 *                                    `initial`: read when the stage first came up (a finished one is long gone)
 *   {type: 'end', turn}              that turn is over ('' = whatever turn is up: the voice's own)
 */
export function reducePlan(state, ev, now) {
  if (!ev) return state;
  if (ev.type === 'end') {
    const turn = typeof ev.turn === 'string' ? ev.turn : '';
    const ended = turn && !state.ended.includes(turn) ? [...state.ended, turn].slice(-ENDED_KEEP) : state.ended;
    const mine = !turn || !state.turn || turn === state.turn;
    if (state.items.length && !state.endedAt && mine) return { ...state, ended, endedAt: now, endedBy: 'turn' };
    return ended === state.ended ? state : { ...state, ended };
  }
  if (ev.type !== 'plan') return state;
  const plan = ev.plan;
  if (!plan || typeof plan !== 'object' || plan === state.src) return state;
  const turn = typeof plan.turn === 'string' ? plan.turn : '';
  const items = (Array.isArray(plan.items) ? plan.items : []).slice(0, PLAN_MAX);
  const same = state.seq > 0 && turn === state.turn;
  let endedAt = same ? state.endedAt : 0;
  let endedBy = same ? state.endedBy : '';
  if (plan.done === true || (turn && state.ended.includes(turn))) {
    // A turn that had finished before the stage first came up is not drawn at all.
    if (ev.initial && !same) { endedAt = now - PLAN_LINGER - PLAN_FADE; endedBy = 'done'; }
    else if (!endedAt || endedBy === 'settled') { endedAt = endedAt || now; endedBy = 'done'; }
  } else if (settled(items)) {
    if (!endedAt) { endedAt = now; endedBy = 'settled'; }
  } else if (endedBy === 'settled') {
    // The agent added a step after all were finished: the turn goes on.
    endedAt = 0;
    endedBy = '';
  }
  return { ...state, seq: same ? state.seq : state.seq + 1, turn, items, src: plan, at: now, endedAt, endedBy };
}

/**
 * What the ring shows at `now`: {show, fading, gone, until, items, of, done, failed, doing, endedAt}.
 * `until` is when this next changes by itself (the stage sets one timer for it).
 */
export function planView(state, now) {
  const items = state?.items || [];
  const of = items.length;
  const base = { items, of, done: 0, failed: 0, doing: -1, endedAt: state?.endedAt || 0 };
  if (!of) return { ...base, show: false, fading: false, gone: true, until: 0 };
  items.forEach((it, i) => {
    if (it.state === 'done') base.done += 1;
    else if (it.state === 'failed') base.failed += 1;
    else if (it.state === 'doing' && base.doing < 0) base.doing = i;
  });
  const end = state.endedAt || (now - state.at >= PLAN_STALE ? state.at + PLAN_STALE : 0);
  if (!end) return { ...base, show: true, fading: false, gone: false, until: state.at + PLAN_STALE + PLAN_LINGER };
  const t = now - end;
  if (t < PLAN_LINGER) return { ...base, show: true, fading: false, gone: false, until: end + PLAN_LINGER };
  if (t < PLAN_LINGER + PLAN_FADE) return { ...base, show: true, fading: true, gone: false, until: end + PLAN_LINGER + PLAN_FADE };
  return { ...base, show: false, fading: false, gone: true, until: 0 };
}

const TAU = Math.PI * 2;
/** One arc per step: [{a0, a1}], radians clockwise from twelve o'clock, equal, a gap between each. */
export function ringSegments(n) {
  if (!(n > 0)) return [];
  const gap = n === 1 ? 0.14 : Math.max(0.05, Math.min(0.16, 0.5 / n));
  const span = (TAU - n * gap) / n;
  const out = [];
  for (let i = 0; i < n; i += 1) {
    const a0 = gap / 2 + i * (span + gap);
    out.push({ a0, a1: a0 + span });
  }
  return out;
}

const fmt = v => {
  const r = Math.round(v * 100) / 100;
  return Object.is(r, -0) ? '0' : String(r);
};
/** The SVG path of an arc of radius r, centred on 0,0, from a0 to a1 clockwise from twelve. */
export function arcPath(a0, a1, r) {
  const x0 = r * Math.sin(a0);
  const y0 = -r * Math.cos(a0);
  const x1 = r * Math.sin(a1);
  const y1 = -r * Math.cos(a1);
  return `M${fmt(x0)} ${fmt(y0)}A${fmt(r)} ${fmt(r)} 0 ${a1 - a0 > Math.PI ? 1 : 0} 1 ${fmt(x1)} ${fmt(y1)}`;
}

/* ---- the store ---------------------------------------------------------------- */

export const innerStore = createStore({ recall: null, plan: PLAN_INITIAL });

/** Node ids the agent just recalled (recall.js): a moment for the orb. -> true when one starts or grows. */
export function takeRecall(ids, now = Date.now(), graph = null) {
  const before = innerStore.getState().recall;
  const after = reduceRecall(before, recallItems(ids, graph), now);
  if (after === before) return false;
  innerStore.patch({ recall: after });
  return true;
}

function ring(ev, now) {
  const before = innerStore.getState().plan;
  const after = reducePlan(before, ev, now);
  if (after !== before) innerStore.patch({ plan: after });
}

let following = false;
/**
 * The ring follows turnPlan.js's newest plan from now on (the stage calls this when it first comes up; once is
 * enough, and it keeps following while another view is up, so a turn that ends meanwhile is timed right).
 */
export function startRing(clock = () => Date.now()) {
  if (following) return;
  following = true;
  ring({ type: 'plan', plan: newestPlan(planStore.getState()), initial: true }, clock());
  planStore.subscribe(() => ring({ type: 'plan', plan: newestPlan(planStore.getState()) }, clock()));
}

/** A turn ended (the voice's turn is over; '' = whatever is up). The core's closing frame says the same. */
export function endPlan(turn = '', now = Date.now()) {
  ring({ type: 'end', turn }, now);
}

/** For the tests and the dev drawer. */
export function resetInner() {
  innerStore.replace({ recall: null, plan: PLAN_INITIAL });
}
