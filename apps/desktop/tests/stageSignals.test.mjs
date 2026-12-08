// The signals that colour the orb, from the events the real app gets.
//
// Push-to-talk (src/app/ptt.js) and the core's voice frames reach the stage as
// compact voice events; the document carries strip.live, strip.needs_you and
// health.checks; socket.js keeps the link. This test feeds those exact shapes
// through the same reducer and the same function the stage draws from
// (stage/signals.js) and checks the orb's state and colour, and it checks that
// ptt.js still builds each event with the fields used here.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { INITIAL as VOICE, reduceVoice, feedVoice, levels, voiceStore } from '../src/app/stage/voice.js';
import { stageSignals, waitingOn } from '../src/app/stage/signals.js';
import { PALETTE } from '../src/app/stage/orb/palette.js';

const PTT = readFileSync(new URL('../src/app/ptt.js', import.meta.url), 'utf8');

// The voice events, field for field. ptt.js sends voice, level, heard and error; the rest are the reducer's
// other kinds (a scripted demo, a reply streamed as tokens), kept so a richer voice path can feed them.
const frame = {
  voiceStatus: v => ({ k: 'voice', v }),
  voiceResult: v => ({ k: 'voice', v }),
  loop: (v, following = false) => ({ k: 'loop', v, following, follow_secs: following ? 8 : 0 }),
  level: v => ({ k: 'level', v }),
  partial: text => ({ k: 'partial', text }),
  heard: text => ({ k: 'heard', text }),
  token: (delta, started = false) => ({ k: 'token', delta, started }),
  stage: text => ({ k: 'stage', text }),
  ack: text => ({ k: 'ack', text }),
  turn: state => ({ k: 'turn', state }),
  error: text => ({ k: 'error', text }),
  reply: text => ({ k: 'reply', text }),
  sentence: text => ({ k: 'sentence', text }),
};

test('push-to-talk still sends every event the stage reads from it, with these field names', () => {
  for (const shape of ["k: 'voice', v: 'listening'", "k: 'voice', v: 'transcribing'", "k: 'voice', v: 'speaking'", "k: 'voice', v: 'idle'", "k: 'level', v:", "k: 'heard', text:", "k: 'error', text:"]) {
    assert.ok(PTT.includes(shape), `ptt.js no longer sends ${shape}`);
  }
  for (const role of ['voice_heard', 'voice_audio', 'voice_error']) assert.ok(PTT.includes(`'${role}'`), `ptt.js no longer reads ${role}`);
});

const DOC = {
  strip: { live: [], needs_you: [] },
  health: { checks: [{ name: 'core', ok: true, detail: 'running' }, { name: 'brain', ok: true, detail: 'ready' }] },
};
const doc = patch => ({ ...DOC, ...patch, strip: { ...DOC.strip, ...(patch?.strip || {}) } });
const signals = (voice, data = DOC, link = 'ready', extra = {}) => stageSignals({ link, voice, data, ...extra });
const walk = (...events) => events.reduce((s, ev) => reduceVoice(s, ev, 1000), VOICE);

test('a spoken turn, frame by frame: listening, thinking, working, speaking, idle, each in its colour', () => {
  const steps = [
    [frame.voiceStatus('listening'), 'listening'],
    [frame.partial('what is on'), 'listening'],
    [frame.voiceStatus('transcribing'), 'thinking'],
    [frame.heard('What is on my list today?'), 'thinking'],
    [frame.loop('thinking'), 'thinking'],
    [frame.ack('One moment.'), 'thinking'],
    [frame.loop('using_tool'), 'working'],
    [frame.stage('Reading your calendar'), 'working'],
    [frame.token('Four things', true), 'speaking'],
    [frame.voiceStatus('speaking'), 'speaking'],
    [frame.sentence('Four things are on your list.'), 'speaking'],
    [frame.reply('Four things are on your list.'), 'speaking'],
    [frame.turn('completed'), 'speaking'],
    [frame.voiceStatus('idle'), 'idle'],
  ];
  let s = VOICE;
  for (const [ev, want] of steps) {
    s = reduceVoice(s, ev, 1000);
    const got = signals(s);
    assert.equal(got.orb, want, `after ${JSON.stringify(ev)} the orb is ${got.orb}`);
    assert.ok(PALETTE.dark[got.palette], got.palette);
  }
});

test('the loop alone drives it too (a turn from the phone), and the voice status does', () => {
  assert.equal(signals(walk(frame.loop('listening'))).orb, 'listening');
  assert.equal(signals(walk(frame.loop('listening'), frame.loop('transcribing'))).orb, 'thinking');
  assert.equal(signals(walk(frame.heard('x'), frame.loop('using_tool'))).orb, 'working');
  assert.equal(signals(walk(frame.heard('x'), frame.loop('speaking'))).orb, 'speaking');
  assert.equal(signals(walk(frame.voiceResult('listening'))).orb, 'listening');
  assert.equal(signals(walk(frame.voiceResult('listening'), frame.voiceResult('idle'))).orb, 'idle');
  // The follow-up window after an answer is not the user’s voice yet: the orb rests and the word says "still listening".
  assert.equal(walk(frame.heard('x'), frame.turn('completed'), frame.loop('listening', true)).phase, 'followup');
  assert.equal(signals(walk(frame.heard('x'), frame.turn('completed'), frame.loop('listening', true))).orb, 'idle');
  assert.equal(signals(walk(frame.heard('x'), frame.voiceStatus('speaking'), frame.voiceStatus('idle'), frame.loop('idle', true))).orb, 'idle');
});

test('the user’s mic level reaches the orb (and only while the user is heard)', () => {
  feedVoice({ k: 'reset' });
  feedVoice(frame.voiceStatus('listening'));
  feedVoice(frame.level(64), 5000);
  assert.equal(levels.mic, 0.64);
  assert.equal(levels.micAt, 5000);
  assert.equal(voiceStore.getState().phase, 'listening');
  feedVoice(frame.heard('done'));
  assert.equal(levels.mic, 0, 'the level outlived the user’s voice');
  feedVoice({ k: 'reset' });
});

test('the document: work in flight is working, what waits is needs-you, in that order', () => {
  const job = { id: 'job:brief', kind: 'job', title: 'Morning brief', step: 'Reading the calendar', steps_done: 1, steps_total: 4 };
  const task = { id: 'task:t42', kind: 'task', title: 'Tidy the Downloads folder', step: 'Moving receipts', steps_done: 3, steps_total: 8 };
  const approval = { id: 'appr:1', kind: 'approval', title: 'Delete ~/Downloads/old', risk: 'high', expires: 1 };
  const question = { id: 'q:1', kind: 'question', title: 'Which folder?', options: ['Acme', 'Notes'] };
  assert.equal(signals(VOICE, doc({ strip: { live: [job] } })).palette, 'working');
  assert.equal(signals(VOICE, doc({ strip: { live: [job, task] } })).palette, 'working');
  assert.equal(signals(VOICE, doc({ strip: { needs_you: [approval] } })).palette, 'needs-you');
  assert.equal(signals(VOICE, doc({ strip: { needs_you: [question] } })).palette, 'needs-you');
  assert.equal(signals(VOICE, doc({ strip: { live: [job], needs_you: [approval] } })).palette, 'working', 'work in flight comes before what waits');
  assert.equal(waitingOn([approval, question, { id: 'x', kind: 'send' }]).length, 2, 'a kind the stage does not know is not waiting');
  // The user’s voice is always first.
  assert.equal(signals(walk(frame.voiceStatus('listening')), doc({ strip: { live: [task], needs_you: [approval] } })).palette, 'listening');
});

test('health: a failing core or brain row is error, the link down is asleep, quiet hours sleep', () => {
  assert.equal(signals(VOICE, doc({ health: { checks: [{ name: 'brain', ok: false, detail: 'No key in the Keychain.' }] } })).palette, 'error');
  assert.equal(signals(VOICE, doc({ health: { checks: [{ name: 'core', ok: false }] } })).palette, 'error');
  assert.equal(signals(VOICE, doc({ health: { checks: [{ name: 'calendar', ok: false }] } })).palette, 'idle', 'a calendar login is not an orb error');
  assert.equal(signals(walk(frame.heard('x'), frame.error('The model is not answering.'))).palette, 'error');
  assert.equal(signals(walk(frame.heard('x'), frame.turn('failed'))).palette, 'error');
  assert.deepEqual(signals(VOICE, DOC), { orb: 'idle', palette: 'idle' });
  assert.equal(signals(VOICE, DOC, 'offline').palette, 'asleep');
  assert.equal(signals(walk(frame.voiceStatus('speaking')), DOC, 'offline').palette, 'asleep');
  assert.equal(signals(VOICE, DOC, 'ready', { quiet: true, awake: false }).palette, 'asleep');
  assert.equal(signals(VOICE, DOC, 'ready', { quiet: true, awake: true }).palette, 'idle');
});
