// What the orb's state and colour are read from, in one place: the voice (push-to-talk and the core's voice
// frames, reduced by voice.js), the app document (`strip.live` for work in flight, `strip.needs_you` for what
// waits on the user, `health.checks` for an agent that cannot answer) and the link to the core. Stage.jsx draws
// from this; the tests drive it with the real frame shapes (tests/stageSignals.test.mjs).
import { orbStateOf, brainDown } from './orb/states.js';
import { paletteState } from './orb/palette.js';
import { needsRows } from '../logic.js';

/** What waits on the user, as the stage counts it: approvals and questions. */
export function waitingOn(needs) {
  return needsRows(needs);
}

/** { orb: the orb's state, palette: the colour it shows } */
export function stageSignals({ link, voice, data, quiet = false, awake = true }) {
  const live = data?.strip?.live || [];
  const orb = orbStateOf({
    link,
    phase: voice?.phase || 'idle',
    live: live.length,
    needs: waitingOn(data?.strip?.needs_you).length,
    brainDown: brainDown(data?.health),
    quiet,
    awake,
  });
  return { orb, palette: paletteState(orb) };
}
