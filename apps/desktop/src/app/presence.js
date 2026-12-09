// The top of Today: a greeting for the time of day and one line saying what the agent is doing, read from the
// same signals the stage's orb is (stage/signals.js), so the small orb on Today and the big one never disagree.
// Pure, so the node tests can drive it.
import { orbStateOf, brainDown } from './stage/orb/states.js';
import { needsRows } from './logic.js';

/** "Good morning" from 05:00, "Good afternoon" from 12:00, "Good evening" from 18:00 until 05:00. */
export function greeting(hour) {
  const h = Number(hour);
  if (h >= 5 && h < 12) return 'Good morning';
  if (h >= 12 && h < 18) return 'Good afternoon';
  return 'Good evening';
}

const things = n => `${n} ${n === 1 ? 'thing needs' : 'things need'} you`;

/**
 * What the agent is doing, in words, from the app document, the voice phase and the link.
 * -> { state: the orb's state, line: "<name> is ready", tone: '' | 'bad', needs: count waiting on the user,
 *      needsLine: "2 things need you" or '' }
 */
export function presenceOf({ data, phase = 'idle', link = 'live', name }) {
  const live = data?.strip?.live || [];
  const needs = needsRows(data?.strip?.needs_you).length;
  const state = orbStateOf({ link, phase, live: live.length, needs, brainDown: brainDown(data?.health) });
  const needsLine = needs ? things(needs) : '';
  const say = (line, tone = '') => ({ state, line, tone, needs, needsLine });
  if (link === 'offline') return say(`${name} is not connected`, 'bad');
  if (!data) return say(`${name} is starting`);
  switch (state) {
    case 'listening': return say(`${name} is listening`);
    case 'thinking': return say(`${name} is thinking`);
    case 'speaking': return say(`${name} is answering`);
    case 'error': return say(`${name} cannot answer right now`, 'bad');
    case 'working': {
      if (live.length > 1) return say(`${name} is working on ${live.length} things`);
      const title = String(live[0]?.title || '').trim();
      return say(title ? `${name} is working: ${title}` : `${name} is working`);
    }
    default:
      if (data?.health?.model && !data.health.model.provider) {
        return { ...say(`${name} needs a model to start`), setup: 'Connect a model' };
      }
      return say(`${name} is ready`);
  }
}
