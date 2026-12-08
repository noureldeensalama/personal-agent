import test from 'node:test';
import assert from 'node:assert/strict';
import {
  CARD_CAPS, cardId, cardPlainText, chartDomain, compactNumber, drawableTable, extractCards, fenceInfo,
  formatNumberish, formatValue, normalizeCard, openCardFence, parseCardSource,
  parseLenientJson, parseNumberish, replyPlainText, safeUrl, stripCardFences,
} from '../src/cards.js';

const fence = (obj) => `\`\`\`card\n${typeof obj === 'string' ? obj : JSON.stringify(obj)}\n\`\`\``;

// ── Lenient JSON ────────────────────────────────────────────────────────

test('strict JSON parses as is', () => {
  assert.deepEqual(parseLenientJson('{"type":"stats","items":[]}'), { type: 'stats', items: [] });
});

test('trailing commas and curly quotes are repaired, once', () => {
  assert.deepEqual(parseLenientJson('{"type":"list","items":["a","b",],}'), { type: 'list', items: ['a', 'b'] });
  assert.deepEqual(parseLenientJson('{“type”: “choices”, “items”: [“Go”, “Cancel”]}'), { type: 'choices', items: ['Go', 'Cancel'] });
});

test('anything that is not an object, or is hopeless, is null rather than a throw', () => {
  for (const bad of ['', '   ', '[1,2]', '"text"', '42', 'null', '{type: stats}', '{"a":', undefined, null]) {
    assert.equal(parseLenientJson(bad), null, String(bad));
  }
  assert.equal(parseLenientJson(`{"type":"list","x":"${'y'.repeat(CARD_CAPS.source)}"}`), null, 'oversized source');
});

// ── Normalising ─────────────────────────────────────────────────────────

test('an unknown or missing type is not a card', () => {
  assert.equal(normalizeCard({ type: 'pie', items: [1] }), null);
  assert.equal(normalizeCard({ items: [1] }), null);
  assert.equal(normalizeCard({ type: 'constructor' }), null, 'prototype keys are not card types');
  assert.equal(normalizeCard(null), null);
  assert.equal(normalizeCard([]), null);
});

test('stats keep at most six tiles, coerce numbers, and infer a tone from the delta', () => {
  const items = Array.from({ length: 9 }, (_, i) => ({ label: `L${i}`, value: i * 10 }));
  items[0] = { label: 'Signups', value: '128', delta: '+12%', trend: [3, '5', 4, null, 'x', 9], extra: 'ignored' };
  items[1] = { label: 'Churn', value: '2.1%', delta: '−0.4%' };
  items[2] = { label: 'Flat', value: 7, delta: '0', tone: 'sideways' };
  const card = normalizeCard({ type: 'stats', title: 'Week', items });
  assert.equal(card.items.length, 6);
  assert.equal(card.items[0].tone, 'up');
  assert.deepEqual(card.items[0].trend, [3, 5, 4, 9]);
  assert.equal(card.items[0].extra, undefined, 'unknown fields are dropped');
  assert.equal(card.items[1].tone, 'down');
  assert.equal(card.items[2].tone, 'flat');
  assert.equal(card.items[3].value, '30', 'numbers become text');
  assert.equal(normalizeCard({ type: 'stats', items: [{ label: { nested: 1 }, value: [1] }] }), null, 'non-text values are dropped');
});

test('a chart caps series and labels, pads values and picks a sensible kind', () => {
  const labels = Array.from({ length: 30 }, (_, i) => `D${i}`);
  const series = Array.from({ length: 6 }, (_, j) => ({ name: `S${j}`, values: labels.map((_, i) => i + j) }));
  const card = normalizeCard({ type: 'chart', labels, series });
  assert.equal(card.labels.length, 24);
  assert.equal(card.series.length, 4);
  assert.equal(card.series[0].values.length, 24);
  assert.equal(card.kind, 'line', 'many points default to a line');

  const short = normalizeCard({ type: 'chart', kind: 'bar', labels: ['a', 'b', 'c'], series: [{ values: [1, 'nope'] }] });
  assert.deepEqual(short.series[0].values, [1, null, null]);
  assert.equal(short.kind, 'bar');

  const bare = normalizeCard({ type: 'chart', values: [4, 5, 6] });
  assert.equal(bare.series.length, 1, 'a bare values array is one series');
  assert.equal(bare.labels.length, 3);

  assert.equal(normalizeCard({ type: 'chart', series: [{ values: ['a', null] }] }), null, 'no numbers, no chart');
  assert.equal(normalizeCard({ type: 'chart', kind: 'line', values: [5] }).kind, 'bar', 'one point cannot be a line');
});

test('a table keeps 30 rows, says how many more there were, and finds numeric columns', () => {
  const rows = Array.from({ length: 40 }, (_, i) => [`Acme ${i}`, `$${(i + 1) * 100}`, i % 2 ? '12%' : '']);
  const card = normalizeCard({ type: 'table', columns: ['Name', 'MRR', 'Growth'], rows });
  assert.equal(card.rows.length, 30);
  assert.equal(card.more, 10);
  assert.deepEqual(card.numeric, [false, true, true]);
  const fromObjects = normalizeCard({ type: 'table', columns: ['a', 'b'], rows: [{ a: 1, b: 'x' }] });
  assert.deepEqual(fromObjects.rows, [['1', 'x']], 'object rows map onto the columns');
  const wide = normalizeCard({ type: 'table', rows: [Array.from({ length: 12 }, (_, i) => i)] });
  assert.equal(wide.columns.length, CARD_CAPS.tableCols);
  assert.equal(normalizeCard({ type: 'table', rows: [] }), null);
});

test('a list only keeps real web links, and at most twelve items', () => {
  const items = [
    { title: 'Docs', url: 'https://example.com/docs', sub: 'Read me', meta: '2m' },
    { title: 'Evil', url: 'javascript:alert(1)' },
    { title: 'File', url: 'file:///etc/passwd' },
    { title: 'Spaced', url: 'https://exa mple.com' },
    'Plain string item',
    { sub: 'no title' },
    ...Array.from({ length: 20 }, (_, i) => ({ title: `T${i}` })),
  ];
  const card = normalizeCard({ type: 'list', items });
  assert.equal(card.items.length, 12);
  assert.equal(card.items[0].url, 'https://example.com/docs');
  assert.equal(card.items[1].url, '');
  assert.equal(card.items[2].url, '');
  assert.equal(card.items[3].url, '');
  assert.equal(card.items[4].title, 'Plain string item');
  assert.equal(safeUrl('HTTP://Example.com'), 'http://example.com/');
  assert.equal(safeUrl('data:text/html,hi'), '');
});

test('steps understand common state words and default to todo', () => {
  const card = normalizeCard({
    type: 'steps',
    items: [{ text: 'a', state: 'done' }, { text: 'b', state: 'In_Progress' }, { text: 'c', state: 'error' }, { text: 'd' }, 'e'],
  });
  assert.deepEqual(card.items.map((s) => s.state), ['done', 'doing', 'failed', 'todo', 'todo']);
});

test('choices are deduplicated, capped at five, and accept {label} objects', () => {
  const card = normalizeCard({ type: 'choices', items: ['Go', 'go', { label: 'Go on Sam’s account' }, 'Cancel', 'A', 'B', 'C', 'D'] });
  assert.deepEqual(card.items.map((c) => c.label), ['Go', 'Go on Sam’s account', 'Cancel', 'A', 'B']);
  assert.deepEqual(card.items[0], { label: 'Go', say: 'Go' }, 'a plain string sends itself');
  assert.equal(normalizeCard({ type: 'choices', items: [] }), null);
});

test('actions are capped at three and need a label; say falls back to the label', () => {
  const card = normalizeCard({
    type: 'list',
    items: ['x'],
    actions: [{ label: 'Open', say: 'Open the dashboard' }, { label: 'Again' }, { say: 'no label' }, { label: 'C', say: 'c' }, { label: 'D', say: 'd' }],
  });
  assert.deepEqual(card.actions, [
    { label: 'Open', say: 'Open the dashboard' },
    { label: 'Again', say: 'Again' },
    { label: 'C', say: 'c' },
  ]);
});

test('normalising is idempotent, so the same card keeps its identity', () => {
  const raw = { type: 'table', title: 'T', columns: ['a', 'b'], rows: Array.from({ length: 35 }, (_, i) => [i, `v${i}`]) };
  const once = normalizeCard(raw);
  const twice = normalizeCard(JSON.parse(JSON.stringify(once)));
  assert.deepEqual(twice, once);
  assert.equal(cardId(twice), cardId(once));
  assert.notEqual(cardId(once), cardId(normalizeCard({ ...raw, title: 'Other' })));
});

// ── Fences ──────────────────────────────────────────────────────────────

test('fence info reads the tag and body on the next line or the same one', () => {
  assert.deepEqual(fenceInfo('```card\n{"a":1}\n```'), { lang: 'card', body: '{"a":1}\n' });
  assert.deepEqual(fenceInfo('```card {"a":1}```'), { lang: 'card', body: '{"a":1}' });
  assert.equal(fenceInfo('```js\nx\n```').lang, 'js');
});

test('an open card fence is detected while streaming, closed ones are not', () => {
  const head = 'Here is your week:\n\n';
  assert.deepEqual(openCardFence(`${head}\`\`\`card\n{"type":"st`), { index: head.length, kind: 'card' });
  assert.deepEqual(openCardFence(`${head}\`\`\`car`), { index: head.length, kind: 'maybe' });
  assert.deepEqual(openCardFence(`${head}\`\`\``), { index: head.length, kind: 'maybe' });
  assert.equal(openCardFence(`${head}${fence({ type: 'list', items: ['a'] })}`), null);
  assert.equal(openCardFence(`${head}\`\`\`js\nconst x`), null, 'an open code fence is not a card');
  assert.equal(openCardFence('no fences at all'), null);
  // The closing fence half-arrived: still open.
  assert.equal(openCardFence(`\`\`\`card\n{"type":"list"}\n\`\``).kind, 'card');
});

test('cards are extracted in order; invalid ones are skipped', () => {
  const text = [
    'Intro',
    fence({ type: 'stats', items: [{ label: 'A', value: 1 }] }),
    fence('{not json'),
    fence({ type: 'mystery' }),
    '```js\nconst x = 1;\n```',
    fence({ type: 'choices', items: ['Yes', 'No'] }),
  ].join('\n\n');
  const cards = extractCards(text);
  assert.deepEqual(cards.map((c) => c.type), ['stats', 'choices']);
});

test('stripping card fences leaves the prose, and cuts a half-written card', () => {
  const text = `Here you go.\n\n${fence({ type: 'list', items: ['a'] })}\n\n\nWant more?`;
  assert.equal(stripCardFences(text), 'Here you go.\n\nWant more?');
  assert.equal(stripCardFences('Building it\n```card\n{"type":"li'), 'Building it');
  assert.equal(stripCardFences('```js\ncode\n```'), '```js\ncode\n```', 'code fences stay');
});

test('a parsed card source is cached, so the same text gives the same spec object', () => {
  const body = '{"type":"list","items":["cached"]}';
  assert.equal(parseCardSource(body), parseCardSource(body));
  assert.equal(parseCardSource('{"type":"nope"}'), null);
});

// ── Text ────────────────────────────────────────────────────────────────

test('copy turns each card type into readable text', () => {
  assert.equal(
    cardPlainText(normalizeCard({ type: 'stats', title: 'Week', items: [{ label: 'Signups', value: '128', delta: '+12%' }] })),
    'Week\nSignups: 128 (+12%)',
  );
  assert.equal(
    cardPlainText(normalizeCard({ type: 'table', columns: ['A', 'B'], rows: [[1, 2]] })),
    'A | B\n1 | 2',
  );
  assert.equal(
    cardPlainText(normalizeCard({ type: 'steps', items: [{ text: 'one', state: 'done' }, { text: 'two', state: 'doing' }] })),
    '[x] one\n[~] two',
  );
  assert.match(cardPlainText(normalizeCard({ type: 'chart', labels: ['Mon', 'Tue'], series: [{ name: 'Visits', values: [3, 4] }], unit: 'k' })), /Visits — Mon: 3, Tue: 4 k/);
  assert.equal(cardPlainText(normalizeCard({ type: 'choices', items: ['Go', 'Cancel'] })), 'Options: Go / Cancel');
  const reply = `Pick one:\n${fence({ type: 'choices', items: ['Go', 'Cancel'] })}`;
  assert.equal(replyPlainText(reply), 'Pick one:\nOptions: Go / Cancel');
});

// ── Numbers and time ────────────────────────────────────────────────────

test('numberish values round-trip so a count-up lands on the exact text', () => {
  for (const s of ['$1,240', '12.5%', '+12%', '−8 ms', '128', '3.2M', '€0.99']) {
    const p = parseNumberish(s);
    assert.ok(p, s);
    assert.equal(formatNumberish(p, p.value), s, s);
  }
  assert.equal(formatNumberish(parseNumberish('$1,240'), 620), '$620');
  assert.equal(formatNumberish(parseNumberish('12.5%'), 6.25), '6.3%');
  assert.equal(formatNumberish(parseNumberish('US$12'), 12), 'US$12');
  for (const s of ['2030-01-15', '12:30', 'n/a', '', 'v1.2.3', 'about 5 or 6', 'Oct 6', 'Q3 2026']) {
    assert.equal(parseNumberish(s), null, s);
  }
});

test('chart domains are clean and bars always include zero', () => {
  assert.deepEqual(chartDomain([{ values: [3, 5, 4, 8, 9, 12] }], 'bar'), { lo: 0, hi: 15 });
  const neg = chartDomain([{ values: [-4, 6] }], 'bar');
  assert.ok(neg.lo <= -4 && neg.hi >= 6);
  const line = chartDomain([{ values: [100, 102, 104] }], 'line');
  assert.ok(line.lo <= 100 && line.lo > 0 && line.hi >= 104, JSON.stringify(line));
  assert.deepEqual(chartDomain([{ values: [null] }], 'bar'), { lo: 0, hi: 1 });
  const flat = chartDomain([{ values: [5, 5] }], 'line');
  assert.ok(flat.lo < 5 && flat.hi > 5);
});

test('values are compact and carry their unit', () => {
  assert.equal(compactNumber(1240), '1.2K');
  assert.equal(compactNumber(12400), '12K');
  assert.equal(compactNumber(2500000), '2.5M');
  assert.equal(formatValue(1240, '$'), '$1.2K');
  assert.equal(formatValue(-5, '$'), '-$5');
  assert.equal(formatValue(12, '%'), '12%');
  assert.equal(formatValue(120, 'ms'), '120 ms');
  assert.equal(formatValue(null, '%'), '–');
});

// ── What models actually write ──────────────────────────────────────────

import {
  cardSegments, inferCardType, openBareObject, repairJsonish,
} from '../src/cards.js';

test('1) unquoted keys parse, without touching text inside strings', () => {
  assert.deepEqual(parseLenientJson('{choices:["Go","Cancel"]}'), { choices: ['Go', 'Cancel'] });
  const chart = normalizeCard(parseLenientJson('{type:"chart", labels:["Mon","Tue"], series:[{name:"Signups", values:[3,5]}],}'));
  assert.equal(chart.type, 'chart');
  assert.deepEqual(chart.series[0].values, [3, 5]);
  const list = parseLenientJson('{type:"list", items:[{title:"Call Alex, time: 5pm", sub:"Alex said “hi”"}]}');
  assert.equal(list.items[0].title, 'Call Alex, time: 5pm', 'a ", word:" inside a string is not a key');
  assert.equal(list.items[0].sub, 'Alex said “hi”', 'curly quotes inside a string are kept');
  assert.deepEqual(parseLenientJson("{'type':'list','items':['a'], done: True, x: None}"), { type: 'list', items: ['a'], done: true, x: null });
  assert.deepEqual(parseLenientJson('{“type”: “choices”, // a comment\n items: [‘Yes’, ‘No’]}'), { type: 'choices', items: ['Yes', 'No'] });
  assert.equal(repairJsonish('{a: 1, b: [1,2,],}'), '{"a": 1, "b": [1,2]}');
});

test('2) a missing type is inferred from the shape', () => {
  assert.equal(inferCardType({ choices: ['a'] }), 'choices');
  assert.equal(inferCardType({ labels: ['a'], series: [] }), 'chart');
  assert.equal(inferCardType({ values: [1, 2] }), 'chart');
  assert.equal(inferCardType({ columns: ['a'], rows: [[1]] }), 'table');
  assert.equal(inferCardType({ items: [{ label: 'Signups', value: '12' }] }), 'stats');
  assert.equal(inferCardType({ items: [{ text: 'Build', state: 'done' }] }), 'steps');
  assert.equal(inferCardType({ items: [{ title: 'Docs', url: 'https://example.com' }] }), 'list');
  assert.equal(inferCardType({ items: ['Yes', 'No'] }), 'choices');
  assert.equal(inferCardType({ items: [{ label: 'Go', say: 'Go ahead' }] }), 'choices');
  assert.equal(inferCardType({ name: 'just data', count: 3 }), '');
  assert.equal(normalizeCard({ choices: ['Go', 'Cancel'] }).items[1].label, 'Cancel');
  assert.equal(normalizeCard({ type: 'hologram', choices: ['Go'] }), null, 'an explicit unknown type is not guessed past');
  assert.equal(normalizeCard({ type: 'line', values: [1, 2, 3] }).kind, 'line', 'type "line" is a line chart');
  assert.equal(normalizeCard({ type: 'kpi', items: [{ label: 'A', value: 1 }] }).type, 'stats');
});

test('3) choices may be {label, say}: the label shows, say is what gets sent', () => {
  const card = normalizeCard({ type: 'choices', items: [
    { label: 'Go', say: 'Go ahead on my dev account' },
    { text: 'Cancel' },
    { label: 'Use Sam’s', say: '' },
  ] });
  assert.deepEqual(card.items, [
    { label: 'Go', say: 'Go ahead on my dev account' },
    { label: 'Cancel', say: 'Cancel' },
    { label: 'Use Sam’s', say: 'Use Sam’s' },
  ]);
  assert.equal(cardPlainText(card), 'Options: Go / Cancel / Use Sam’s');
});

test('4) a bare card object in its own paragraph becomes a card; other JSON stays as it was', () => {
  const reply = 'Here is the week.\n\n{"type":"stats","items":[{"label":"Signups","value":"128"}]}\n\nWant more?';
  assert.deepEqual(cardSegments(reply).map((s) => s.kind), ['text', 'card', 'text']);
  const unquoted = 'Pick one:\n\n{choices:["Go","Cancel"]}';
  assert.equal(extractCards(unquoted)[0].type, 'choices');
  const jsonFence = 'Here:\n```json\n{"labels":["a","b"],"series":[{"values":[1,2]}]}\n```';
  assert.equal(extractCards(jsonFence)[0].type, 'chart');
  // Not card-shaped, or not only an object: untouched.
  assert.deepEqual(cardSegments('Config:\n\n{"name":"demo","port":8080}').map((s) => s.kind), ['text']);
  assert.deepEqual(cardSegments('```json\n{"name":"demo"}\n```').map((s) => s.kind), ['code']);
  assert.deepEqual(cardSegments('Use {type: x} in the template').map((s) => s.kind), ['text']);
  assert.deepEqual(cardSegments('{"type":"stats","items":[{"label":"A","value":1}]} and more text').map((s) => s.kind), ['text']);
  assert.deepEqual(cardSegments('{broken json, items: [}').map((s) => s.kind), ['text']);
  assert.equal(extractCards(reply).length, 1);
  assert.equal(extractCards('No cards {here}').length, 0);
  assert.equal(stripCardFences(reply), 'Here is the week.\n\nWant more?');
  assert.equal(replyPlainText(unquoted), 'Pick one:\n\nOptions: Go / Cancel');
});

test('5) while streaming, an open bare card object shows a skeleton instead of raw JSON', () => {
  const text = 'Pulling it up.\n\n{"type":"chart","labels":["Mon","Tu';
  assert.deepEqual(openBareObject(text), { index: 'Pulling it up.\n\n'.length, kind: 'card' });
  assert.deepEqual(cardSegments(text, { streaming: true }).map((s) => s.kind), ['text', 'pending']);
  assert.equal(cardSegments(text, { streaming: true })[1].state, 'card');
  assert.equal(openBareObject('One sec.\n\n{choices:["Go",').kind, 'card');
  assert.equal(openBareObject('One sec.\n\n{"items": [').kind, 'card');
  assert.equal(openBareObject('One sec.\n\n{type').kind, 'maybe', 'too early to tell: hidden, not flashed');
  assert.equal(openBareObject('One sec.\n\n{').kind, 'maybe');
  assert.equal(openBareObject('One sec.\n\n{"name": "demo", "port'), null, 'not card-shaped: shown as text');
  assert.equal(openBareObject('Done.\n\n{"type":"list","items":["a"]}'), null, 'balanced is no longer open');
  assert.equal(openBareObject('```js\n{"type":"x"'), null, 'inside an open code fence');
  // Not streaming: the half object stays text, exactly as today.
  assert.deepEqual(cardSegments(text).map((s) => s.kind), ['text']);
});

test('the primary shape from the prompt rule parses as written', () => {
  const reply = 'Here you go.\n\n```card\n{"type":"chart","title":"Signups this week","kind":"line","labels":["Mon","Tue","Wed"],"series":[{"name":"Signups","values":[3,5,4]}]}\n```';
  const [card] = extractCards(reply);
  assert.equal(card.type, 'chart');
  assert.equal(card.kind, 'line');
  assert.equal(card.title, 'Signups this week');
  assert.deepEqual(card.labels, ['Mon', 'Tue', 'Wed']);
  assert.deepEqual(card.series, [{ name: 'Signups', values: [3, 5, 4] }]);
});

// ── Review fixes ────────────────────────────────────────────────────────

import {
  URL_MAX, cardCacheStats, streamingSegments, toNumber,
} from '../src/cards.js';

test('links are capped at 2000 characters, and control characters are refused', () => {
  const base = 'https://example.com/';
  const exact = base + 'x'.repeat(URL_MAX - base.length);
  assert.equal(URL_MAX, 2000);
  assert.equal(safeUrl(exact), exact);
  assert.equal(safeUrl(`${exact}y`), '');
  assert.equal(safeUrl('https://example.com/\u0007bell'), '');
  assert.equal(safeUrl('https://example.com/tab\there'), '');
});

test('model text never reaches Object.prototype through a lookup table', () => {
  for (const key of ['constructor', '__proto__', 'toString', 'hasOwnProperty', 'valueOf']) {
    assert.equal(normalizeCard({ type: key, items: ['a'] }), null, `type ${key}`);
    const steps = normalizeCard({ type: 'steps', items: [{ text: 'x', state: key }] });
    assert.equal(steps.items[0].state, 'todo', `state ${key}`);
  }
  assert.equal(repairJsonish('{a: constructor, b: toString}'), '{"a": constructor, "b": toString}', 'bare words stay words');
  assert.equal(parseLenientJson('{a: constructor}'), null);
  assert.equal(cardPlainText({ type: 'steps', title: '', items: [{ text: 'x', state: 'toString' }] }), '[ ] x');
});

test('one number parser: exponents, thousands, decimal commas, scales, and nothing absurd', () => {
  const cases = [
    ['1e5', 100000], ['2.5e3', 2500], ['-1.5E2', -150],
    ['1,240', 1240], ['1,240,000', 1240000], ['1,5', 1.5], ['-3,5', -3.5],
    ['1.234,5', 1234.5], ['1,234.5', 1234.5], ['1.234.567', 1234567],
    ['$12k', 12000], ['3.2M', 3200000], ['−8 ms', -8], ['12%', 12], ['€ 1 240', 1240],
    [42, 42], [1e15, 1e15],
  ];
  for (const [input, expected] of cases) assert.equal(toNumber(input), expected, String(input));
  for (const bad of ['1.2.3', '1,2,3', '1,23,4', '12:30', 'abc', '', '1e400', '2e15', '1e5e5', 1.79e308, -1.79e308, Infinity, NaN, null, {}, '5 apples and 6']) {
    assert.equal(toNumber(bad), null, String(bad));
  }
});

test('chart values beyond ±1e15 are dropped, and the domain is always finite', () => {
  const card = normalizeCard({ type: 'chart', labels: ['a', 'b', 'c'], series: [{ values: [1.79e308, '5', '1e400'] }] });
  assert.deepEqual(card.series[0].values, [null, 5, null]);
  assert.equal(normalizeCard({ type: 'chart', series: [{ values: [1.79e308, -1.79e308] }] }), null);
  for (const values of [[NaN, Infinity], [1e15, -1e15], [5e-324, 1e-300], []]) {
    const d = chartDomain([{ values }], 'line');
    assert.ok(Number.isFinite(d.lo) && Number.isFinite(d.hi) && d.hi > d.lo, JSON.stringify(values));
  }
  assert.equal(parseNumberish('9999999999999999'), null, 'beyond 1e15 is not a stat to count up to');
});

test('a table never claims "+Infinity more"', () => {
  for (const more of [Infinity, '1e400', -5, 'lots', 1e12]) {
    const card = normalizeCard({ type: 'table', columns: ['a'], rows: [[1]], more });
    assert.equal(card.more, undefined, String(more));
    assert.doesNotMatch(cardPlainText(card), /Infinity|NaN/);
  }
  assert.equal(normalizeCard({ type: 'table', columns: ['a'], rows: [[1]], more: '12' }).more, 12);
});

test('an oversized card source is refused before it takes a cache slot', () => {
  const before = cardCacheStats().parseCache;
  const huge = `{"type":"list","items":["${'x'.repeat(CARD_CAPS.source)}"]}`;
  assert.equal(parseCardSource(huge), null);
  assert.equal(parseCardSource(huge), null);
  assert.equal(cardCacheStats().parseCache, before);
});

test('streaming rescans only when new text could move a card boundary, and agrees with a full scan', () => {
  const steps = [
    'Pulling the numbers',
    ' from the shop.',
    '\n\n```card\n{"type":"stats","items":[{"label":"Signups","value":"128"}',
    ']}\n```',
    '\n\nMore words after the card',
    ' and still more words',
    '\n\n{"type":"list","items":["a"',
    ' ',
    ']}',
    '\n\nDone',
  ];
  let text = '';
  for (const piece of steps) {
    text += piece;
    const before = cardCacheStats().scans;
    const segs = streamingSegments(text);
    const rescanned = cardCacheStats().scans - before;
    const full = cardSegments(text, { streaming: true });
    assert.deepEqual(segs, full, `disagrees after ${JSON.stringify(piece)}`);
    if (!/[`{}]/.test(piece)) assert.equal(rescanned, 0, `rescanned for ${JSON.stringify(piece)}`);
  }
  // A fence too new to name itself is always rescanned: the next letter decides.
  streamingSegments('Hi\n\n```ca');
  const before = cardCacheStats().scans;
  assert.deepEqual(streamingSegments('Hi\n\n```cat'), cardSegments('Hi\n\n```cat', { streaming: true }));
  assert.ok(cardCacheStats().scans > before);
  // A different stream is a full scan, not a reuse of the other one.
  assert.deepEqual(streamingSegments('Other {"type"'), cardSegments('Other {"type"', { streaming: true }));
});

// ── drawableTable ───────────────────────────────────────────────────────

test('drawableTable: a built table comes back as it is; a raw one is built once, square, with numeric', () => {
  const built = normalizeCard({ type: 'table', columns: ['Name', 'MRR'], rows: [['Acme', '$1,200']] });
  assert.equal(drawableTable(built), built);
  const raw = { type: 'table', title: 'Raw', columns: ['Name', 'MRR'], rows: [['Acme', 1200, 'extra'], ['Globex'], 'not a row', null] };
  const t = drawableTable(raw);
  assert.equal(drawableTable(raw), t, 'the same raw table gives the same built one (no re-render)');
  assert.equal(t.title, 'Raw');
  assert.deepEqual(t.columns, ['Name', 'MRR']);
  assert.deepEqual(t.rows, [['Acme', '1200'], ['Globex', '']]);
  assert.deepEqual(t.numeric, [false, true]);
  assert.equal(drawableTable(t), t);
  assert.equal(cardPlainText(raw), 'Raw\nName | MRR\nAcme | 1200\nGlobex | ');
  // Nothing to draw: an empty table, not a throw.
  assert.deepEqual(drawableTable({ type: 'table' }), { type: 'table', columns: [], rows: [], numeric: [] });
  const list = { type: 'list', items: [] };
  assert.equal(drawableTable(list), list, 'only tables are touched');
});
