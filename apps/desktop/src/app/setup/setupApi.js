// The wizard's line to the core: one request, one answer.
//   app  -> {"cmd":"setup","op":<step op>,"id":<n>, ...fields}
//   core -> {"role":"setup","op":<same>,"id":<same>, ...answer}   (answer.error: plain words)
// The core also announces a paired phone on its own: {"role":"setup","op":"paired","name"}.
import { socket } from '../socket.js';

let seq = 0;
const TIMEOUT_MS = 30000;
const CONNECT_WAIT_MS = 20000;    // a cold start of the core takes a few seconds
const LONG_OPS = new Set(['provider_test', 'provider_save', 'voice_sample']);

export function setupRequest(op, fields = {}, deps = { socket }) {
  const id = `setup-${Date.now().toString(36)}-${(seq += 1)}`;
  return new Promise(resolve => {
    let off = () => {};
    let listening = false;
    const timer = setTimeout(() => {
      off();
      resolve({ error: 'The agent did not answer. Is it running?' });
    }, LONG_OPS.has(op) ? TIMEOUT_MS * 2 : TIMEOUT_MS);
    const listen = () => {
      off = deps.socket.listen(frame => {
        if (frame && frame.role === 'setup' && frame.id === id) {
          clearTimeout(timer);
          off();
          resolve(frame);
        }
      });
      listening = true;
    };
    // The window may open before its socket has signed in: keep trying for a few seconds before giving up.
    const started = Date.now();
    const attempt = () => {
      if (!listening && (deps.socket.transport !== null)) listen();
      if (listening && deps.socket.send({ cmd: 'setup', op, id, ...fields })) return;
      if (Date.now() - started < CONNECT_WAIT_MS) { setTimeout(attempt, 300); return; }
      clearTimeout(timer);
      off();
      resolve({ error: 'Not connected to the agent yet.' });
    };
    attempt();
  });
}

export function onPaired(cb, deps = { socket }) {
  return deps.socket.listen(frame => {
    if (frame && frame.role === 'setup' && frame.op === 'paired') cb(frame.name || 'your phone');
  });
}

export const STEPS = [
  { id: 'name', title: 'Name' },
  { id: 'personality', title: 'Personality' },
  { id: 'voice', title: 'Voice' },
  { id: 'brain', title: 'Brain' },
  { id: 'permissions', title: 'Permissions' },
  { id: 'phone', title: 'Phone' },
];
