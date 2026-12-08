// Recall pulses: the core's `memory_used` frame reaches the Brain through the
// window's socket as node ids (the `memory_graph` node ids).
import test from 'node:test';
import assert from 'node:assert/strict';

import { createStore } from '../src/app/store.js';
import { createAppSocket } from '../src/app/socket.js';
import { recallStore, recallIds, noteRecall } from '../src/app/recall.js';

function socket() {
  const transport = { send() { return true; }, onFrame() {}, onLink() {}, start() { return true; } };
  return createAppSocket(transport, createStore({ link: 'loading', error: '', data: null }), { stage: false, chat: false });
}

test('a memory_used frame from the socket becomes the node ids the agent just used', () => {
  const before = recallStore.getState().seq;
  socket().onFrame({ role: 'memory_used', turn: 't9', files: ['projects/acme-website', 'me', 'lessons'], people: ['alex'] });
  const got = recallStore.getState();
  assert.equal(got.seq, before + 1);
  assert.equal(got.turn, 't9');
  assert.deepEqual(got.ids, ['f:projects/acme-website', 'me', 'f:lessons', 'p:alex']);
});

test('a frame that names nothing usable is ignored; odd entries are dropped, repeats once', () => {
  assert.deepEqual(recallIds({ files: 'projects/acme-website', people: null }), []);
  assert.deepEqual(recallIds({ files: ['', 7, 'a/b', 'a/b', '../x'], people: ['ok', { slug: 'x' }, ''] }), ['f:a/b', 'p:ok']);
  const before = recallStore.getState().seq;
  assert.equal(noteRecall({ role: 'memory_used', files: [], people: [] }), false);
  socket().onFrame({ role: 'memory_used' });
  assert.equal(recallStore.getState().seq, before, 'an empty frame was passed on');
});
