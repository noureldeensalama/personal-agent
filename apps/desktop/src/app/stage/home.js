// What the calm stage shows besides the orb. Cards that open at the sides of the orb and never go away crowd
// it, so the home screen is calm by default: the orb, a quiet date and time, and, when something truly needs
// the user now (an approval, a question), one small line under the orb. Nothing else, unless the user turns it
// on in Settings: the agent's pick of the next move, the next event, today's three, "while you were away".
// The choice is kept in this window (localStorage), like the theme and the strip.
import { createStore } from '../store.js';
import { assistantName, assistantPossessive } from '../assistant.js';

export const HOME_KEY = 'pa-home';

/** The items, worded with the agent's name as it is now (the name can change while the app runs). */
export function homeItems(name = assistantName()) {
  return [
    { id: 'next', label: `${assistantPossessive(name)} pick`, hint: `The one move ${name} would make next, beside the orb.` },
    { id: 'event', label: 'Next event', hint: 'What is next on your calendar, beside the orb.' },
    { id: 'three', label: "Today's three", hint: 'How far along today’s three things are, under the orb.' },
    { id: 'away', label: 'While you were away', hint: 'A small button in the corner when things happened while you were gone.' },
  ];
}
export const HOME_IDS = Object.freeze(homeItems().map(i => i.id));
export const HOME_DEFAULTS = Object.freeze(Object.fromEntries(HOME_IDS.map(id => [id, false])));
/** The saved choice, read leniently: anything unreadable is the calm default. */
export function parseHome(raw) {
  let saved = null;
  try { saved = typeof raw === 'string' ? JSON.parse(raw) : raw; } catch { saved = null; }
  const out = { ...HOME_DEFAULTS };
  if (saved && typeof saved === 'object') for (const id of Object.keys(HOME_DEFAULTS)) if (saved[id] === true) out[id] = true;
  return out;
}

function saved() {
  try { return parseHome(globalThis.localStorage?.getItem(HOME_KEY) ?? null); } catch { return { ...HOME_DEFAULTS }; }
}

export const homeStore = createStore(saved());

export function setHomeShow(id, on) {
  if (!(id in HOME_DEFAULTS)) return;
  const next = { ...homeStore.getState(), [id]: !!on };
  homeStore.replace(next);
  try { globalThis.localStorage?.setItem(HOME_KEY, JSON.stringify(next)); } catch {}
}

/**
 * The glanceables the calm stage draws (glance.js computes all of them): the time always, the rest only
 * when the user asked for them. "Needs you" is never one of them: the line under the orb says it, once.
 */
export function homeGlance(g, show = HOME_DEFAULTS) {
  const out = {};
  if (g?.clock) out.clock = g.clock;
  for (const id of ['event', 'next', 'three']) if (show?.[id] && g?.[id]) out[id] = g[id];
  return out;
}
