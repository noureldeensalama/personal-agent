// What the Settings view makes of what the user types (src/app/settingsLogic.js): quiet hours and the
// afternoon digest. Only what reads is saved; anything else is said back as unreadable.
import assert from 'node:assert/strict';
import test from 'node:test';

import { afternoonIndex, modelLine, parseClock, parseQuiet, quietText } from '../src/app/settingsLogic.js';

test('quiet hours are two whole hours, typed any common way', () => {
  assert.deepEqual(parseQuiet('23 to 7'), [23, 7]);
  assert.deepEqual(parseQuiet('00:00 to 08:00'), [0, 8]);
  assert.deepEqual(parseQuiet('11pm-8am'), [23, 8]);
  assert.deepEqual(parseQuiet('12am to 12pm'), [0, 12]);
  for (const bad of ['', 'night', '23', '7 to 7', '25 to 3', '1 2 3']) assert.equal(parseQuiet(bad), null, bad);
  assert.equal(quietText([0, 8]), '00:00 to 08:00');
  assert.equal(quietText(null), '');
});

test('a clock time reads as "HH:MM", and anything else is refused', () => {
  assert.deepEqual([parseClock('15:00'), parseClock('3pm'), parseClock('15'), parseClock('9.30'), parseClock('12am')], ['15:00', '15:00', '15:00', '09:30', '00:00']);
  for (const bad of ['', 'noon', '24:00', '9:99', '15:00 or so']) assert.equal(parseClock(bad), '', bad);
});

test('the afternoon digest is the one between 11:00 and 19:00, else the middle of three', () => {
  assert.equal(afternoonIndex(['08:00', '15:00', '23:30']), 1);
  assert.equal(afternoonIndex(['07:00', '09:00', '22:00']), 1);
  assert.equal(afternoonIndex(['08:00', '23:30']), -1);
  assert.equal(afternoonIndex(undefined), -1);
});

test('the Model row says the provider and the model id, or that setup has not picked one', () => {
  assert.equal(modelLine({ provider: 'openrouter', model: 'vendor/model-1' }), 'OpenRouter · vendor/model-1');
  assert.equal(modelLine({ provider: 'ollama', model: 'llama3' }), 'Ollama · llama3');
  assert.equal(modelLine({ provider: 'someone-new', model: 'm' }), 'someone-new · m');
  assert.equal(modelLine({ provider: '', model: 'm' }), 'm');
  for (const none of [undefined, null, {}, { provider: 'openrouter', model: '' }, { provider: '', model: '  ' }, 'x']) assert.equal(modelLine(none), null);
});
