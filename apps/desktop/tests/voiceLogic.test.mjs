// The voice by ear: what Settings says about the agent's voices and
// their sound, from health.settings as the core sends it.
import test from 'node:test';
import assert from 'node:assert/strict';

import { EXPRESSION, PAUSE, canTune, liveProfile, profileText, snapSpeed, speedRange, speedText, voiceRows, voiceSub } from '../src/app/voiceLogic.js';

const OPTIONS = {
  voice: ['en_GB-alan-medium', 'en_GB-alba-medium'],
  voice_speed: ['0.80', '0.85', '0.90', '0.95', '1.00', '1.05', '1.10', '1.15', '1.20'],
  voice_expressiveness: ['low', 'normal', 'high'],
  voice_pause: ['short', 'normal', 'long'],
};
const ALAN = { id: 'en_GB-alan-medium', label: 'Alan', accent: 'British', gender: 'male', quality: 'medium', recommended: true, current: true, profile: { speed: 1.05, expressiveness: 'normal', pause: 'normal', volume: 1 } };
const ALBA = { id: 'en_GB-alba-medium', label: 'Alba', accent: 'Scottish', gender: 'female', quality: 'medium', recommended: false, current: false, profile: { speed: 1.05, expressiveness: 'high', pause: 'long', volume: 0.92 } };
const SETTINGS = { voice: 'en_GB-alan-medium', voice_speed: 1.1, voice_expressiveness: 'low', voice_pause: 'short', voices: [ALAN, ALBA], options: OPTIONS };

test('a speed reads as a multiple of the voice\'s own pace, and a bad one as 1.00×', () => {
  assert.equal(speedText(1.05), '1.05×');
  assert.equal(speedText('0.8'), '0.80×');
  assert.equal(speedText(undefined), '1.00×');
  assert.equal(speedText(NaN), '1.00×');
});

test('the slider takes its range and step from the values the core accepts, and keeps to them', () => {
  assert.deepEqual(speedRange(OPTIONS), { min: 0.8, max: 1.2, step: 0.05 });
  assert.deepEqual(speedRange({}), { min: 0.8, max: 1.2, step: 0.05 }, 'an older core: the same range');
  assert.equal(snapSpeed(1.07), 1.05);
  assert.equal(snapSpeed(1.5), 1.2);
  assert.equal(snapSpeed(0.1), 0.8);
  assert.equal(snapSpeed('x'), null);
});

test('the list is the core\'s rows with the live voice marked, and nothing for a core without them', () => {
  const rows = voiceRows({ ...SETTINGS, voice: 'en_GB-alba-medium' });
  assert.deepEqual(rows.map(r => [r.id, r.current]), [['en_GB-alan-medium', false], ['en_GB-alba-medium', true]]);
  assert.deepEqual(voiceRows({ voice: 'en_GB-alan-medium', options: OPTIONS }), [], 'no `voices`: the view keeps its select');
  assert.deepEqual(voiceRows({ voices: [{ id: '' }, null, { id: 'x' }] }).map(r => r.label), ['x']);
  assert.equal(voiceSub(ALAN), 'British · male · medium');
  assert.equal(voiceSub({ accent: 'British' }), 'British');
});

test('the live sound is the settings\' own fields, else the current row\'s profile', () => {
  assert.deepEqual(liveProfile(SETTINGS), { speed: 1.1, expressiveness: 'low', pause: 'short' });
  assert.deepEqual(liveProfile({ voice: 'en_GB-alba-medium', voices: [ALAN, ALBA] }), { speed: 1.05, expressiveness: 'high', pause: 'long' });
  assert.deepEqual(liveProfile({}), { speed: null, expressiveness: '', pause: '' });
});

test('a row says its own sound in words', () => {
  assert.equal(profileText(ALAN.profile), '1.05× · natural · normal pauses');
  assert.equal(profileText(ALBA.profile), '1.05× · lively · long pauses');
  assert.equal(profileText(null), '');
  assert.deepEqual(Object.keys(EXPRESSION), OPTIONS.voice_expressiveness, 'the names cover what the core accepts, in its order');
  assert.deepEqual(Object.keys(PAUSE), OPTIONS.voice_pause);
});

test('the sound can be tuned only when the core lists its values and a voice is in use', () => {
  assert.equal(canTune(SETTINGS), true);
  assert.equal(canTune({ ...SETTINGS, voice: '' }), false);
  assert.equal(canTune({ voice: 'en_GB-alan-medium', options: { voice: OPTIONS.voice } }), false);
});
