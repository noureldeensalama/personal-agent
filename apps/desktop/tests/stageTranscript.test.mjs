// The transcript under the orb (src/app/stage/transcript.js): a few short
// lines, never the whole reply.
import test from 'node:test';
import assert from 'node:assert/strict';

import { transcriptOf, leavingOf, sentences, tailOf, headOf, perLine, lingerMs } from '../src/app/stage/transcript.js';
import { INITIAL as VOICE, reduceVoice } from '../src/app/stage/voice.js';

const say = (...events) => events.reduce((s, ev) => reduceVoice(s, ev, 1000), VOICE);
const LONG = 'Three things moved this week. The Acme home page went to Sam on Tuesday and came back with two small changes. The dentist booking is still open: the clinic has a slot on Thursday at 10:00 and another on Friday afternoon. The garden notes are filed under projects, with the seed order still to place. I would book the dentist first, since the Thursday slot tends to go, and I can put the seed order on your list now.';

test('a reply is split in sentences, and "3.5" or "e.g" mid-word is not a break', () => {
  assert.deepEqual(sentences('It costs 3.5 dollars. Fine! Really? Yes.'), ['It costs 3.5 dollars.', 'Fine!', 'Really?', 'Yes.']);
  assert.deepEqual(sentences('One line\nanother line'), ['One line', 'another line']);
  assert.deepEqual(sentences('“Done.” Next.'), ['“Done.”', 'Next.']);
  assert.deepEqual(sentences(''), []);
});

test('heads and tails cut at a word, with an ellipsis where they cut', () => {
  assert.equal(tailOf('short', 20), 'short');
  assert.equal(headOf('short', 20), 'short');
  const t = tailOf('what do I owe people today and tomorrow', 20);
  assert.ok(t.startsWith('…') && t.length <= 21 && 'what do I owe people today and tomorrow'.endsWith(t.slice(1)), t);
  const h = headOf('what do I owe people today and tomorrow', 20);
  assert.ok(h.endsWith('…') && h.length <= 21, h);
});

test('while the user speaks the user’s line is the partial transcript, its newest words kept, in one line', () => {
  const s = say({ k: 'voice', v: 'listening' }, { k: 'partial', text: 'so what I want to know is whether the invite screen is the reason people stop after signing up' });
  const lines = transcriptOf(s, 360);
  assert.equal(lines.you.live, true);
  assert.ok(lines.you.text.startsWith('…') && lines.you.text.endsWith('signing up'), lines.you.text);
  assert.ok(lines.you.text.length <= perLine(360), 'the user’s line is more than one line');
  assert.equal(lines.agent, null);
  // The final transcript replaces it in place, from its start.
  const heard = transcriptOf(reduceVoice(s, { k: 'heard', text: 'What do I owe people today?' }), 360);
  assert.deepEqual(heard.you, { text: 'What do I owe people today?', live: false });
});

test('a long reply shows only its last sentence or two, never the whole of it, with "full reply"', () => {
  const s = say({ k: 'heard', text: 'Walk me through the week' }, { k: 'token', delta: LONG, started: true });
  const lines = transcriptOf(s, 420);
  const shown = `${lines.agent.past} ${lines.agent.now}`.trim();
  assert.ok(shown.length <= 2 * perLine(420), `the band shows ${shown.length} characters`);
  assert.ok(shown.endsWith('I can put the seed order on your list now.'), 'the newest words are not the ones shown');
  assert.equal(lines.more, true);
  // A short one fits whole and has nothing more to open.
  const short = transcriptOf(say({ k: 'heard', text: 'Hi' }, { k: 'token', delta: 'Good evening.', started: true }), 420);
  assert.deepEqual([short.agent.now, short.agent.past, short.more], ['Good evening.', '', false]);
});

test('while the voice reads it, the sentence being spoken is the lit one, after the one before it', () => {
  const s = say({ k: 'heard', text: 'Walk me through the week' }, { k: 'token', delta: LONG, started: true }, { k: 'voice', v: 'speaking' }, { k: 'sentence', text: 'The Acme home page went to Sam on Tuesday and came back with two small changes.' });
  const lines = transcriptOf(s, 520);
  assert.equal(lines.agent.live, true);
  assert.equal(lines.agent.now, 'The Acme home page went to Sam on Tuesday and came back with two small changes.');
  assert.equal(lines.agent.past, 'Three things moved this week.');
  assert.equal(lines.more, true, 'what is still to come is not reachable');
});

test('before a reply, the spoken acknowledgement is the agent\'s line; a card\'s JSON never is', () => {
  const ack = transcriptOf(say({ k: 'heard', text: 'What is on today?' }, { k: 'ack', text: 'One moment.' }), 360);
  assert.deepEqual(ack.agent, { past: '', now: 'One moment.', live: false, note: true });
  const card = transcriptOf(say({ k: 'heard', text: 'x' }, { k: 'token', delta: 'Here.\n\n```card\n{"type":"list","title":"T","items":[]}\n```\n\nShall I book it?', started: true }), 360);
  assert.doesNotMatch(`${card.agent.past} ${card.agent.now}`, /card|\{|"type"/);
  assert.equal(card.agent.now, 'Shall I book it?');
});

test('the turn before leaves as one line each; the words stay a few seconds after the turn', () => {
  const s = say({ k: 'heard', text: 'First question?' }, { k: 'token', delta: LONG, started: true }, { k: 'turn', state: 'completed' }, { k: 'voice', v: 'listening' });
  const prev = leavingOf(s, 360);
  assert.equal(prev.heard, 'First question?');
  assert.ok(prev.reply.length <= perLine(360) + 1 && LONG.endsWith(prev.reply.replace(/^…/, '')));
  assert.equal(leavingOf(VOICE, 360), null);
  assert.ok(lingerMs('Hi.') >= 5000 && lingerMs('Hi.') < 6000);
  assert.ok(lingerMs(LONG) <= 12000, 'a long answer lingers too long');
});

// The orb must not stay on "speaking" after the answer has ended.
test('speaking ends when the voice loop rests, and on its own after a quiet minute', () => {
  const speaking = reduceVoice(reduceVoice(VOICE, { k: 'heard', text: "who's waiting?" }, 1000), { k: 'loop', v: 'speaking' }, 2000);
  assert.equal(speaking.phase, 'speaking');
  assert.equal(reduceVoice(speaking, { k: 'loop', v: 'armed', following: true }, 3000).phase, 'followup');
  assert.equal(reduceVoice(speaking, { k: 'loop', v: 'idle' }, 3000).phase, 'idle');
  assert.equal(reduceVoice(speaking, { k: 'loop', v: 'thinking' }, 3000).phase, 'speaking', 'an opening line may still be playing');
  assert.equal(reduceVoice(speaking, { k: 'quiet' }, 2000 + 30000).phase, 'speaking', 'not before a minute');
  assert.equal(reduceVoice(speaking, { k: 'quiet' }, 2000 + 61000).phase, 'idle');
  const replying = reduceVoice(VOICE, { k: 'token', delta: 'Six people', started: true }, 5000);
  assert.equal(replying.phase, 'replying');
  assert.equal(reduceVoice(replying, { k: 'quiet' }, 5000 + 61000).phase, 'idle');
  assert.equal(reduceVoice(VOICE, { k: 'quiet' }, 99999), VOICE, 'a resting stage is left alone');
});
