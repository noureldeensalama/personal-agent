// What the fixture core answers `app_get memory_graph` with. All synthetic:
// invented people and projects, and every link below is one the core could
// really make (a line that names a project or a person, a person's `who`).

const N = (id, kind, label, weight, file, date) => ({ id, kind, label, weight, ...(file ? { file } : {}), ...(date ? { date } : {}) });
const E = (a, b, why) => ({ a, b, why });

/** The normal fixture: you, two projects, a handful of people, lessons and facts. */
export function fixtureGraph() {
  const AW = 'f:projects/acme-website';
  const GN = 'f:projects/garden-notes';
  const nodes = [
    N('me', 'me', 'You', 34, 'me', '2026-05-12'),
    N(AW, 'project', 'Acme website', 52, 'projects/acme-website', '2026-05-13'),
    N(GN, 'project', 'Garden notes', 19, 'projects/garden-notes', '2026-05-13'),
    N('f:lessons', 'file', 'Lessons', 40, 'lessons', '2026-05-12'),
    N('f:setup', 'file', 'Setup', 12, 'setup', '2026-05-11'),
    N('f:people', 'file', 'People', 14, 'people', '2026-05-12'),
    N('p:alex', 'person', 'Alex', 6, 'people', '2026-05-12'),
    N('p:sam', 'person', 'Sam', 7, 'people', '2026-05-12'),
    N('p:priya', 'person', 'Priya', 4, 'people', '2026-05-11'),
    N('p:jordan', 'person', 'Jordan', 3, 'people', '2026-04-21'),
  ];
  const edges = [
    E('me', AW, 'names Acme website'), E('me', GN, 'links to [[projects/garden-notes]]'),
    E('p:alex', AW, 'who: runs design at Acme Corp'), E('p:sam', GN, 'who: shares the allotment'),
    E('p:priya', AW, 'names Acme website'), E('p:jordan', 'me', 'who: a friend from the running club'),
    E('f:people', 'p:alex', 'in People'), E('f:people', 'p:sam', 'in People'), E('f:people', 'p:priya', 'in People'),
    E('f:people', 'p:jordan', 'in People'), E('f:setup', AW, 'names Acme website'),
  ];
  const lessons = [
    ['f:lessons', 'Show a draft before sending anything', '2026-05-05', []],
    ['f:lessons', 'Say what was done and where to find it', '2026-05-09', []],
    ['f:lessons', 'Acme reviews go faster with a screenshot attached', '2026-05-07', [AW]],
    ['f:lessons', 'Keep morning summaries to five lines', '2026-04-30', []],
    ['f:lessons', 'Alex prefers one message with everything in it', '2026-05-11', ['p:alex']],
    ['f:lessons', 'Water the seedlings before a hot day, not after', '2026-05-03', [GN]],
  ];
  const facts = [
    [AW, 'Launch is planned for the end of the month', '2026-05-12', []],
    [AW, 'Priya is writing the pricing page copy', '2026-05-12', ['p:priya']],
    [AW, 'Alex wants the new logo on the home page', '2026-05-12', ['p:alex']],
    [GN, 'Sam has the spare key to the shed', '2026-05-12', ['p:sam']],
    ['me', 'Prefers short answers in the morning', '2026-05-02', []],
    ['me', 'Works on the Acme website and keeps garden notes', '2026-05-02', [AW, GN]],
    [GN, 'Tomatoes went in on the south bed', '2026-05-10', []],
    ['f:setup', 'Calendar is shared from alex@example.com', '2026-05-08', ['p:alex']],
  ];
  let k = 0;
  for (const [file, label, date, named] of lessons) {
    const id = `l:${(k += 1)}`;
    nodes.push(N(id, 'lesson', label, 1 + 1 + named.length, file.slice(2), date));
    edges.push(E(file, id, `in ${nodes.find(n => n.id === file).label}`));
    for (const t of named) edges.push(E(id, t, `names ${nodes.find(n => n.id === t).label}`));
  }
  for (const [file, label, date, named] of facts) {
    const id = `x:${(k += 1)}`;
    nodes.push(N(id, 'fact', label, 1 + 1 + named.length, file === 'me' ? 'me' : file.slice(2), date));
    edges.push(E(file, id, `in ${nodes.find(n => n.id === file).label}`));
    for (const t of named) edges.push(E(id, t, `names ${nodes.find(n => n.id === t).label}`));
  }
  return { nodes, edges };
}

function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6D2B79F5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** A synthetic graph at the cap: `n` nodes in realistic proportions, linked the way memory links. */
export function longGraph(n = 400, seed = 11) {
  const rand = rng(seed);
  const pick = list => list[Math.floor(rand() * list.length)];
  const day = back => {
    const d = new Date(Date.UTC(2026, 4, 13) - back * 86400000);
    return d.toISOString().slice(0, 10);
  };
  const nodes = [N('me', 'me', 'You', 40, 'me', day(1))];
  const edges = [];
  const seen = new Set();
  const link = (a, b, why) => {
    const key = a < b ? `${a}|${b}` : `${b}|${a}`;
    if (a === b || seen.has(key)) return;
    seen.add(key);
    edges.push(E(a, b, why));
  };
  const label = id => nodes.find(x => x.id === id).label;
  const share = { project: 0.03, file: 0.03, person: 0.15, lesson: 0.3 };
  const make = (kind, count, fn) => { for (let i = 0; i < count; i += 1) nodes.push(fn(i)); };
  const count = kind => Math.max(1, Math.round((n - 1) * share[kind]));
  make('project', count('project'), i => N(`f:projects/p${i}`, 'project', `Project ${i + 1}`, 10 + Math.floor(rand() * 50), `projects/p${i}`, day(Math.floor(rand() * 30))));
  const projects = nodes.filter(x => x.kind === 'project').map(x => x.id);
  make('file', count('file'), i => N(`f:notes/f${i}`, 'file', i % 4 === 0 ? `A memory file with a very long title that goes on and on ${i + 1}` : `Memory file ${i + 1}`, 5 + Math.floor(rand() * 60), `notes/f${i}`, day(Math.floor(rand() * 60))));
  const files = nodes.filter(x => x.kind === 'file').map(x => x.id);
  make('person', count('person'), i => N(`p:person-${i}`, 'person', `Person ${i + 1}`, 1 + Math.floor(rand() * 8), 'people', day(Math.floor(rand() * 90))));
  const folks = nodes.filter(x => x.kind === 'person').map(x => x.id);
  for (const id of folks) if (rand() < 0.7) link(id, pick(projects), `who: works on ${label(pick(projects))}`);
  for (const p of projects) link('me', p, 'names it');
  for (const f of files) { for (let j = 0; j < 3; j += 1) link(f, pick(projects), 'names a project'); if (rand() < 0.5) link(f, pick(folks), 'names a person'); }
  const lessonFile = files[0];
  let i = 0;
  while (nodes.length < n) {
    i += 1;
    const lesson = nodes.length % 2 === 0 && nodes.filter(x => x.kind === 'lesson').length < count('lesson');
    const id = `${lesson ? 'l' : 'x'}:${i}`;
    const home = lesson ? lessonFile : pick(['me', ...files, ...projects]);
    const text = lesson ? `Lesson ${i}: when this happens, do that` : `Fact ${i} that names something on file`;
    nodes.push(N(id, lesson ? 'lesson' : 'fact', i % 37 === 0 ? `${text}, written out at the full length a long memory line can have before it is cut` : text, 2, home === 'me' ? 'me' : home.slice(2), day(Math.floor(rand() * 120))));
    link(home, id, `in ${label(home)}`);
    if (!lesson || rand() < 0.4) link(id, rand() < 0.6 ? pick(projects) : pick(folks), 'names it');
  }
  return { nodes, edges };
}

const escape = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/**
 * A graph from an app document (the fixture transport's variants): its memory files, linked where one file's
 * title names a project by its title.
 */
export function graphFromState(state) {
  const nodes = [];
  const edges = [];
  for (const f of state?.memory?.files || []) {
    const project = f.id.startsWith('projects/');
    nodes.push(N(f.id === 'me' ? 'me' : `f:${f.id}`, f.id === 'me' ? 'me' : project ? 'project' : 'file', f.title || f.id, Math.max(1, f.facts || 1), f.id));
  }
  const names = nodes.filter(x => x.kind === 'project').map(x => ({ id: x.id, label: x.label, re: new RegExp(`(^|[^a-z0-9])${escape(x.label.toLowerCase())}($|[^a-z0-9])`) }));
  for (const node of nodes) {
    for (const p of names) if (p.id !== node.id && p.re.test(node.label.toLowerCase())) edges.push(E(node.id, p.id, `names ${p.label}`));
  }
  return { nodes, edges };
}
