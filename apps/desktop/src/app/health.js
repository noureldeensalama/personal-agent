// How a health row (`health.checks`: {name, ok, detail}) reads, in one place for the orb, Today and Settings.
//
// A core row is one whose failure means the agent cannot answer: `core` (the core process itself) and
// `brain` (the model behind it: Hermes started, a provider and key set up). Other rows come from the doctor's
// last saved run (a voice server, a permission) and are problems to show, not an agent that is down.
const CORE = new Set(['core', 'brain']);

const nameOf = check => String(check?.name || '').trim().toLowerCase();

/** A row whose failure means "the agent can't answer". */
export function isCoreCheck(check) {
  return CORE.has(nameOf(check));
}

/** A failing row. */
export function isFailingCheck(check) {
  return !!check && check.ok === false;
}
