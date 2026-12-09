// A stand-in core for a plain browser (`npm run dev`, then /?fixture=1): design mode.
// It answers the app document's four requests (app_state, app_get, app_do, app_seen) from a SYNTHETIC
// document and applies just enough of each action to its own copy that the screen behaves: an approved
// approval leaves "Needs you", a stopped task leaves "Now", a ticked thing of today's three is done.
//
// ?fixture=1 normal · ?fixture=calm · ?fixture=empty · ?fixture=long · ?fixture=offline
// ?name=<words> greets as another agent name (the `authed` frame), to check every label follows it.
import { fixtureItems, fixtureState } from './state.js';
import { emptyState, longItems, longState } from './variants.js';
import { fixtureGraph, graphFromState, longGraph } from './graph.js';
import { chatMaker, longChat, morning } from './chat.js';

const DELAY = 180;

export function buildFixture(name = '1', nowSec = Math.floor(Date.now() / 1000)) {
  // The conversation `app_get chat` pages through; an ask answered by the fixture is added to it.
  const withChat = (built, rows) => ({ ...built, chat: rows, make: { ...built.make, chat: chatMaker(rows) } });
  if (name === 'empty') {
    return withChat({ state: emptyState(nowSec), items: {}, make: { memory_graph: () => null } }, []);
  }
  if (name === 'calm') {
    // Nothing running and nothing waiting: the agent at rest (the notch's resting pill).
    const state = fixtureState(nowSec);
    return withChat({ state: { ...state, strip: { ...state.strip, live: [], needs_you: [] } }, items: fixtureItems(nowSec), make: { memory_graph: () => null } }, morning(nowSec));
  }
  if (name === 'long') {
    const state = longState(nowSec);
    return withChat({ state, items: {}, make: { ...longItems(), memory_graph: () => longGraph(400) } }, longChat(nowSec));
  }
  const state = fixtureState(nowSec);
  // The memory map, as `app_get memory_graph` would answer it once the core has one (graph.js).
  const graph = () => fixtureGraph() || graphFromState(state);
  return withChat({ state, items: fixtureItems(nowSec), make: { memory_graph: graph } }, morning(nowSec));
}

function nameParam() {
  try { return new URLSearchParams(globalThis.location?.search || '').get('name') || ''; } catch { return ''; }
}

// `?accent=<name>` starts the document with that accent, so Settings and the wizard show it chosen.
function accentParam() {
  try { return new URLSearchParams(globalThis.location?.search || '').get('accent') || ''; } catch { return ''; }
}

// The setup wizard's answers in design mode: synthetic, nothing is saved.
const PRESETS = [
  { id: 'professional', label: 'Professional', sample: 'Done. I moved the three invoices to Finance and renamed them by date.' },
  { id: 'friendly', label: 'Friendly', sample: 'All set! Your three invoices are in Finance now, named by date.' },
  { id: 'witty', label: 'Witty', sample: 'Invoices filed, named by date, and alphabetised for good measure. Well, dated.' },
  { id: 'calm', label: 'Calm', sample: "That's taken care of. The three invoices are in Finance, each named by its date." },
];
let voiceReady = false;
const AGENTS = [
  { name: 'desk-assistant', title: 'Desk assistant', description: 'Does hands-on tasks on your computer, like renaming files or filling a form, and asks before anything is submitted.', approval: 'risky', origin: 'builtin', on: false },
  { name: 'inbox-helper', title: 'Inbox helper', description: 'Drafts email replies in your voice and sends them only after you approve each one.', approval: 'always', origin: 'builtin', on: true },
  { name: 'researcher', title: 'Researcher', description: 'Researches a question on the web and answers with sources you can check.', approval: 'risky', origin: 'builtin', on: false },
];
// The accent is one setting for the wizard and Settings alike, as in the core: `shared.accent` is read and written by
// both (fixtureTransport points it at its document's settings).
const ACCENT_NAMES = ['teal', 'violet', 'blue', 'amber', 'rose', 'lime'];
function setupAnswer(f, emitLater, shared = { accent: 'teal' }) {
  const base = { agent_name: 'Personal Agent', personality: 'friendly', personality_custom: '', voice: '',
    mic_mode: 'push_to_talk', provider: '', model: '', has_key: false, setup_done: false, setup_step: 1, presets: PRESETS,
    accent: shared.accent, accents: ACCENT_NAMES };
  switch (f.op) {
    case 'state': case 'name': case 'voice': return { ...base, ...(f.name ? { agent_name: f.name } : {}) };
    case 'accent': {
      if (!ACCENT_NAMES.includes(f.accent)) return { error: 'Pick one of the colours shown.' };
      shared.accent = f.accent;
      return { ...base, accent: f.accent };
    }
    case 'preview': case 'personality': return { ...base, preview: f.preset === 'custom'
      ? `Your agent will talk like this: ${f.custom || '…'}` : (PRESETS.find(p => p.id === f.preset) || PRESETS[1]).sample };
    case 'voice_install': {
      // Design mode plays the real install's progress lines, then reports it done.
      const lines = ['Downloading the speech-to-text model (small-q5_1)', 'Installing Piper', 'Downloading the default voice (en_US-libritts_r-medium)'];
      lines.forEach((line, i) => emitLater({ role: 'setup', op: 'voice_progress', line }, 900 * (i + 1)));
      emitLater({ role: 'setup', op: 'voice_installed', ok: true }, 900 * (lines.length + 1), () => { voiceReady = true; });
      return { ok: true, running: true };
    }
    case 'voices': return { installed: voiceReady, voices: [
      { id: 'en_US-libritts_r-medium', label: 'LibriTTS', accent: 'American', gender: 'mixed', installed: true },
      { id: 'en_US-amy-medium', label: 'Amy', accent: 'American', gender: 'female', installed: true },
      { id: 'en_GB-alan-medium', label: 'Alan', accent: 'British', gender: 'male', installed: false }] };
    case 'voice_sample': return { ok: false, error: 'Samples play in the app, not in design mode.' };
    case 'providers': return { providers: [
      { id: 'openrouter', label: 'OpenRouter', needs_key: true, hint: 'sk-or-…', has_key: false },
      { id: 'anthropic', label: 'Anthropic', needs_key: true, hint: 'sk-ant-…', has_key: false },
      { id: 'openai', label: 'OpenAI', needs_key: true, hint: 'sk-…', has_key: false },
      { id: 'ollama', label: 'Ollama (local)', needs_key: false, hint: '', has_key: false }] };
    case 'provider_test': return f.key ? { ok: true, models: ['example/model-large', 'example/model-small'], default_model: 'example/model-large' }
      : { ok: false, error: 'Paste your key first.' };
    case 'provider_save': return { ...base, provider: f.provider, model: f.model };
    case 'permissions': return { permissions: [
      { id: 'microphone', title: 'Microphone', why: 'So you can talk to it with push-to-talk. Audio stays on this computer.' },
      { id: 'accessibility', title: 'Accessibility', why: 'So it can click and type in apps for you, after you approve.' },
      { id: 'screen', title: 'Screen Recording', why: 'So it can see the window it is working in. Nothing is uploaded unless a task needs it.' }] };
    case 'pair': return { error: 'Pairing needs the running agent.' };
    case 'finish': return { ...base, setup_done: true, suggestion: 'Open the Downloads folder and tell me the three biggest files.' };
    default: return { ok: true };
  }
}

export async function fixtureTransport(name = '1') {
  let frameCb = () => {};
  const listeners = new Set();
  const built = buildFixture(name);
  let state = built.state;
  const greeted = nameParam();
  if (greeted) {
    state = { ...state, health: { ...state.health, settings: { ...state.health.settings, agent_name: greeted } } };
  }
  const seeded = accentParam();
  if (ACCENT_NAMES.includes(seeded)) {
    state = { ...state, health: { ...state.health, settings: { ...state.health.settings, accent: seeded } } };
  }
  const agentName = () => state.health?.settings?.agent_name || 'Personal Agent';

  const later = fn => setTimeout(fn, DELAY);
  const emit = frame => {
    frameCb(frame);
    for (const fn of listeners) fn(frame);
  };
  const push = keys => {
    const data = {};
    for (const k of keys) data[k] = state[k];
    emit({ role: 'app_delta', data });
  };
  const strip = patch => { state = { ...state, strip: { ...state.strip, ...patch } }; };
  const dropNeed = id => strip({ needs_you: state.strip.needs_you.filter(n => n.id !== id) });
  const secNow = () => Math.floor(Date.now() / 1000);
  const settings = patch => { state = { ...state, health: { ...state.health, settings: { ...state.health.settings, ...patch } } }; };
  // The wizard's accent and Settings' accent are the same value, as in the core.
  const accentLink = {
    get accent() { return state.health?.settings?.accent || 'teal'; },
    set accent(value) { settings({ accent: value }); },
  };

  // voice_set and the voice_* settings: that voice becomes the live one, with its sound and these changes.
  function setVoice(id, changes) {
    const s = state.health.settings;
    const row = (s.voices || []).find(v => v.id === id);
    if (!row) return { ok: false, message: 'That voice is not installed.' };
    const p = { ...row.profile };
    for (const [k, v] of Object.entries(changes)) if (v !== undefined && v !== null && v !== '') p[k] = v;
    const voices = s.voices.map(v => (v.id === id ? { ...v, current: true, profile: p } : { ...v, current: false }));
    settings({ voice: id, voice_speed: p.speed, voice_expressiveness: p.expressiveness, voice_pause: p.pause, voices });
    const said = { low: 'steady', normal: 'natural', high: 'lively' }[p.expressiveness] || 'natural';
    return { ok: true, message: `${agentName()} speaks with ${row.label} from the next sentence: ${Number(p.speed).toFixed(2)}×, ${said} expression, ${p.pause} pauses.`, keys: ['health'] };
  }

  // A reply the way the core sends one: the whole text so far every 100 ms, then one final frame.
  // The strip lists the turn as `turn:<id>`; the reply frames and app_done name the bare id.
  function streamReply(turn, text, asked) {
    const words = text.split(' ');
    let n = 0;
    const tick = () => {
      n = Math.min(words.length, n + 3);
      const final = n >= words.length;
      emit({ role: 'app_reply', turn, text: words.slice(0, n).join(' '), final, origin: 'app' });
      if (!final) { setTimeout(tick, 100); return; }
      strip({ live: state.strip.live.filter(l => l.id !== `turn:${turn}`) });
      push(['strip']);
      // What the session now holds, as the next `app_get chat` reads it.
      if (built.chat) {
        const at = secNow();
        built.chat.push({ n: built.chat.length, role: 'user', text: asked, at: at - 2, origin: 'app', turn },
          { n: built.chat.length + 1, role: 'assistant', text, at, origin: 'app', turn });
      }
    };
    setTimeout(tick, 900);
  }

  function act(f) {
    const t = f.target;
    switch (f.action) {
      case 'ask': {
        const turn = `app-${Date.now().toString(36)}`;
        strip({ live: [{ id: `turn:${turn}`, kind: 'turn', title: f.text, step: 'Thinking', started: secNow(), steps_done: 0, steps_total: 0, can_stop: true }, ...state.strip.live] });
        const pick = state.today?.next?.line;
        streamReply(turn, /next/i.test(f.text) && pick
          ? `${pick}. ${state.today.next.why || ''} After that, Sam's edits to the Acme home page are small enough to fit before lunch.`.replace(/\s+/g, ' ').trim()
          : `This is design mode answering "${f.text}". With the core running, your model answers here and, if spoken replies are on, aloud.`, f.text);
        return { ok: true, message: `Sent to ${agentName()}.`, turn, keys: ['strip'] };
      }
      case 'approve': dropNeed(t); return { ok: true, message: 'Allowed once.', keys: ['strip'] };
      case 'deny': dropNeed(t); return { ok: true, message: 'Denied.', keys: ['strip'] };
      case 'answer': {
        if (!state.strip.needs_you.some(n => n.id === t)) return { ok: false, message: 'That question is no longer open.' };
        if (!String(f.answer || '').trim()) return { ok: false, message: 'Answer it first.' };
        dropNeed(t);
        return { ok: true, message: `Answered: ${f.answer}.`, keys: ['strip'] };
      }
      case 'stop': {
        strip({ live: state.strip.live.filter(l => l.id !== t) });
        return { ok: true, message: 'Stopped.', keys: ['strip'] };
      }
      case 'end_task':
        strip({ live: state.strip.live.filter(l => l.id !== `task:${t}` && l.id !== t) });
        return { ok: true, message: 'Task ended.', undo: `end_task:${t}`, keys: ['strip'] };
      case 'undo_end_task':
        return { ok: true, message: 'Kept: the task goes on.', keys: ['strip'] };
      case 'reminder_done':
      case 'reminder_snooze': {
        const done = f.action === 'reminder_done';
        if (!state.today.reminders.some(r => r.id === t)) return { ok: false, message: "There's no such reminder." };
        const minutes = Number(f.minutes) || 10;
        state = { ...state, today: { ...state.today, reminders: state.today.reminders.map(r => (r.id === t ? { ...r, state: done ? 'done' : 'upcoming', when: done ? r.when : secNow() + minutes * 60 } : r)) } };
        return { ok: true, message: done ? 'Done.' : `I'll remind you again in ${minutes} minutes.`, keys: ['today'] };
      }
      case 'today3_done': {
        const n = Number(t);
        const rows = state.today.today3 || [];
        const row = rows.find(r => r.n === n);
        if (!row) return { ok: false, message: `There's no item ${n} on today's three.` };
        state = { ...state, today: { ...state.today, today3: rows.map(r => (r.n === n ? { ...r, done: true } : r)) } };
        return { ok: true, message: `Done: ${row.text}`, keys: ['today'] };
      }
      case 'setting_set': {
        if (f.key === 'autonomy') return { ok: false, message: "Autonomy is set when the core starts and can't be changed from here." };
        if (f.key === 'agent_name') {
          const words = String(f.value || '').replace(/\s+/g, ' ').trim();
          if (!words) return { ok: false, message: "The name can't be empty." };
          if (words.length > 40) return { ok: false, message: 'Keep the name under 40 characters.' };
          settings({ agent_name: words });
          return { ok: true, message: `The agent is called ${words} from now on.`, keys: ['health'] };
        }
        if (f.key === 'accent') {
          if (!ACCENT_NAMES.includes(f.value)) return { ok: false, message: `Pick one of: ${ACCENT_NAMES.join(', ')}.` };
          settings({ accent: f.value });
          return { ok: true, message: 'Accent set.', keys: ['health'] };
        }
        if (f.key === 'digest_times') {
          // As the core takes it: one "HH:MM", which moves only the afternoon digest.
          if (typeof f.value !== 'string' || !/^\d\d:\d\d$/.test(f.value)) return { ok: false, message: 'The afternoon digest is one time, like 15:00.' };
          const times = [...(state.health.settings.digest_times || [])];
          times[times.length >= 3 ? 1 : times.length] = f.value;
          settings({ digest_times: times });
          return { ok: true, message: `The afternoon digest is at ${f.value}.`, keys: ['health'] };
        }
        if (/^voice_(speed|expressiveness|pause)$/.test(f.key)) {
          const field = f.key.slice(6);
          const value = field === 'speed' ? Number(f.value) : f.value;
          return setVoice(state.health.settings.voice, { [field]: value });
        }
        settings({ [f.key]: f.value });
        return { ok: true, message: `${f.key.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase())} set.`, keys: ['health'] };
      }
      case 'voice_try': {
        // Design mode makes no sound: it answers as the core does after playing the line once.
        const row = (state.health.settings.voices || []).find(v => v.id === (t || state.health.settings.voice));
        if (!row) return { ok: false, message: 'That voice is not installed, so it can’t be played.' };
        return { ok: true, message: `${row.label}: 7.9 s of speech, made in 0.41 s.` };
      }
      case 'voice_set': return setVoice(t || state.health.settings.voice, { speed: f.speed, expressiveness: f.expressiveness, pause: f.pause });
      case 'memory_fix': return { ok: true, message: 'Corrected.' };
      case 'memory_remove': return { ok: true, message: 'Removed.' };
      default: return { ok: false, message: `Unknown action: ${f.action}` };
    }
  }

  return {
    onFrame(cb) { frameCb = cb; },
    onLink() {},
    listen(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    start() {
      if (name === 'offline') return false;
      // The greeting the core sends once a socket is authenticated: it carries the agent's name.
      later(() => { for (const fn of listeners) fn({ role: 'system', content: 'authed', agent_name: agentName() }); });
      return true;
    },
    send(f) {
      if (name === 'offline') return false;
      if (f.cmd === 'agents') later(() => emit({ role: 'agents', agents: AGENTS }));
      else if (f.cmd === 'agent_toggle') later(() => {
        const a = AGENTS.find(x => x.name === f.name);
        if (a) a.on = !!f.on;
        emit({ role: 'agents', agents: AGENTS, changed: a ? { name: a.name, on: a.on } : null });
      });
      else if (f.cmd === 'setup') later(() => emit({ role: 'setup', op: f.op, id: f.id, ...setupAnswer(f, (frame, ms, then) => setTimeout(() => { then?.(); emit(frame); }, ms), accentLink) }));
      else if (f.cmd === 'app_state') later(() => emit({ role: 'app_state', data: state }));
      else if (f.cmd === 'app_get') {
        later(() => {
          const data = built.items[f.what]?.[f.id] || built.make?.[f.what]?.(f.id) || null;
          emit({ role: 'app_item', what: f.what, id: f.id, data, ...(data ? {} : { error: f.what === 'memory_graph' ? 'The memory map is not available yet.' : 'Nothing is stored for this yet.' }) });
        });
      } else if (f.cmd === 'app_do') {
        later(() => {
          const { keys, ...res } = act(f);
          emit({ role: 'app_done', id: f.id, ...res });
          if (keys) push(keys);
        });
      }
      return true;
    },
  };
}
