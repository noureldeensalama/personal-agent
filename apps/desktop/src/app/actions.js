// The one list of what this window may ask the core to do (`app_do`), to read (`app_get`) and which views
// exist. It lives in actions.json so both sides can test against the same file: tests/appActions.test.mjs
// fails when the source sends a name that is not listed there.
import list from './actions.json' with { type: 'json' };

export const ACTIONS = Object.freeze([...list.do]);
export const GETS = Object.freeze([...list.get]);
export const VIEW_IDS = Object.freeze([...list.views]);

const actions = new Set(ACTIONS);
const gets = new Set(GETS);

export function isAction(name) {
  return actions.has(name);
}

export function isGet(what) {
  return gets.has(what);
}
