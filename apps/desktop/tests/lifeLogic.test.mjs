// The Life view's reading of the core's `life` key (core/app_state.py `_life`): the life features on and off,
// tonight's sleep window, the wins and ideas, and the patterns when there are any. Data is the synthetic fixture.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  featureRows, featuresLine, ideaRows, patternRows, shortDay, sleepView, switchWords, valuesText, winRows,
} from '../src/app/lifeLogic.js';
import { FEATURES, emptyLife, fixtureLife } from '../src/app/fixtures/life.js';
import { at } from '../src/app/fixtures/state.js';

const NOW = 1794571200;
const life = fixtureLife(NOW);

test('the fixture carries `life` in the shape the core builds it', () => {
  assert.deepEqual(Object.keys(life).sort(), ['days', 'features', 'ideas', 'patterns', 'today', 'week', 'wins']);
  assert.deepEqual(Object.keys(life.today), ['date', 'sleep', 'wins']);
  assert.deepEqual(Object.keys(life.features[0]), ['id', 'name', 'about', 'on', 'values']);
  assert.deepEqual(Object.keys(life.wins[0]), ['date', 'kind', 'what', 'source']);
  assert.deepEqual(Object.keys(life.ideas[0]), ['date', 'source', 'text']);
  assert.deepEqual([life.days, life.patterns], [[], []], 'no day log is kept yet');
  assert.deepEqual(FEATURES.map(f => f.id), ['runout', 'sleep', 'today3', 'wins', 'ideas', 'mood', 'breaks']);
});

test('features read as rows with their settings in words, on or off as the core says', () => {
  const rows = featureRows(life);
  assert.equal(rows.length, 7);
  const sleep = rows.find(r => r.id === 'sleep');
  assert.deepEqual([sleep.name, sleep.on, sleep.values], ['Sleep', true, 'bedtime 23:30, wake 07:30']);
  assert.equal(rows.find(r => r.id === 'runout').values, 'warns 3 days ahead');
  assert.equal(rows.find(r => r.id === 'breaks').values, 'every 3 h at the desk');
  assert.equal(rows.find(r => r.id === 'today3').values, '', 'no focus hours set: nothing to say');
  assert.equal(featuresLine(rows), '5 of 7 on');
  assert.equal(featuresLine([]), '');
  assert.deepEqual(featureRows({ features: [{ name: 'no id' }, null] }), []);
  assert.deepEqual(featureRows(undefined), []);
});

test('switching a feature is a sentence the agent reads, never a silent change', () => {
  const rows = featureRows(life);
  assert.equal(switchWords(rows.find(r => r.id === 'mood')), 'turn on mood reading');
  assert.equal(switchWords(rows.find(r => r.id === 'sleep')), 'turn off sleep');
  assert.equal(valuesText({ quiet_mode: true }), 'quiet mode true', 'a setting this window does not know still shows');
  assert.equal(valuesText(undefined), '');
});

test('wins and ideas keep the core\'s order (newest first) and drop empty rows', () => {
  const wins = winRows(life.wins);
  assert.equal(wins.length, 4);
  assert.equal(wins[0].what, 'Finished the Acme home page edits');
  assert.equal(wins[0].day, shortDay(life.today.date));
  assert.deepEqual(winRows([{ date: '2026-03-12', what: ' ' }, { date: '2026-03-12', what: 'Ran 5 km' }]).map(w => w.what), ['Ran 5 km']);
  const ideas = ideaRows(life.ideas);
  assert.deepEqual(ideas.map(i => i.source), ['voice', 'chat']);
  assert.deepEqual(ideaRows(undefined), []);
  assert.equal(life.today.wins.length, 1, 'today\'s wins are the ones dated today');
});

test('dates read short, and a value that is not a date is shown as it is', () => {
  assert.equal(shortDay('2026-03-12'), '12 Mar');
  assert.equal(shortDay('2026-12-01'), '1 Dec');
  assert.equal(shortDay('someday'), 'someday');
  assert.equal(shortDay(undefined), '');
});

test('tonight\'s sleep hours read in plain words; with the feature off the core sends nothing and so does this', () => {
  const view = sleepView(life.today.sleep);
  assert.ok(view);
  assert.deepEqual([view.bedtime, view.wake], ['23:30', '07:30']);
  assert.match(view.line, /^(Sleep hours from 23:30 to 07:30|Sleep hours until 07:30)/);
  const asleep = sleepView({ bedtime: at(NOW, 0, 0), wake: at(NOW, 7, 30), asleep: true });
  assert.equal(asleep.line, 'Sleep hours until 07:30: non-urgent messages wait until then.');
  assert.equal(sleepView({}), null);
  assert.equal(sleepView(undefined), null);
  assert.equal(sleepView(emptyLife(NOW).today.sleep), null);
});

test('patterns, when the core sends any, lose a trailing "(n=12)" and keep their n apart', () => {
  assert.deepEqual(patternRows(life), []);
  const rows = patternRows({ patterns: [{ key: 'a', text: 'more done on days that start before 9 (n=12)', n: 12 }, { text: ' ' }, { key: 'b', text: 'walks help (n=10, weekdays)', n: 10 }] });
  assert.deepEqual(rows, [
    { key: 'a', text: 'More done on days that start before 9', n: 12 },
    { key: 'b', text: 'Walks help (weekdays)', n: 10 },
  ]);
});

test('a first day: every feature off, nothing logged', () => {
  const first = emptyLife(NOW);
  assert.equal(featuresLine(featureRows(first)), '0 of 7 on');
  assert.deepEqual([winRows(first.wins), ideaRows(first.ideas)], [[], []]);
});
