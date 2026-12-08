// One list of action names for both sides (src/app/actions.json). This test
// checks the list against what the window's source really sends; the core's
// dispatcher (core/app_state.py ACTIONS and GETS) must hold the same names.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { ACTIONS, GETS, VIEW_IDS, isAction, isGet } from '../src/app/actions.js';
import { VIEWS, viewForKey } from '../src/app/nav.js';
import { createAppSocket } from '../src/app/socket.js';
import { createStore } from '../src/app/store.js';

const APP = fileURLToPath(new URL('../src/app/', import.meta.url));

async function sources(dir = APP) {
  const out = [];
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    // The fixtures are a stand-in core: they answer actions, they do not send them.
    if (entry.isDirectory()) { if (entry.name !== 'fixtures') out.push(...await sources(path)); continue; }
    if (/\.(js|jsx)$/.test(entry.name)) out.push([path.slice(APP.length), await readFile(path, 'utf8')]);
  }
  return out;
}

// Every way the source names an action: act.run('x'…), socket.appDo('x'…), doWithUndo('x'…), a palette command's
// {action: 'x'}, and a choice between two names (run(row.paused ? 'a' : 'b'…)).
const CALL = /\b(?:run|appDo|doWithUndo)\(\s*'([a-z0-9_]+)'/g;
const EITHER = /\b(?:run|appDo|doWithUndo)\(\s*[^'"(),]+\?\s*'([a-z0-9_]+)'\s*:\s*'([a-z0-9_]+)'/g;
const FIELD = /\baction:\s*'([a-z0-9_]+)'/g;
const UNDOABLE = /\bdoWithUndo\(\s*'([a-z0-9_]+)'/g;
const GET = /\b(?:useItem|appGet)\(\s*'([a-z0-9_]+)'/g;

async function used() {
  const actions = new Map();
  const gets = new Map();
  const note = (map, name, file) => map.set(name, [...(map.get(name) || []), file]);
  for (const [file, text] of await sources()) {
    for (const m of text.matchAll(CALL)) note(actions, m[1], file);
    for (const m of text.matchAll(EITHER)) { note(actions, m[1], file); note(actions, m[2], file); }
    for (const m of text.matchAll(FIELD)) note(actions, m[1], file);
    // An answer's `undo` ("end_task:t42") is sent back as `undo_<action>` (ui.jsx doWithUndo).
    for (const m of text.matchAll(UNDOABLE)) note(actions, `undo_${m[1]}`, file);
    for (const m of text.matchAll(GET)) note(gets, m[1], file);
  }
  return { actions, gets };
}

test('every action the source sends is in actions.json, and nothing listed is unused', async () => {
  const { actions } = await used();
  const sent = [...actions.keys()].sort();
  const unknown = sent.filter(a => !ACTIONS.includes(a)).map(a => `${a} (${actions.get(a)[0]})`);
  assert.deepEqual(unknown, [], 'the source sends an action that is not in actions.json');
  assert.deepEqual(ACTIONS.filter(a => !actions.has(a)), [], 'actions.json lists an action nothing sends');
  assert.deepEqual([...ACTIONS], [...ACTIONS].sort(), 'actions.json is kept sorted');
  assert.ok(sent.length >= 14, `only ${sent.length} action names were found: the scan lost its pattern`);
});

test('every app_get kind the source asks for is in actions.json', async () => {
  const { gets } = await used();
  assert.deepEqual([...gets.keys()].sort(), [...GETS]);
  assert.ok(isGet('memory_file') && !isGet('spaceship'));
});

test('the views in actions.json are the rail\'s, in the rail\'s order, each on its own key', () => {
  assert.deepEqual([...VIEW_IDS], VIEWS.map(v => v.id));
  assert.deepEqual([...VIEW_IDS], ['today', 'chat', 'life', 'memory', 'settings']);
  assert.deepEqual(['1', 'j', 'J', '2', '3', '4'].map(k => viewForKey(k)?.id), ['today', 'chat', 'chat', 'life', 'memory', 'settings']);
  assert.equal(viewForKey('9'), undefined);
  assert.equal(new Set(VIEWS.map(v => String(v.key))).size, VIEWS.length);
});

test('the target of an action travels as `target`, never as the frame\'s id', async () => {
  for (const [file, text] of await sources()) {
    for (const m of text.matchAll(/\b(?:run|appDo|doWithUndo)\(\s*[^)]*?\{([^}]*)\}/g)) {
      assert.doesNotMatch(m[1], /(^|[,{\s])id\s*:/, `${file} passes \`id\` to an action: say \`target\``);
    }
  }
  // A caller that still says `id` means the target: the socket moves it, the request id stays the frame's own.
  const sent = [];
  const sock = createAppSocket({ send: f => { sent.push(f); return true; } }, createStore({ data: null }), { stage: false, setTimeout: () => 0, clearTimeout: () => {} });
  sock.appDo('approve', { id: 'appr:act_c57', scope: 'once' });
  sock.appDo('today3_done', { target: 3 });
  assert.match(sent[0].id, /^req-/);
  assert.deepEqual([sent[0].target, sent[0].scope, sent[1].target], ['appr:act_c57', 'once', 3]);
});

test('a name that is not in the list is not sent at all', async () => {
  const sent = [];
  const sock = createAppSocket({ send: f => { sent.push(f); return true; } }, createStore({ data: null }), { stage: false, setTimeout: () => 0, clearTimeout: () => {} });
  assert.deepEqual(await sock.appDo('launch_rocket', { target: 'x' }), { ok: false, message: 'Personal Agent has no action called "launch_rocket".', undo: '' });
  assert.deepEqual(await sock.appGet('spaceship', 'x'), { ok: false, data: null, message: 'Personal Agent has nothing called "spaceship" to open.' });
  assert.deepEqual(sent, []);
  assert.ok(isAction('undo_end_task') && !isAction('launch_rocket'));
});

test('the actions the core removed are gone from the list', () => {
  for (const gone of ['send_batch', 'plan_done', 'automation_add', 'deadline_done', 'money_add', 'person_answer', 'edit_draft']) {
    assert.equal(isAction(gone), false, gone);
  }
  assert.ok(isAction('answer') && isAction('today3_done'));
});
