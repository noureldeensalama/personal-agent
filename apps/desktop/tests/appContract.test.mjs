// The window's half of the app document: each test reads the fixture document (built in the shape
// core/app_state.py `build` sends) or the exact frames the core sends, and pins what this side makes of them.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

import { parseQuiet, parseClock } from '../src/app/settingsLogic.js';
import { speedRange, voiceRows } from '../src/app/voiceLogic.js';
import { createAppSocket } from '../src/app/socket.js';
import { createStore } from '../src/app/store.js';
import { assistantName, setAssistantName, DEFAULT_NAME } from '../src/app/assistant.js';
import { INITIAL, reduce, directorAction, stageAction, panelKey } from '../src/app/stage/scenes.js';
import { sceneStore, stageDo, stageLeft, direct, restoreStage, setStageTeller } from '../src/app/stage/bus.js';
import { fixtureState } from '../src/app/fixtures/state.js';

const NOW = 1794571200;
const sample = fixtureState(NOW);

function harness() {
  const sent = [];
  const store = createStore({ link: 'loading', error: '', data: null });
  const sock = createAppSocket({ send: f => { sent.push(f); return true; } }, store, { stage: false, setTimeout: () => 0, clearTimeout: () => {} });
  return { sent, store, sock };
}

/* ---- 1. the document's keys ------------------------------------------------------------------------------------- */

test('the document carries the core\'s keys and no section the core dropped', () => {
  assert.deepEqual(Object.keys(sample).sort(), ['at', 'cards', 'health', 'last_seen', 'life', 'memory', 'stage', 'strip', 'today']);
  assert.deepEqual(Object.keys(sample.today), ['date', 'next', 'events', 'reminders', 'today3']);
  assert.deepEqual(Object.keys(sample.strip), ['live', 'needs_you', 'away']);
  for (const key of ['days', 'week', 'patterns', 'features', 'wins', 'ideas', 'today']) assert.ok(key in sample.life, key);
  assert.deepEqual(Object.keys(sample.life.today), ['date', 'sleep', 'wins']);
  assert.deepEqual(sample.stage, { scene: 'calm', items: [] });
});

test('health.voice and health.settings.options are always there, with the core\'s value types', () => {
  assert.deepEqual(Object.keys(sample.health.voice), ['language', 'silence_s']);
  assert.deepEqual(Object.keys(sample.health.settings.options), ['autonomy', 'mic_mode', 'voice', 'voice_speed', 'voice_expressiveness', 'voice_pause', 'accent']);
  const s = sample.health.settings;
  assert.equal(typeof s.agent_name, 'string');
  assert.ok(Array.isArray(s.quiet_hours) && s.quiet_hours.length === 2 && s.quiet_hours.every(Number.isInteger));
  assert.ok(s.digest_times.length === 3 && s.digest_times.every(t => /^\d\d:\d\d$/.test(t)));
  assert.deepEqual(Object.keys(sample.health.failures), ['window_s', 'healed', 'needs_you', 'by_area', 'open']);
});

test('the voice by ear: the core sends each voice with its own sound, and the window reads exactly that', async () => {
  const s = sample.health.settings;
  assert.equal(typeof s.voice_speed, 'number');
  assert.ok(s.options.voice_expressiveness.includes(s.voice_expressiveness) && s.options.voice_pause.includes(s.voice_pause));
  assert.deepEqual(Object.keys(s.voices[0]), ['id', 'label', 'accent', 'gender', 'quality', 'recommended', 'current', 'profile']);
  assert.deepEqual(Object.keys(s.voices[0].profile), ['speed', 'expressiveness', 'pause', 'volume']);
  assert.deepEqual(speedRange(s.options), { min: 0.8, max: 1.2, step: 0.05 });
  assert.deepEqual(voiceRows(s).map(r => [r.id, r.current]), s.voices.map(r => [r.id, r.id === s.voice]));
  const view = await readFile(new URL('../src/app/views/Settings.jsx', import.meta.url), 'utf8');
  // Play and "Use this voice" name the voice as the target; the three sound settings go as setting_set keys.
  assert.match(view, /act\.run\('voice_try', \{ target: row\.id \}\)/);
  assert.match(view, /act\.run\('voice_set', \{ target: row\.id \}\)/);
  assert.match(view, /hear\.run\('voice_try', \{ target: s\.voice \}\)/);
  for (const key of ['voice_speed', 'voice_expressiveness', 'voice_pause']) assert.match(view, new RegExp(`keep\\('${key}'`));
  assert.match(view, /act\.run\('setting_set', \{ key, value \}\)/);
});

test('setting_set sends what the core validates: two whole hours, one "HH:MM", a boolean, a name', async () => {
  assert.deepEqual(parseQuiet('23 to 7'), [23, 7]);
  assert.deepEqual(parseQuiet('11pm to 8am'), [23, 8]);
  assert.equal(parseQuiet('late'), null);
  assert.equal(parseClock('4.30pm'), '16:30');
  assert.equal(parseClock('15'), '15:00');
  const view = await readFile(new URL('../src/app/views/Settings.jsx', import.meta.url), 'utf8');
  assert.match(view, /id="quiet_hours"[^>]*toValue=\{parseQuiet\}/);
  assert.match(view, /id="digest_times"[\s\S]{0,400}toValue=\{text => parseClock\(text\) \|\| null/, 'the afternoon digest goes as one time, not as the list');
  assert.match(view, /<Typed id="agent_name"/, 'the agent\'s name is a setting the user types');
  assert.doesNotMatch(view, /voice_fast/, 'the core has no fast-voice setting');
  assert.match(view, /act\.run\('setting_set', \{ key: id, value: v \}\)/, 'a toggle sends true or false itself');
  assert.doesNotMatch(view, /withAfternoon/);
});

/* ---- 2. the agent's name --------------------------------------------------------------------------------------- */

test('the agent\'s name comes from the authed frame and from health.settings.agent_name', () => {
  const { store, sock } = harness();
  try {
    assert.equal(assistantName(), DEFAULT_NAME);
    sock.onFrame({ role: 'app_state', data: { ...sample, health: { ...sample.health, settings: { ...sample.health.settings, agent_name: 'Juniper' } } } });
    assert.equal(assistantName(), 'Juniper');
    sock.onFrame({ role: 'app_delta', data: { strip: sample.strip } });
    assert.equal(assistantName(), 'Juniper', 'a delta without health leaves the name alone');
    sock.onFrame({ role: 'app_delta', data: { health: { ...sample.health, settings: { ...sample.health.settings, agent_name: '' } } } });
    assert.equal(assistantName(), DEFAULT_NAME, 'a blank name is the default');
    assert.ok(store.getState().data);
  } finally {
    setAssistantName('');
  }
});

/* ---- 3. the stage ------------------------------------------------------------------------------------------------ */

const VIEW_FRAME = { role: 'app_show', what: 'view', id: 'life', title: 'Life', data: sample.life, card: null, ttl: 0, focus: false, turn: '' };

test('an app_show frame becomes a panel the agent owns; STATE.stage restores the same panel', () => {
  const action = directorAction(VIEW_FRAME, 1000);
  assert.deepEqual(action.panel, { kind: 'view', id: 'life', title: '', by: 'agent' });
  const task = directorAction({ role: 'app_show', what: 'task', id: 't42', title: 'Tidy the Downloads folder', data: { id: 't42', goal: 'Tidy the Downloads folder' }, card: null, ttl: 0, focus: true, turn: 't1' }, 1000);
  assert.deepEqual([task.panel.title, task.panel.data.goal, task.panel.by], ['Tidy the Downloads folder', 'Tidy the Downloads folder', 'agent']);
  // A kind of thing the core no longer shows is not drawn.
  assert.equal(directorAction({ role: 'app_show', what: 'person', id: 'sam', title: 'Sam', data: {}, card: null, ttl: 0 }, 1000), null);
  // The same things as the core keeps them in STATE.stage: {what, id, title, sub, since, on, card}.
  const stage = { scene: 'show', items: [
    { what: 'view', id: 'life', title: 'Life', sub: '', since: NOW, on: 'app', card: null },
    { what: 'task', id: 't42', title: 'Tidy the Downloads folder', sub: '', since: NOW, on: 'app', card: null },
    { what: 'text', id: 'text', title: 'Two meetings moved', sub: 'The review is at 15:00', since: NOW, on: 'app', card: null },
    { what: 'view', id: 'memory', title: 'Memory', sub: '', since: NOW, on: 'notch', card: null },
  ] };
  const s = reduce(INITIAL, stageAction(stage));
  assert.deepEqual(s.panels.map(panelKey), ['task:t42', 'view:life'], 'newest first; what is on the core\'s overlay only is not drawn');
  assert.ok(s.panels.every(p => p.by === 'agent'));
  assert.deepEqual([s.text.line, s.text.sub], ['Two meetings moved', 'The review is at 15:00']);
  assert.deepEqual(reduce(s, stageAction({ scene: 'calm', items: [] })).panels, []);
});

test('a view shown by the core arrives with its part of STATE, which the store takes', () => {
  const { store, sock } = harness();
  sock.onFrame({ role: 'app_state', data: sample });
  const fresh = { ...sample.life, ideas: [] };
  sock.onFrame({ ...VIEW_FRAME, data: fresh });
  assert.equal(store.getState().data.life, fresh);
  sock.onFrame({ role: 'app_show', what: 'view', id: 'settings', title: 'Settings', data: { ...sample.health, notes: ['x'] }, card: null, ttl: 0, focus: false, turn: '' });
  assert.deepEqual(store.getState().data.health.notes, ['x'], 'settings carries health');
});

test('closing what the agent put up tells the core, once per thing; the user\'s own panels and the core\'s frames do not', () => {
  const told = [];
  setStageTeller((what, id) => told.push([what, id]));
  try {
    sceneStore.replace(INITIAL);
    direct(VIEW_FRAME, 1000);
    direct({ role: 'app_show', what: 'task', id: 't42', title: 'Tidy', data: {}, card: null, ttl: 0 }, 1000);
    direct({ role: 'app_show', what: 'text', id: 'text', data: { line: 'Hello.', sub: '' }, ttl: 0 }, 1000);
    stageDo({ type: 'show', panel: { kind: 'view', id: 'memory' } }); // the user's own
    assert.deepEqual(told, [], 'showing things tells nobody');
    stageDo({ type: 'close', key: 'view:memory' });
    assert.deepEqual(told, [], 'the user\'s own panel is their own business');
    stageDo({ type: 'close', key: 'view:life' });
    assert.deepEqual(told, [['view', 'life']]);
    // The core's own clear and calm are applied, never echoed.
    direct({ role: 'app_clear', what: 'task', id: 't42' }, 1000);
    assert.deepEqual(told, [['view', 'life']]);
    direct({ role: 'app_show', what: 'task', id: 't42', title: 'Tidy', data: {}, card: null, ttl: 0 }, 1000);
    stageDo({ type: 'calm' }); // "That's all": the task and the headline both leave
    assert.deepEqual(told.slice(1), [['task', 't42'], ['text', 'text']]);
    restoreStage({ scene: 'show', items: [{ what: 'view', id: 'today', title: 'Today', sub: '', since: 1, on: 'app', card: null }] });
    restoreStage({ scene: 'calm', items: [] });
    direct({ role: 'app_scene', scene: 'calm' }, 1000);
    assert.equal(told.length, 3, 'a restore and the core\'s calm tell nobody');
    stageDo({ type: 'esc' });
    assert.equal(told.length, 3, 'nothing was left to close');
  } finally {
    setStageTeller(null);
    sceneStore.replace(INITIAL);
  }
  const before = reduce(reduce(INITIAL, directorAction(VIEW_FRAME, 1)), { type: 'show', panel: { kind: 'view', id: 'memory' } });
  assert.deepEqual(stageLeft(before, reduce(before, { type: 'esc' })), [['view', 'life']]);
});

test('the clear the window sends says it is the window\'s, so the core sends nothing back', () => {
  const { sent, sock } = harness();
  sock.clearStage('view', 'life');
  sock.clearStage();
  assert.deepEqual(sent, [{ cmd: 'app_clear', window: 'app', what: 'view', id: 'life' }, { cmd: 'app_clear', window: 'app' }]);
});

test('app_reply: text is the whole reply so far, and its turn is the ask\'s app_done.turn', async () => {
  const { sent, store, sock } = harness();
  const asked = sock.appDo('ask', { text: 'what is next?' });
  sock.onFrame({ role: 'app_done', id: sent[0].id, ok: true, message: 'Sent.', turn: 'app-abc123' });
  const { turn } = await asked;
  assert.equal(turn, 'app-abc123');
  sock.onFrame({ role: 'app_reply', turn: 'app-abc123', text: 'Your day ', final: false, origin: 'app' });
  sock.onFrame({ role: 'app_reply', turn: 'app-abc123', text: 'Your day is on screen.', final: true, origin: 'app' });
  const reply = store.getState().reply;
  assert.deepEqual([reply.turn, reply.text, reply.final, reply.origin], [turn, 'Your day is on screen.', true, 'app'], 'the last frame replaces, it is not appended');
});
