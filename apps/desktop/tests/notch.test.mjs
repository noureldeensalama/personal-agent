// The notch (src/notch/): what the always-on-top pill shows for a given app document, reply and link, how big
// it and its window are, and its own small line to the core. Driven by the synthetic fixture document and
// hand-made rows; no socket, no clock.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

import {
  REST, REST_MAX_W, REPLY_W, REPLY_CHARS, CARD_W, CARD, FRAME, REPLY_HOLD_MS, REPLY_STALE_MS, NOTE_MS, EXPIRED_GRACE_S,
  initialModel, reduce, wantsState, withLink, latestLine, clockLeft, approvalsOf, cardLines, cardSize, restSize,
  replyPhase, notchView, windowSize, resizePlan,
} from '../src/notch/notchLogic.js';
import { createNotchClient, WINDOW } from '../src/notch/client.js';
import { fixtureState } from '../src/app/fixtures/state.js';
import { emptyState } from '../src/app/fixtures/variants.js';

const NOW_S = 1794571200;
const NOW = NOW_S * 1000;
const NAME = 'Personal Agent';
const doc = fixtureState(NOW_S);
const calm = { ...doc, strip: { ...doc.strip, live: [], needs_you: [] } };
const live = data => ({ ...initialModel(), data, link: 'live' });
const view = (data, { model = {}, ...rest } = {}) => notchView({ model: { ...live(data), ...model }, name: NAME, nowMs: NOW, ...rest });

/* ---- the model ------------------------------------------------------------------------------------------- */

test('app_state sets the document, app_delta replaces only the keys it carries, and a no-op delta changes nothing', () => {
  let m = reduce(initialModel(), { role: 'app_state', data: doc }, NOW);
  assert.equal(m.data, doc);
  assert.equal(m.link, 'live');
  const strip = { live: [], needs_you: [], away: [] };
  const next = reduce(m, { role: 'app_delta', data: { strip } }, NOW);
  assert.equal(next.data.strip, strip);
  assert.equal(next.data.today, doc.today, 'a key the delta did not carry keeps its identity');
  assert.equal(reduce(next, { role: 'app_delta', data: { strip } }, NOW), next);
  assert.equal(reduce(m, { role: 'something_else' }, NOW), m);
  assert.equal(reduce(m, null, NOW), m);
});

test('a delta before any document asks for the whole one instead of patching nothing', () => {
  const m = initialModel();
  assert.equal(wantsState(m, { role: 'app_delta', data: { strip: {} } }), true);
  assert.equal(reduce(m, { role: 'app_delta', data: { strip: {} } }, NOW), m);
  assert.equal(wantsState(live(doc), { role: 'app_delta', data: {} }), false);
});

test('app_reply keeps the newest frame with when it came', () => {
  const m = reduce(live(doc), { role: 'app_reply', turn: 't1', text: 'Hello', final: false, origin: 'app' }, NOW);
  assert.deepEqual(m.reply, { turn: 't1', text: 'Hello', final: false, origin: 'app', at: NOW });
  assert.equal(reduce(m, { role: 'app_reply', turn: 't1' }, NOW), m, 'a frame without text is ignored');
});

test('the link going down and up', () => {
  const m = live(doc);
  assert.equal(withLink(m, true), m);
  assert.equal(withLink(m, false).link, 'offline');
  assert.equal(withLink(withLink(m, false), true).link, 'live');
});

/* ---- words ----------------------------------------------------------------------------------------------- */

test('the latest line of a reply: the last non-empty line, without Markdown marks, its tail when long', () => {
  assert.equal(latestLine('First line.\n\n**Second** line.\n'), 'Second line.');
  assert.equal(latestLine('- a list item'), 'a list item');
  assert.equal(latestLine('## Done'), 'Done');
  assert.equal(latestLine('Use `pa start` and _then_ wait'), 'Use pa start and then wait');
  assert.equal(latestLine('Saved to ~/Downloads/trip_photos as photo_list.txt'), 'Saved to ~/Downloads/trip_photos as photo_list.txt',
    'marks inside a path or a snake_case name stay');
  assert.equal(latestLine('2 * 3 = 6'), '2 * 3 = 6');
  assert.equal(latestLine(''), '');
  const long = 'This is a long reply line that keeps going and going, well past what the pill can hold in one line';
  const out = latestLine(long);
  assert.ok(out.startsWith('…'), out);
  assert.ok(out.length <= REPLY_CHARS, `${out.length}`);
  assert.ok(long.endsWith(out.slice(1)), 'it keeps the newest words');
  assert.ok(!out.slice(1).startsWith(' '));
});

test('time left reads as m:ss', () => {
  assert.equal(clockLeft(222), '3:42');
  assert.equal(clockLeft(5), '0:05');
  assert.equal(clockLeft(-3), '0:00');
});

/* ---- the approval ---------------------------------------------------------------------------------------- */

test('approvals: only approvals, not one answered here, and one long past its clock is let go', () => {
  assert.deepEqual(approvalsOf(doc, NOW_S).map(a => a.id), ['appr:a1']);
  assert.deepEqual(approvalsOf(doc, NOW_S, new Set(['appr:a1'])), []);
  const a = doc.strip.needs_you[0];
  const data = expires => ({ strip: { needs_you: [{ ...a, expires }] } });
  assert.equal(approvalsOf(data(NOW_S - EXPIRED_GRACE_S + 1), NOW_S).length, 1, 'just expired: still shown, as expired');
  assert.equal(approvalsOf(data(NOW_S - EXPIRED_GRACE_S - 1), NOW_S).length, 0);
  assert.equal(approvalsOf(data(0), NOW_S).length, 1, 'an untimed approval never lapses here');
});

test('the card grows with the title and the exact action, within its limits', () => {
  const base = { id: 'x', kind: 'approval', title: 'Short', risk: 'low' };
  const bare = CARD.head + CARD.titleLine + CARD.actionsGap + CARD.actions + CARD.padBottom;
  assert.deepEqual(cardSize(base), { w: CARD_W, h: bare });
  assert.equal(cardSize({ ...base, risk: 'high' }).h, bare + CARD.risk);
  assert.deepEqual(cardLines({ ...base, title: 'x'.repeat(400) }), { titleLines: CARD.titleMax, detailLines: 0 });
  assert.equal(cardLines({ ...base, detail: 'one\ntwo\nthree' }).detailLines, 3);
  assert.equal(cardLines({ ...base, detail: 'line\n'.repeat(40) }).detailLines, CARD.detailMax);
  assert.equal(cardLines({ ...base, detail: 'y'.repeat(100) }).detailLines, 3, 'a long line wraps');
  assert.equal(cardSize({ ...base, detail: 'one' }).h, bare + CARD.detailGap + CARD.detailPad + CARD.detailLine);
  // The fixture's approval: high risk, one line of title, the whole email (capped).
  const fx = cardSize(doc.strip.needs_you[0]);
  assert.ok(fx.h > bare && fx.h <= bare + CARD.risk + CARD.titleLine + CARD.detailGap + CARD.detailPad + CARD.detailMax * CARD.detailLine);
});

/* ---- what the pill shows --------------------------------------------------------------------------------- */

test('offline and starting come first: an answer could not reach the core anyway', () => {
  const off = notchView({ model: { ...live(doc), link: 'offline' }, name: NAME, nowMs: NOW });
  assert.deepEqual([off.mode, off.state, off.line, off.tone], ['rest', 'offline', 'Personal Agent is not connected', 'bad']);
  const starting = notchView({ model: initialModel(), name: NAME, nowMs: NOW });
  assert.deepEqual([starting.mode, starting.state, starting.line], ['rest', 'starting', 'Personal Agent is starting']);
  assert.deepEqual(starting.size, restSize(starting.line));
});

test('an approval opens the card, over live work, a question and a streaming reply', () => {
  const v = view(doc, { model: { reply: { text: 'Hi', final: false, at: NOW, turn: 't' } } });
  assert.equal(v.mode, 'approval');
  assert.equal(v.state, 'needs-you');
  assert.equal(v.approval.id, 'appr:a1');
  assert.equal(v.line, 'Personal Agent wants to');
  assert.equal(v.left, 240);
  assert.equal(v.expired, false);
  assert.deepEqual(v.size, cardSize(doc.strip.needs_you[0]));
});

test('two approvals: the first, with "1 of 2"; an expired one is shown as expired with no time left', () => {
  const a = doc.strip.needs_you[0];
  const two = { ...doc, strip: { ...doc.strip, needs_you: [a, { ...a, id: 'appr:a2' }] } };
  assert.equal(view(two).line, 'Personal Agent wants to · 1 of 2');
  const expired = { ...doc, strip: { ...doc.strip, needs_you: [{ ...a, expires: NOW_S - 2 }] } };
  const v = view(expired);
  assert.equal(v.expired, true);
  assert.equal(v.left, 0);
  const untimed = { ...doc, strip: { ...doc.strip, needs_you: [{ ...a, expires: 0 }] } };
  assert.equal(view(untimed).left, null);
});

test('after an answer: the card closes at once and says what happened; a failed answer stays on the card', () => {
  const ok = view(doc, { note: { ok: true, message: 'Allowed once.', at: NOW }, answered: new Set(['appr:a1']) });
  assert.deepEqual([ok.mode, ok.line, ok.tone], ['note', 'Allowed once.', 'ok']);
  assert.deepEqual(ok.size, restSize('Allowed once.'));
  const later = notchView({ model: live(calm), name: NAME, nowMs: NOW + NOTE_MS + 1, note: { ok: true, message: 'Allowed once.', at: NOW } });
  assert.equal(later.mode, 'rest', 'the note goes after a moment');
  const failed = view(doc, { note: { ok: false, message: 'Personal Agent is offline.', at: NOW } });
  assert.deepEqual([failed.mode, failed.line, failed.tone], ['approval', 'Personal Agent is offline.', 'bad']);
});

test('not set up: the agent needs a model before anything else it could say', () => {
  const v = view(emptyState(NOW_S));
  assert.deepEqual([v.mode, v.state, v.line], ['rest', 'setup', 'Personal Agent needs a model to start']);
});

test('a brain that is down reads as "cannot answer"', () => {
  const down = { ...calm, health: { ...calm.health, checks: [{ name: 'brain', ok: false, detail: 'No key' }] } };
  const v = view(down);
  assert.deepEqual([v.state, v.tone], ['error', 'bad']);
  assert.match(v.line, /cannot answer/);
});

test('a reply: its newest line while it streams, held a moment after it ends, then rest', () => {
  const streaming = { text: 'Looking at your calendar.\nYou have three meetings today', final: false, at: NOW, turn: 't' };
  const v = view(calm, { model: { reply: streaming } });
  assert.deepEqual([v.mode, v.state, v.line], ['reply', 'answering', 'You have three meetings today']);
  assert.deepEqual(v.size, { w: REPLY_W, h: REST.h });
  const done = { ...streaming, final: true };
  assert.equal(view(calm, { model: { reply: done } }).state, 'ready');
  assert.equal(replyPhase(done, NOW + REPLY_HOLD_MS + 1), '');
  assert.equal(replyPhase(streaming, NOW + REPLY_STALE_MS + 1), '', 'a stream that stopped without a final frame is over');
  const after = notchView({ model: { ...live(calm), reply: done }, name: NAME, nowMs: NOW + REPLY_HOLD_MS + 1 });
  assert.equal(after.mode, 'rest');
});

test('a question waiting is said on the pill, ahead of live work', () => {
  const q = doc.strip.needs_you[1];
  const one = { ...doc, strip: { ...doc.strip, needs_you: [q] } };
  assert.deepEqual([view(one).state, view(one).line], ['needs-you', 'Personal Agent has a question']);
  const two = { ...doc, strip: { ...doc.strip, needs_you: [q, { ...q, id: 'q:q8' }] } };
  assert.equal(view(two).line, 'Personal Agent has 2 questions');
});

test('working, thinking and ready, in presence.js words', () => {
  const working = { ...doc, strip: { ...doc.strip, needs_you: [] } };
  assert.deepEqual([view(working).state, view(working).line], ['working', 'Personal Agent is working on 2 things']);
  const turn = { id: 'turn:t9', kind: 'turn', title: 'What is next?', started: NOW_S - 2 };
  const thinking = { ...calm, strip: { ...calm.strip, live: [turn] } };
  assert.deepEqual([view(thinking).state, view(thinking).line], ['thinking', 'Personal Agent is thinking']);
  assert.deepEqual([view(calm).mode, view(calm).state, view(calm).line], ['rest', 'ready', 'Personal Agent is ready']);
  assert.equal(notchView({ model: live(calm), name: 'Juniper', nowMs: NOW }).line, 'Juniper is ready', 'the name is the user\'s');
});

test('the resting pill fits its line: 220 px for a short one, wider for a longer one, never past the maximum', () => {
  assert.deepEqual(restSize('Personal Agent is ready'), REST);
  const setup = restSize('Personal Agent needs a model to start');
  assert.ok(setup.w > REST.w && setup.w <= REST_MAX_W && setup.w % 20 === 0, `${setup.w}`);
  assert.equal(restSize('x'.repeat(200)).w, REST_MAX_W);
  assert.equal(restSize('').h, REST.h);
});

/* ---- the window ------------------------------------------------------------------------------------------ */

test('the window is the pill plus a small frame for its shadow', () => {
  assert.deepEqual(windowSize(REST), { w: REST.w + 2 * FRAME.side, h: REST.h + FRAME.top + FRAME.bottom });
});

test('the window grows before the pill and shrinks after it has settled', () => {
  const rest = windowSize(REST);
  const card = windowSize({ w: CARD_W, h: 200 });
  const reply = windowSize({ w: REPLY_W, h: REST.h });
  assert.deepEqual(resizePlan(null, rest), { now: rest, later: null }, 'first: at once');
  assert.deepEqual(resizePlan(rest, rest), { now: null, later: null }, 'no call when nothing changes');
  assert.deepEqual(resizePlan(rest, card), { now: card, later: null }, 'growing: at once');
  assert.deepEqual(resizePlan(card, rest), { now: null, later: rest }, 'shrinking: after the collapse');
  // Wider but shorter (card -> reply is narrower and shorter; reply -> a short wide card is both): the union first.
  const wideShort = { w: 500, h: 40 };
  const narrowTall = { w: 300, h: 200 };
  assert.deepEqual(resizePlan(narrowTall, wideShort), { now: { w: 500, h: 200 }, later: wideShort });
  assert.deepEqual(resizePlan(card, reply), { now: null, later: reply });
});

/* ---- the line to the core -------------------------------------------------------------------------------- */

function fakeTransport({ startsUp = true } = {}) {
  const sent = [];
  const t = { sent, frame: null, link: null, listener: null };
  Object.assign(t, {
    onFrame(cb) { t.frame = cb; },
    onLink(cb) { t.link = cb; },
    listen(fn) { t.listener = fn; return () => {}; },
    start() { return startsUp; },
    send(f) { sent.push(f); return true; },
  });
  return t;
}

test('the notch asks for the document as its own window, and never says the main window was seen', async () => {
  const t = fakeTransport();
  const timers = [];
  const client = createNotchClient(t, { setTimeout: (fn, ms) => { timers.push([fn, ms]); return timers.length; }, clearTimeout: () => {}, now: () => NOW });
  await client.start();
  assert.deepEqual(t.sent[0], { cmd: 'app_state', window: WINDOW });
  assert.equal(WINDOW, 'notch', 'an "app" socket would make the core think the main window is always open');
  t.frame({ role: 'app_state', data: doc });
  assert.equal(client.getModel().data, doc);
  t.link(false);
  assert.equal(client.getModel().link, 'offline');
  t.link(true);
  assert.deepEqual(t.sent.at(-1), { cmd: 'app_state', window: 'notch' }, 'a reconnect starts from the whole document');
  assert.ok(t.sent.every(f => f.cmd !== 'app_seen'));
});

test('a delta before the document asks for the document', async () => {
  const t = fakeTransport();
  const client = createNotchClient(t, { now: () => NOW });
  await client.start();
  t.sent.length = 0;
  t.frame({ role: 'app_delta', data: { strip: {} } });
  assert.deepEqual(t.sent, [{ cmd: 'app_state', window: 'notch' }]);
});

test('Allow once sends the same app_do the main window does, and resolves on app_done', async () => {
  const t = fakeTransport();
  const client = createNotchClient(t, { now: () => NOW, setTimeout: () => 0, clearTimeout: () => {} });
  await client.start();
  const answer = client.appDo('approve', { target: 'appr:a1', scope: 'once' });
  const frame = t.sent.at(-1);
  assert.equal(frame.cmd, 'app_do');
  assert.equal(frame.action, 'approve');
  assert.equal(frame.target, 'appr:a1');
  assert.equal(frame.scope, 'once');
  t.frame({ role: 'app_done', id: frame.id, ok: true, message: 'Allowed once.' });
  assert.deepEqual(await answer, { ok: true, message: 'Allowed once.' });
  assert.equal(client.pendingCount(), 0);
  assert.equal((await client.appDo('not_an_action', {})).ok, false, 'a name the core does not have is not sent');
});

test('an answer in flight when the link drops says so', async () => {
  const t = fakeTransport();
  const client = createNotchClient(t, { now: () => NOW, setTimeout: () => 0, clearTimeout: () => {} });
  await client.start();
  const answer = client.appDo('deny', { target: 'appr:a1', scope: 'once' });
  t.link(false);
  const res = await answer;
  assert.equal(res.ok, false);
  assert.match(res.message, /offline/);
});

test('a transport that is not up yet is called offline only after a while', async () => {
  const t = fakeTransport({ startsUp: false });
  const timers = [];
  const client = createNotchClient(t, { now: () => NOW, setTimeout: (fn, ms) => { timers.push([fn, ms]); return 1; } });
  await client.start();
  assert.equal(client.getModel().link, 'connecting');
  timers[0][0]();
  assert.equal(client.getModel().link, 'offline');
});

test('the authed frame names the agent', async () => {
  const { assistantName, setAssistantName } = await import('../src/app/assistant.js');
  const t = fakeTransport();
  const client = createNotchClient(t, { now: () => NOW });
  await client.start();
  t.listener({ role: 'system', content: 'authed', agent_name: 'Juniper' });
  assert.equal(assistantName(), 'Juniper');
  setAssistantName('');
});

/* ---- wiring: the page, the window, the build ------------------------------------------------------------- */

test('the notch page, its window and its build entry are wired', async () => {
  const read = rel => readFile(new URL(rel, import.meta.url), 'utf8');
  const page = await read('../src/notch/main.jsx');
  assert.match(page, /appDo\(action, \{ target: item\.id, scope: 'once' \}\)/);
  assert.match(page, /onAnswer\('approve', item\)/);
  assert.match(page, /onAnswer\('deny', item\)/);
  assert.match(page, /invoke\('show_main'\)/);
  assert.match(page, /invoke\('notch_resize', \{ width: box\.w, height: box\.h \}\)/);
  assert.doesNotMatch(page, /app\/socket\.js|stage\//, 'the notch stays lean: no main-window socket, no stage');
  const conf = JSON.parse(await read('../src-tauri/tauri.conf.json'));
  const notch = conf.app.windows.find(w => w.label === 'notch');
  assert.ok(notch, 'a notch window');
  assert.equal(notch.url, 'notch.html');
  for (const [k, v] of Object.entries({ decorations: false, transparent: true, alwaysOnTop: true, skipTaskbar: true, resizable: false, visible: false, focus: false, shadow: false })) {
    assert.equal(notch[k], v, k);
  }
  assert.notEqual(notch.focusable, false, 'the buttons must stay reachable from the keyboard');
  assert.equal(notch.width, windowSize(REST).w);
  assert.equal(notch.height, windowSize(REST).h);
  assert.equal(conf.app.macOSPrivateApi, true);
  assert.ok(conf.app.windows.find(w => w.label === 'main'), 'the main window is still there');
  const cargo = await read('../src-tauri/Cargo.toml');
  assert.match(cargo, /macos-private-api/);
  const cap = JSON.parse(await read('../src-tauri/capabilities/notch.json'));
  assert.deepEqual(cap.windows, ['notch']);
  const rust = await read('../src-tauri/src/main.rs');
  for (const cmd of ['notch_resize', 'show_main']) assert.match(rust, new RegExp(`fn ${cmd}\\(`), cmd);
  assert.match(await read('../vite.config.js'), /notch\.html/);
});
