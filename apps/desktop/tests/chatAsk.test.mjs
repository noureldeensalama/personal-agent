// An ask answered quickly: its app_reply names the ask's turn and may arrive before app_done. The Chat then
// shows the answer, and no "working" row, whichever came first.
import test from 'node:test';
import assert from 'node:assert/strict';

import { CHAT_INITIAL, reduceChat, chatRows } from '../src/app/chatLogic.js';
import { askView } from '../src/app/ask.js';

const T = 1794571200;

test('a quick answer that arrives before app_done is that ask\'s answer, with no working row', () => {
  const id = 'a1';
  let s = reduceChat(CHAT_INITIAL, { type: 'asked', id, text: 'remind me at 5 to call Sam', at: T });
  s = reduceChat(s, { type: 'reply', turn: 'app-abc', text: 'Done: I will remind you at 17:00 to call Sam.', final: true, origin: 'app', at: T });
  s = reduceChat(s, { type: 'ask-done', id, ok: true, message: 'Sent to Personal Agent.', turn: 'app-abc' });
  const rows = chatRows(s, [], T + 1);
  assert.equal(rows.filter(r => r.kind === 'working').length, 0, JSON.stringify(rows));
  assert.ok(rows.some(r => r.role === 'assistant' && r.text.startsWith('Done: I will remind you')));
});

test('askView reads the earlier reply as answered once the ask knows its turn', () => {
  const asked = { text: 'remind me at 5 to call Sam', state: 'sent', at: T, turn: 'app-abc' };
  const reply = { turn: 'app-abc', text: 'Done: I will remind you at 17:00 to call Sam.', final: true, origin: 'app', at: T };
  assert.equal(askView(asked, [{ kind: 'task', id: 'task:t1' }], reply).phase, 'answered');
});
