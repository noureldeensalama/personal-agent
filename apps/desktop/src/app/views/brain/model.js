// The Memory view's Brain mode: the core's `memory_graph` as flat arrays the
// layout, the picker and the renderer share. Pure: no React, no GL, no clock.
//
//   graph  {nodes: [{id, kind, label, file, date, weight}], edges: [{a, b, why}]}
//   ids    "me" (you), "f:<memory file>" (a file: "f:projects/garden"), "p:<slug>" (a person), "l:…" (a
//          lesson), "x:…" (a fact)
//
// Colours come from the orb's palette (stage/orb/palette.js): each kind takes
// one state's core colour, so the brain and the orb are one family (the teal
// to violet gradient) and both themes are already tuned.
import { paletteFor } from '../../stage/orb/palette.js';
import { shortDate } from '../../format.js';

export const KINDS = Object.freeze(['me', 'project', 'person', 'lesson', 'fact', 'file']);

export const KIND_LABELS = Object.freeze({
  me: 'You', project: 'Project', person: 'Person', lesson: 'Lesson', fact: 'Fact', file: 'Memory file',
});

export const KIND_PLURALS = Object.freeze({
  me: 'You', project: 'Projects', person: 'People', lesson: 'Lessons', fact: 'Facts', file: 'Files',
});

// Which orb state lends each kind its colour.
const KIND_STATE = Object.freeze({
  me: 'speaking', project: 'listening', person: 'working', lesson: 'thinking', fact: 'idle', file: 'asleep',
});

export function kindColor(kind, theme = 'dark') {
  const set = paletteFor(theme);
  return (set[KIND_STATE[kind]] || set.idle).core;
}

const FILE = KINDS.indexOf('file');

/** On-screen radius (CSS px, before zoom) of a node's bright core. */
export function nodeRadius(weight, kind) {
  if (kind === 'me') return 15;
  const w = Math.max(1, Number(weight) || 1);
  return Math.min(12, 2.1 + 1.45 * Math.sqrt(w - 1));
}

function normalize(text) {
  return String(text ?? '')
    .toLowerCase()
    .replace(/[ً-ْـ]/g, '')
    .replace(/[أإآ]/g, 'ا')
    .replace(/ى/g, 'ي')
    .replace(/ة/g, 'ه')
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * The model: n nodes and e edges.
 *   ids, labels, files, dates   per node (strings)
 *   kind (Uint8, index in KINDS), weight, radius, degree
 *   edges (Uint32, 2 per edge: node indexes), whys
 *   neighbours[i]               the node indexes linked to i
 *   index                       id -> node index;  me: you, or -1
 */
export function toModel(graph) {
  const rawNodes = Array.isArray(graph?.nodes) ? graph.nodes : [];
  const rawEdges = Array.isArray(graph?.edges) ? graph.edges : [];
  const index = new Map();
  const ids = [];
  const labels = [];
  const files = [];
  const dates = [];
  const kinds = [];
  const weights = [];
  for (const node of rawNodes) {
    const id = typeof node?.id === 'string' ? node.id : '';
    if (!id || index.has(id)) continue;
    index.set(id, ids.length);
    ids.push(id);
    labels.push(String(node.label ?? '').trim() || id);
    files.push(typeof node.file === 'string' ? node.file : '');
    dates.push(typeof node.date === 'string' ? node.date : '');
    const k = KINDS.indexOf(node.kind);
    kinds.push(k < 0 ? FILE : k);
    weights.push(Math.max(1, Number(node.weight) || 1));
  }
  const n = ids.length;
  const pairs = [];
  const whys = [];
  const seen = new Set();
  for (const edge of rawEdges) {
    const a = index.get(edge?.a);
    const b = index.get(edge?.b);
    if (a === undefined || b === undefined || a === b) continue;
    const key = a < b ? `${a}:${b}` : `${b}:${a}`;
    if (seen.has(key)) continue;
    seen.add(key);
    pairs.push(a, b);
    whys.push(String(edge.why ?? ''));
  }
  const e = whys.length;
  const edges = Uint32Array.from(pairs);
  const degree = new Uint16Array(n);
  const lists = Array.from({ length: n }, () => []);
  for (let k = 0; k < e; k += 1) {
    const a = edges[k * 2];
    const b = edges[k * 2 + 1];
    degree[a] += 1;
    degree[b] += 1;
    lists[a].push(b);
    lists[b].push(a);
  }
  // A line held in its file ("in Lessons") is structure; a link that names something is meaning. The first
  // is drawn fainter and pulls less, so a file with a hundred lines is not a starburst.
  const strength = new Float32Array(e);
  for (let k = 0; k < e; k += 1) strength[k] = whys[k].startsWith('in ') ? 0.35 : 1;
  const kind = Uint8Array.from(kinds);
  const weight = Float32Array.from(weights);
  const radius = new Float32Array(n);
  for (let i = 0; i < n; i += 1) radius[i] = nodeRadius(weight[i], KINDS[kind[i]]);
  const searchable = labels.map(normalize);
  return {
    n, e, ids, labels, files, dates, kind, weight, radius, degree, edges, whys, strength, index, searchable,
    neighbours: lists.map(list => Int32Array.from(list)),
    me: index.has('me') ? index.get('me') : -1,
  };
}

/** How many of each kind, in legend order, only the kinds present. */
export function counts(model) {
  const out = {};
  for (let i = 0; i < model.n; i += 1) {
    const k = KINDS[model.kind[i]];
    out[k] = (out[k] || 0) + 1;
  }
  return Object.fromEntries(KINDS.filter(k => out[k]).map(k => [k, out[k]]));
}

/** What a click opens, as the List view would: the memory file it lives in; null when it has none. */
export function openTarget(model, i) {
  if (!(i >= 0 && i < model.n)) return null;
  return model.files[i] ? { view: 'memory', sel: model.files[i] } : null;
}

/** The nodes whose label holds the query. `count` is -1 when there is no query (nothing is dimmed). */
export function matchQuery(model, query) {
  const want = normalize(query);
  const lit = new Uint8Array(model.n);
  if (!want) return { lit, count: -1, first: -1 };
  let count = 0;
  let first = -1;
  for (let i = 0; i < model.n; i += 1) {
    if (model.searchable[i].includes(want)) {
      lit[i] = 1;
      count += 1;
      // The first match is the heaviest one: Enter goes there.
      if (first < 0 || model.weight[i] > model.weight[first]) first = i;
    }
  }
  return { lit, count, first };
}

/**
 * What is lit. node: 2 the one in focus (or a search match), 1 its neighbour, 0 normal, -1 dimmed.
 * edge (two per edge, one per end): 1 lit, 0 normal, -1 dimmed. Hover wins over the selection,
 * the selection over the search.
 */
export function highlight(model, { hover = -1, selected = -1, query = null } = {}, out = null) {
  const node = out?.node?.length === model.n ? out.node : new Float32Array(model.n);
  const edge = out?.edge?.length === model.e * 2 ? out.edge : new Float32Array(model.e * 2);
  const focus = hover >= 0 && hover < model.n ? hover : selected >= 0 && selected < model.n ? selected : -1;
  if (focus >= 0) {
    node.fill(-1);
    edge.fill(-1);
    node[focus] = 2;
    for (const j of model.neighbours[focus]) node[j] = 1;
    for (let k = 0; k < model.e; k += 1) {
      if (model.edges[k * 2] === focus || model.edges[k * 2 + 1] === focus) { edge[k * 2] = 1; edge[k * 2 + 1] = 1; }
    }
  } else if (query && query.count >= 0) {
    for (let i = 0; i < model.n; i += 1) node[i] = query.lit[i] ? 2 : -1;
    for (let k = 0; k < model.e; k += 1) {
      const v = query.lit[model.edges[k * 2]] && query.lit[model.edges[k * 2 + 1]] ? 1 : -1;
      edge[k * 2] = v;
      edge[k * 2 + 1] = v;
    }
  } else {
    node.fill(0);
    edge.fill(0);
  }
  return { node, edge, focus };
}

/** The tooltip's words for a node, or null. */
export function describe(model, i) {
  if (!(i >= 0 && i < model.n)) return null;
  return { label: model.labels[i], kind: KIND_LABELS[KINDS[model.kind[i]]], date: model.dates[i] ? shortDate(model.dates[i]) : '', links: model.degree[i] };
}
