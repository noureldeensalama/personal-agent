// Fixture mode only (a plain browser): buttons that fire what the core and
// the voice would, so every scene can be reached, looked at and screenshot.
// `?cue=<name>` lands on one of them at load. Never rendered inside the app.
import React, { useEffect, useRef, useState } from 'react';
import { appStore } from '../store.js';
import { direct, stageDo, stageShow, sceneStore } from './bus.js';
import { INITIAL } from './scenes.js';
import { feedVoice } from './voice.js';
import { playDemo, CUES, DEMO_REPLY } from './demo.js';
import { resetInner } from './inner.js';
import { socket } from '../socket.js';
import { noteRecall } from '../recall.js';
import { extractCards } from '../../cards.js';

const patchData = fn => {
  const s = appStore.getState();
  if (s.data) appStore.patch({ data: fn(s.data) });
};
const setStrip = patch => patchData(d => ({ ...d, strip: { ...d.strip, ...patch } }));
const nowSec = () => Math.floor(Date.now() / 1000);
const LONG_REPLY = 'Three things moved this week. The Acme website draft went to Sam on Tuesday and came back with two small changes, both done. The dentist booking is still open: the clinic on Elm Street has a slot on Thursday at 10:00 and another on Friday afternoon. And your notes from the garden plan are filed under projects, with the seed order still to place. I would book the dentist first, since the Thursday slot is likely to go, and I can put the seed order on your list for the weekend.';

let stopDemo = null;
let later = [];
function reset() {
  stopDemo?.();
  stopDemo = null;
  later.forEach(clearTimeout);
  later = [];
  feedVoice({ k: 'reset' });
  sceneStore.replace(INITIAL);
  resetInner();
}
function demo(holdAt) {
  reset();
  setStrip({ live: [], needs_you: [] });
  stopDemo = playDemo(feedVoice, { holdAt });
}

// The orb's inner life (stage/inner.js), fired through the window's own socket as the core would send it.
const core = frame => {
  if (socket.impl) socket.impl.onFrame(frame);
  else if (frame.role === 'memory_used') noteRecall(frame);
};
const after = (ms, fn) => { later.push(setTimeout(fn, ms)); };
const PLAN = ['Read the notes folder', 'Find the open questions', 'Look at the page on screen', 'Write the summary'];
const STEPS = ['Reading files', 'Searching the web', 'Looking at your screen', 'Writing the summary'];
// A fresh turn each time: a turn whose plan closed never opens again (turnPlan.js).
let planTurn = '';
const planFrame = (states, done = false) => ({ role: 'turn_plan', turn: planTurn, items: PLAN.map((text, i) => ({ text, state: states[i] })), at: Date.now() / 1000, done });
// The user asked; the agent works on it with a step in hand (held there, for a look or a screenshot).
function working(step) {
  reset();
  planTurn = `dev-${Date.now().toString(36)}`;
  setStrip({ live: [], needs_you: [] });
  feedVoice({ k: 'asked', text: 'Summarise my project notes' });
  if (step) feedVoice({ k: 'stage', text: step });
  // From one held cue to the next the phase never leaves "working" for React, so the talk is said outright.
  stageDo({ type: 'talk', on: true });
}

export const CUE = {
  calm: () => { reset(); setStrip({ live: [], needs_you: [] }); },
  busy: () => { reset(); },
  listening: () => demo(CUES.listening),
  thinking: () => demo(CUES.thinking),
  working: () => demo(CUES.working),
  speaking: () => demo(CUES.speaking),
  card: () => { reset(); setStrip({ live: [], needs_you: [] }); stageShow({ kind: 'card', id: 'demo', card: extractCards(DEMO_REPLY)[0] }); },
  today: () => { reset(); setStrip({ live: [], needs_you: [] }); direct({ role: 'app_show', what: 'view', id: 'today' }); },
  two: () => { CUE.today(); direct({ role: 'app_show', what: 'view', id: 'life' }); stageShow({ kind: 'away', id: 'away' }); },
  needs: () => {
    reset();
    setStrip({ live: [] });
    const first = (appStore.getState().data?.strip?.needs_you || []).find(n => n.kind === 'approval');
    if (first) stageDo({ type: 'need-focus', id: first.id });
  },
  arrive: () => setStrip({ needs_you: [{ id: `appr:dev${Date.now()}`, kind: 'approval', title: 'Run a script that renames 40 photos in Pictures/Trip', risk: 'low', expires: nowSec() + 240 }, ...(appStore.getState().data?.strip?.needs_you || [])] }),
  error: () => {
    reset();
    setStrip({ live: [], needs_you: [] });
    patchData(d => ({ ...d, health: { ...d.health, checks: [{ name: 'brain', ok: false, detail: 'The model provider refused the key.' }, ...(d.health?.checks || []).filter(c => c.name !== 'brain')] } }));
  },
  asleep: () => { reset(); appStore.patch({ link: 'offline', error: '' }); },
  step: () => feedVoice({ k: 'stage', text: `Step ${Date.now() % 100}` }),
  quiet: () => direct({ role: 'app_scene', scene: 'calm' }),
  task: () => { reset(); setStrip({ live: [], needs_you: [] }); direct({ role: 'app_show', what: 'task', id: 't42' }); },
  text: () => { reset(); setStrip({ live: [], needs_you: [] }); direct({ role: 'app_show', what: 'text', id: 'text', title: '', data: { line: 'Two meetings moved this afternoon.', sub: 'The design review is now at 15:00, and the call with Sam at 16:30.' }, ttl: 0 }); },
  clear: () => direct({ role: 'app_clear' }),
  // A typed question answered through `app_reply`, caught mid-stream.
  reply: () => {
    reset();
    setStrip({ live: [], needs_you: [] });
    feedVoice({ k: 'asked', text: 'What should I do first today?' });
    const whole = 'Book the dentist first: the Thursday slot at 10:00 is the earliest, and it tends to go. After that, the Acme website changes Sam asked for are small, so they fit before lunch.';
    feedVoice({ k: 'answer', turn: 'dev-1', text: whole.slice(0, 150), final: false, origin: 'app' });
  },
  // A long spoken answer: the transcript keeps to its few lines, the rest is one click away.
  long: () => {
    reset();
    setStrip({ live: [], needs_you: [] });
    feedVoice({ k: 'voice', v: 'listening' });
    feedVoice({ k: 'heard', text: 'Walk me through what happened this week and what I should do next' });
    stageDo({ type: 'talk', on: true });
    feedVoice({ k: 'token', delta: LONG_REPLY, started: true });
    feedVoice({ k: 'voice', v: 'speaking' });
    feedVoice({ k: 'sentence', text: 'The dentist booking is still open.' });
  },
  // Idle with things waiting on the user and nothing running: the warning band.
  waiting: () => { reset(); setStrip({ live: [] }); },
  world: () => setStrip({ needs_you: [...(appStore.getState().data?.strip?.needs_you || []), { id: `q:dev${Date.now()}`, kind: 'question', title: 'Should the summary go in the Acme folder?', options: ['Yes', 'No'] }] }),
  // memory_used: motes in the Brain's colours drift in and ripple where they land.
  recall: () => { reset(); setStrip({ live: [], needs_you: [] }); core({ role: 'memory_used', turn: 'dev-r', files: ['projects/acme-website'], people: ['alex'] }); },
  // Three in a row while the first is still landing: one moment, one name.
  recalls: () => {
    reset();
    setStrip({ live: [], needs_you: [] });
    core({ role: 'memory_used', turn: 'dev-r', files: ['projects/garden-notes', 'me'], people: [] });
    after(260, () => core({ role: 'memory_used', turn: 'dev-r', files: [], people: ['sam', 'priya'] }));
    after(520, () => core({ role: 'memory_used', turn: 'dev-r', files: ['projects/acme-website'], people: ['sam'] }));
  },
  // turn_plan: a turn of four steps, a step every 1.6 s, the turn's end, the ring fading after it.
  plan: () => {
    working(STEPS[0]);
    core(planFrame(['doing', 'todo', 'todo', 'todo']));
    [1, 2, 3].forEach(i => after(i * 1600, () => {
      feedVoice({ k: 'stage', text: STEPS[i] });
      core(planFrame(PLAN.map((_, j) => (j < i ? 'done' : j === i ? 'doing' : 'todo'))));
    }));
    after(6400, () => {
      core({ role: 'app_reply', turn: planTurn, text: 'The summary is written and saved next to your notes.', final: true, origin: 'app' });
      core(planFrame(['done', 'done', 'done', 'done'], true));
    });
  },
  // The plan held mid-turn: two done, one in hand on the web (for a look or a screenshot).
  planhold: () => { working(STEPS[2]); core(planFrame(['done', 'done', 'doing', 'todo'])); },
  planfail: () => { working(STEPS[3]); core(planFrame(['done', 'failed', 'done', 'doing'])); },
  // The kind of work, held: thinking swirls, a tool's quick sparks, the web's meridians, the screen's scan.
  think: () => working(''),
  tool: () => working('Running a command'),
  web: () => working('Searching the web'),
  screen: () => working('Looking at your screen'),
};

const BUTTONS = [
  ['Play the conversation', () => demo(Infinity)],
  ['Calm', CUE.calm], ['Listening', CUE.listening], ['Thinking', CUE.thinking], ['Working', CUE.working], ['Speaking', CUE.speaking],
  ['A step finished', CUE.step], ['Not answering', CUE.error], ['Offline', CUE.asleep],
  ['An approval arrives', CUE.arrive], ['Focus a need', CUE.needs],
  ['app_show view today', CUE.today], ['app_show card', CUE.card], ['app_show task', CUE.task],
  ['app_show text', CUE.text], ['app_reply mid-stream', CUE.reply], ['app_clear', CUE.clear],
  ['The world changes', CUE.world], ['A long spoken answer', CUE.long], ['Waiting on you', CUE.waiting],
  ['app_scene calm', CUE.quiet],
  ['memory_used: a recall', CUE.recall], ['memory_used: three in a row', CUE.recalls],
  ['turn_plan: a turn of four steps', CUE.plan], ['turn_plan: held mid-turn', CUE.planhold], ['turn_plan: a step failed', CUE.planfail],
  ['Work: thinking', CUE.think], ['Work: a tool', CUE.tool], ['Work: the web', CUE.web], ['Work: the screen', CUE.screen],
];

export default function DevDrawer() {
  const [open, setOpen] = useState(false);
  const ran = useRef(false);
  useEffect(() => {
    if (ran.current) return undefined;
    ran.current = true;
    // For the screenshot script: put anything on the stage from outside.
    window.__stageShow = stageShow;
    window.__stageDo = stageDo;
    window.__stageCue = CUE;
    let cue = '';
    try { cue = new URLSearchParams(window.location.search).get('cue') || ''; } catch {}
    if (!cue) return undefined;
    // The fixture document arrives a moment after the window does.
    let tries = 0;
    const t = setInterval(() => {
      tries += 1;
      if (!appStore.getState().data && tries < 40) return;
      clearInterval(t);
      (cue === 'play' ? () => demo(Infinity) : CUE[cue])?.();
    }, 50);
    return () => clearInterval(t);
  }, []);
  return (
    <div className={`stage-dev${open ? ' stage-dev-open' : ''}`}>
      <button type="button" className="stage-chip stage-chip-quiet" onClick={() => setOpen(o => !o)} aria-expanded={open}>Dev</button>
      {open && (
        <div className="stage-dev-list" role="group" aria-label="Fixture controls">
          {BUTTONS.map(([label, run]) => <button key={label} type="button" className="btn btn-s btn-quiet" onClick={run}>{label}</button>)}
        </div>
      )}
    </div>
  );
}
