// The stage: the agent's main screen (the window calls it by the agent's name, assistant.js).
//
// One orb, always there, always whole, and a screen that arranges itself around
// it. When nothing is happening the orb is alone with the time and, when
// something truly needs you now, one small line under it (home.js: anything more
// is your choice in Settings). When you or the agent speak, a few small lines
// appear under it (yours dim, the agent's brighter) and the dots take the colour
// of what is happening, with one small word that says it. When there is something
// to see, it takes the room beside the orb, for a while: everything there has a
// clock (scenes.js "Clocks") and leaves by itself unless you pin it. All of it is laid
// out by layout.js from the stage's size and scene; all of it moves with
// transforms.
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { currentAccent, subscribeAccent } from '../../accent.js';
import { appStore, useAppState, useLink, useStore } from '../store.js';
import { useAssistantName, useNow } from '../hooks.js';
import { navStore } from '../nav.js';
import { ask, composeStore } from '../ask.js';
import { hasTauri } from '../socket.js';
import { extractCards, mayHaveCards, stripCardFences } from '../../cards.js';
import Orb from './orb/Orb.jsx';
import { inQuietHours, stateWord } from './orb/states.js';
import { inkOf } from './orb/palette.js';
import { stageSignals } from './signals.js';
import { sceneStore, stageDo, stageShow } from './bus.js';
import { sceneOf, panelKey, isThatsAll, nextExpiry } from './scenes.js';
import { solve, statusAt } from './layout.js';
import { isCoreCheck } from '../health.js';
import { voiceStore, feedVoice } from './voice.js';
import { lingerMs, fullReplyTarget } from './transcript.js';
import Transcript from './Transcript.jsx';
import { Caption, WorkChips, HealthPill } from './Caption.jsx';
import { liveCaption, healthPill } from './caption.js';
import { startFeed, pushToTalk } from './feed.js';
import { glanceables, statusLine, worldKey } from './glance.js';
import { homeStore, homeGlance } from './home.js';
import { Panel, NeedPanel, NeedDone, panelTitle, stageNeeds } from './Panels.jsx';
import DevDrawer from './DevDrawer.jsx';
import { recallStore } from '../recall.js';
import { graphStore } from '../views/brain/store.js';
import { kindColor } from '../views/brain/model.js';
import { innerStore, takeRecall, stateGraph, startRing, endPlan, planView, recallLabelOf, activityOf } from './inner.js';
import './stage.css';

const useIsoLayoutEffect = typeof window !== 'undefined' && window.document?.createElement && !globalThis.process?.versions?.node ? useLayoutEffect : useEffect;
const HOLD_MS = 240;
const AWAKE_MS = 90000;
const DEFAULT_SIZE = { w: 1116, h: 760 };
// The name of what the agent just recalled sits just over the circle the orb keeps (layout.js ORB_REACH), under the chips.
const RECALL_REACH = 1.27;
const RECALL_TOP = 64;

// The user is reading a panel: its clock starts again, at most this often.
const TOUCH_EVERY_MS = 5000;
// The cards of a reply already put on the stage, by turn: a card that left (its clock, its ×) never comes back
// on a return to the stage while the same reply is still the last one.
const shownCards = Object.assign(new Set(), { turn: 0 });

const typing = t => t?.tagName === 'INPUT' || t?.tagName === 'TEXTAREA' || t?.tagName === 'SELECT' || !!t?.isContentEditable;
const paletteUp = () => !!document.querySelector('.pal-veil');

// The accent colour (src/accent.js): the orb and its status word re-read their colours when it changes.
function useAccent() {
  const [accent, setAccent] = useState(currentAccent);
  useEffect(() => subscribeAccent(setAccent), []);
  return accent;
}

function useTheme() {
  const read = () => (typeof document !== 'undefined' && document.documentElement.dataset.theme === 'light' ? 'light' : 'dark');
  const [theme, setTheme] = useState(read);
  useEffect(() => {
    if (typeof MutationObserver === 'undefined') return undefined;
    const mo = new MutationObserver(() => setTheme(read()));
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => mo.disconnect();
  }, []);
  return theme;
}

// One thing worth a glance, at its place on the ring. A slot with nothing to say draws nothing.
function Glance({ slot, item, onOpen }) {
  if (!item) return null;
  const x = slot.side === 'left' ? slot.x - slot.w : slot.side === 'center' ? slot.x - slot.w / 2 : slot.x;
  const style = { transform: `translate3d(${x}px, ${slot.y}px, 0) translateY(-50%)`, width: slot.w };
  return (
    <div className={`glance glance-${slot.side} glance-${slot.id}${item.accent ? ' glance-accent' : ''}`} style={style}>
      <button type="button" className="glance-main" onClick={() => onOpen(item.open)}>
        <span className="glance-label">{item.label}</span>
        <span className="glance-figure">
          <span className="glance-value num" title={typeof item.value === 'string' && item.value.length > 40 ? item.value : undefined}>{item.value}</span>
        </span>
        {item.sub && <span className="glance-sub num">{item.sub}</span>}
      </button>
    </div>
  );
}

function Composer({ rect, open, seed, onClose, onSent }) {
  const name = useAssistantName();
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const field = useRef(null);
  const seen = useRef(0);
  useEffect(() => {
    if (!open) return;
    if (seed.n !== seen.current) { seen.current = seed.n; setText(t => t + seed.text); }
    field.current?.focus({ preventScroll: true });
  }, [open, seed]);
  const send = async e => {
    e.preventDefault();
    const words = text.trim();
    if (!words || busy) return;
    setBusy(true);
    setNote('');
    const res = await ask(words);
    setBusy(false);
    if (res.ok) { setText(''); onSent(words); } else setNote(res.message || `That did not reach ${name}.`);
  };
  const style = { width: rect.w, transform: `translate3d(${rect.x}px, ${rect.y}px, 0)` };
  return (
    <form className={`stage-composer${open ? ' stage-composer-open' : ''}`} style={style} onSubmit={send} aria-hidden={!open}>
      <input
        ref={field}
        className="stage-ask"
        value={text}
        tabIndex={open ? 0 : -1}
        onChange={e => { setText(e.target.value); if (note) setNote(''); }}
        onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onClose(); } }}
        onBlur={() => { if (!text.trim()) onClose(); }}
        placeholder="Ask anything"
        aria-label={`Ask ${name} anything`}
        autoComplete="off"
        spellCheck={false}
      />
      <span className="stage-ask-hint" aria-hidden="true">{busy ? 'Sending' : '↵'}</span>
      {note && <span className="note note-bad stage-ask-note" role="alert">{note}</span>}
    </form>
  );
}

// A headline the agent set on the stage (`app_show` with what "text"): beside the orb, its line and its
// smaller line. With panels open it sits small in the band under the orb, while nobody is talking.
function Headline({ text, rect, band = false }) {
  if (!text || !rect) return null;
  const style = band
    ? { width: rect.w, height: rect.h, transform: `translate3d(${rect.x}px, ${rect.y}px, 0)` }
    : { width: rect.w, transform: `translate3d(${rect.x}px, ${rect.y + rect.h / 2}px, 0) translateY(-50%)` };
  return (
    <div className={`stage-headline${band ? ' stage-headline-band' : ''}`} key={text.line} style={style} aria-live="polite">
      <h2 className="stage-headline-line">{text.line}</h2>
      {text.sub && <p className="stage-headline-sub">{text.sub}</p>}
    </div>
  );
}

// The name of the first thing the agent just recalled (stage/inner.js), small and quiet over the orb, for a moment,
// with a dot in the Brain's colour for its kind. It fades out where it stood.
export function RecallLabel({ label, orb, theme }) {
  const [last, setLast] = useState(label);
  useEffect(() => { if (label) setLast(label); }, [label]);
  const shown = label || last;
  if (!shown || !orb) return null;
  const y = Math.max(RECALL_TOP, orb.cy - orb.r * RECALL_REACH);
  return (
    <p key={shown.seq} className={`stage-recall${label ? ' stage-recall-on' : ''}`} style={{ transform: `translate3d(${orb.cx}px, ${y}px, 0) translate(-50%, -100%)` }} aria-hidden="true">
      <i style={{ color: kindColor(shown.kind, theme) }} /><span>{shown.text}</span>
    </p>
  );
}

export default function Stage({ onLeave }) {
  const ref = useRef(null);
  const [size, setSize] = useState(DEFAULT_SIZE);
  const state = useStore(sceneStore, s => s);
  const voice = useStore(voiceStore, s => s);
  const { link, error } = useLink();
  // The line's health (the pill) and the newest reply of any live turn (the caption's last words).
  const line = useStore(appStore, s => ({ linkUp: !!s.linkUp, downAt: s.downAt || 0 }));
  const lastReply = useStore(appStore, s => s.reply || null);
  const data = useAppState(d => d);
  const name = useAssistantName();
  const theme = useTheme();
  const accent = useAccent();
  const now = useNow(20);
  const [seed, setSeed] = useState({ text: '', n: 0 });
  const [awakeAt, setAwakeAt] = useState(() => Date.now());
  const [entered, setEntered] = useState('');
  const [, retick] = useState(0);
  const inner = useStore(innerStore, s => s);

  useEffect(() => { startFeed(); startRing(); }, []);

  // The agent recalled memories (the Brain's recall ids, recall.js): one moment on the orb. Only what arrives while the
  // stage is up plays; the Brain's graph names them when it was loaded, else the document's own titles and names.
  useEffect(() => {
    let seen = recallStore.getState().seq;
    return recallStore.subscribe(() => {
      const { seq, ids } = recallStore.getState();
      if (seq === seen) return;
      seen = seq;
      takeRecall(ids, Date.now(), graphStore.getState().graph || stateGraph(appStore.getState().data));
    });
  }, []);
  // The recalled thing's name leaves by itself, and so does a plan's ring after its turn.
  const recallLabel = recallLabelOf(inner.recall, Date.now());
  const plan = planView(inner.plan, Date.now());
  const wakeAt = Math.min(recallLabel ? inner.recall.labelUntil : Infinity, plan.until || Infinity);
  useEffect(() => {
    if (!Number.isFinite(wakeAt)) return undefined;
    const t = setTimeout(() => retick(n => n + 1), Math.max(0, wakeAt - Date.now()) + 20);
    return () => clearTimeout(t);
  }, [wakeAt]);

  useIsoLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const read = () => {
      const w = el.clientWidth;
      const h = el.clientHeight;
      if (w > 0 && h > 0) setSize(s => (s.w === w && s.h === h ? s : { w, h }));
    };
    read();
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const strip = data.strip;
  const live = strip?.live || [];
  const needs = useMemo(() => stageNeeds(strip?.needs_you), [strip?.needs_you]);
  const scene = sceneOf(state);

  // Needs: what is already waiting when the stage opens waits on the line under the orb; an approval that
  // arrives later comes forward (scenes.js 'needs'). A question never does by itself.
  const firstNeeds = useRef(true);
  useEffect(() => {
    if (!strip) return;
    stageDo({ type: 'needs', items: needs, focus: !firstNeeds.current });
    firstNeeds.current = false;
  }, [needs, strip]);

  // Talk: the conversation holds the stage while it runs and a little after.
  useEffect(() => {
    const active = voice.phase !== 'idle' && voice.phase !== 'error';
    if (active) { stageDo({ type: 'talk', on: true }); return undefined; }
    if (!sceneStore.getState().talking) return undefined;
    const t = setTimeout(() => stageDo({ type: 'talk', on: false }), voice.phase === 'error' ? 6000 : lingerMs(voice.reply));
    return () => clearTimeout(t);
  }, [voice.phase, voice.turn, voice.reply]);
  useEffect(() => {
    if (voice.phase !== 'error') return undefined;
    const t = setTimeout(() => feedVoice({ k: 'settle' }), 6000);
    return () => clearTimeout(t);
  }, [voice.phase]);

  // A new turn of the user's (speaking, or typing on the stage): what the agent put up for the last one steps back.
  // A turn from elsewhere (the phone's) arrives as its reply and puts nothing away.
  const lastTurn = useRef(voice.turn);
  useEffect(() => {
    if (voice.turn === lastTurn.current) return;
    lastTurn.current = voice.turn;
    if (voice.phase === 'listening' || voice.phase === 'transcribing' || voice.phase === 'thinking') stageDo({ type: 'turn' });
  }, [voice.turn, voice.phase]);

  // "That's all."
  useEffect(() => { if (isThatsAll(voice.heard)) stageDo({ type: 'calm' }); }, [voice.heard]);

  // Whatever's clock runs out leaves by itself: a ttl, the agent's default after the talk, the user's own after they stop reading.
  const expiry = nextExpiry(state);
  useEffect(() => {
    if (!expiry) return undefined;
    const t = setTimeout(() => stageDo({ type: 'expire' }), Math.max(0, expiry - Date.now()) + 30);
    return () => clearTimeout(t);
  }, [expiry]);

  // The user went to a view: the stage they come back to is calm (what they pinned waits for them).
  useEffect(() => () => { stageDo({ type: 'leave' }); }, []);

  // A need the user answered stays in front for a moment while it is carried out.
  const held = state.held;
  useEffect(() => {
    if (!held) return undefined;
    const t = setTimeout(() => stageDo({ type: 'need-release' }), 1800);
    return () => clearTimeout(t);
  }, [held]);

  // The world moved (something new needs the user): one soft pulse, no words.
  const world = worldKey(data);
  const lastWorld = useRef(world);
  const [ambient, setAmbient] = useState(0);
  useEffect(() => {
    if (world === lastWorld.current) return;
    const first = lastWorld.current === '';
    lastWorld.current = world;
    if (!first) setAmbient(n => n + 1);
  }, [world]);

  // A card in the reply is something to see: it takes the stage as soon as it is whole, as the agent's, on its clock.
  useEffect(() => {
    if (!voice.reply || !mayHaveCards(voice.reply)) return;
    // The conversation started over (a reset): its turns count from one again.
    if (voice.turn < shownCards.turn) shownCards.clear();
    shownCards.turn = voice.turn;
    const cards = extractCards(voice.reply);
    cards.forEach((card, i) => {
      const id = `t${voice.turn}-${i}`;
      if (shownCards.has(id)) return;
      shownCards.add(id);
      if (shownCards.size > 200) shownCards.delete(shownCards.values().next().value);
      stageShow({ kind: 'card', id, card, title: card.title || `From ${name}`, by: 'reply' });
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [voice.reply, voice.turn]);

  // The front panel decides what the embedded view has selected.
  const front = state.panels[0];
  const frontKey = front ? panelKey(front) : '';
  useEffect(() => {
    if (!front) return;
    if (front.kind === 'view') navStore.patch({ view: front.id });
    setEntered(frontKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [frontKey]);

  // Quiet hours put the orb to sleep only while nobody is at the window.
  const settings = data.health?.settings;
  const quiet = inQuietHours(settings?.quiet_hours, new Date(now * 1000).getHours());
  const awake = Date.now() - awakeAt < AWAKE_MS;
  // Speaking or replying with no word of it for a minute is over (else the orb could stay on "speaking").
  useEffect(() => {
    const t = setInterval(() => feedVoice({ k: 'quiet' }), 30000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    if (!quiet) return undefined;
    let last = 0;
    const wake = () => { const t = Date.now(); if (t - last > 5000) { last = t; setAwakeAt(t); } };
    window.addEventListener('pointermove', wake, { passive: true });
    window.addEventListener('keydown', wake);
    const t = setInterval(() => retick(n => n + 1), 30000);
    return () => { window.removeEventListener('pointermove', wake); window.removeEventListener('keydown', wake); clearInterval(t); };
  }, [quiet]);

  const { orb: orbState, palette } = stageSignals({ link, voice, data, quiet, awake });
  // What kind of work: thinking swirls, a tool sends sparks round, the web turns meridians, the screen is scanned.
  const activity = activityOf({ orbState, phase: voice.phase, step: voice.step, live });
  // The voice's turn settled (spoken, answered, failed): its plan's ring may go. A phone turn ends by its final reply (socket.js).
  const busy = voice.phase !== 'idle' && voice.phase !== 'error' && voice.phase !== 'followup';
  const wasBusy = useRef(busy);
  useEffect(() => {
    if (wasBusy.current && !busy) endPlan(voice.replyTurn || '', Date.now());
    wasBusy.current = busy;
  }, [busy, voice.replyTurn]);
  const steps = voice.steps + live.reduce((n, l) => n + (Number(l.steps_done) || 0), 0);
  const streams = voice.phase === 'working' ? Math.max(1, live.length) : live.length;

  // The layout never depends on the orb's state: a colour change moves nothing.
  const frontKind = state.panels[0]?.kind || '';
  const aside = scene === 'needs-you' ? 'need' : scene === 'conversation' && state.text ? 'text' : '';
  const layout = useMemo(
    () => solve({ w: size.w, h: size.h, scene, panels: state.panels.length, wide: frontKind === 'view', aside }),
    [size.w, size.h, scene, state.panels.length, frontKind, aside],
  );

  const openComposer = useCallback((text = '') => {
    if (text) setSeed(s => ({ text, n: s.n + 1 }));
    stageDo({ type: 'composer', open: true });
  }, []);

  // Space or "/" anywhere in the window asks for the composer (Shell); here that is the stage's own line.
  const composeKey = useStore(composeStore, s => s.key);
  const firstKey = useRef(composeKey);
  useEffect(() => { if (composeKey !== firstKey.current) openComposer(); }, [composeKey, openComposer]);

  const open = useCallback(target => {
    if (!target) return;
    if (target.kind === 'need') {
      const s = sceneStore.getState();
      const id = s.docked[0] || needs[0]?.id;
      if (id) stageDo({ type: 'need-focus', id });
    } else stageShow(target);
  }, [needs]);

  // Keys: Esc steps back; a held Space talks, a tapped one asks; a letter starts a question.
  useEffect(() => {
    let holdTimer = 0;
    let talking = false;
    let spaceDown = false;
    const down = e => {
      if (e.defaultPrevented || paletteUp()) return;
      if (e.key === 'Escape') {
        if (typing(e.target) && !e.target.classList?.contains('stage-ask')) return;
        if (stageDo({ type: 'esc' })) e.preventDefault();
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return;
      if (e.key === ' ') {
        const t = e.target?.tagName;
        if (t === 'BUTTON' || t === 'A' || t === 'SUMMARY') return;
        e.preventDefault();
        e.stopPropagation();
        if (e.repeat || spaceDown) return;
        spaceDown = true;
        holdTimer = setTimeout(() => { talking = true; pushToTalk(true); }, HOLD_MS);
        return;
      }
      // A need in focus owns its own letters (Panels.jsx); otherwise a letter begins a question.
      if (sceneStore.getState().need) return;
      if (e.key.length === 1 && e.key !== '/' && /\S/.test(e.key)) {
        e.preventDefault();
        openComposer(e.key);
      }
    };
    const up = e => {
      if (e.key !== ' ' || !spaceDown) return;
      spaceDown = false;
      clearTimeout(holdTimer);
      if (talking) { talking = false; pushToTalk(false); } else if (!typing(e.target)) openComposer();
    };
    window.addEventListener('keydown', down, true);
    window.addEventListener('keyup', up, true);
    return () => {
      clearTimeout(holdTimer);
      if (talking) pushToTalk(false);
      window.removeEventListener('keydown', down, true);
      window.removeEventListener('keyup', up, true);
    };
  }, [openComposer]);

  // The user is reading a panel (the pointer over it, a scroll, a click): its clock starts again, every few seconds at most.
  const touchedAt = useRef(new Map());
  const touch = useCallback(key => {
    const t = Date.now();
    if (t - (touchedAt.current.get(key) || 0) < TOUCH_EVERY_MS) return;
    touchedAt.current.set(key, t);
    stageDo({ type: 'touch', key });
  }, []);

  // The calm home: the time, and only what the user turned on in Settings (home.js). What needs them is the line
  // under the orb.
  const home = useStore(homeStore, s => s);
  const g = useMemo(() => (data.today || data.strip ? homeGlance(glanceables(data, now), home) : {}), [data, now, home, name]);
  const down = (data.health?.checks || []).find(c => c && c.ok === false && isCoreCheck(c)) || null;
  const unset = useAppState(d => !!(d?.health?.model && !d.health.model.provider));
  const status = statusLine({ orbState, voice, live, link, error, needs: strip?.needs_you, down, unset });
  const ink = inkOf(palette, theme);
  const need = state.need ? needs.find(n => n.id === state.need) : null;
  const columns = layout.columns.length;
  const openPanels = state.panels.slice(0, columns);
  const chipPanels = state.panels.slice(columns);
  const away = (strip?.away || []).length;
  const chipsStyle = { transform: `translate3d(${layout.chips.x}px, ${layout.chips.y}px, 0)`, maxWidth: layout.chips.w };
  const label = `${stateWord(orbState, name)}${status.detail ? `: ${status.detail}` : ''}`;
  const showStatus = !!status.word;
  // The words under the orb: while anyone is talking, and a few seconds after (the talk flag lingers).
  const talkOn = scene !== 'calm' && (state.talking || (voice.phase !== 'idle' && voice.phase !== 'error'));
  // The whole reply lives in the Chat view, at its turn. With no window around the stage (a test, a bare
  // stage) it opens beside the orb instead.
  const fullReply = useCallback(() => {
    const v = voiceStore.getState();
    if (onLeave) { onLeave(fullReplyTarget(v)); return; }
    const text = stripCardFences(v.reply).trim();
    if (text) stageShow({ kind: 'reply', id: `t${v.turn}`, turn: v.turn, text, heard: v.heard });
  }, [onLeave]);
  // While work is in flight and nobody is talking, the band under the orb is the caption (caption.js): the word
  // and how long, what it is doing with its Stop, the last thing said. It takes the status word's place (its
  // headline is that word), and the chips of parallel work sit where the status word was. It never takes the band
  // from the talk, from a headline the agent put there, or from today's three.
  const caption = useMemo(() => liveCaption(live, lastReply), [live, lastReply]);
  const bandTaken = talkOn || ((scene === 'show' || scene === 'needs-you') && !!state.text) || (scene === 'calm' && !!g.three);
  const captionOn = !!caption.doing && !bandTaken;
  // `downAt` is the wall clock's (socket.js), so the pill reads the wall clock too; `now` above re-renders it.
  const pill = healthPill({ link, linkUp: line.linkUp, downAt: line.downAt, now: Date.now() });
  const openReply = useCallback(() => {
    if (onLeave) { onLeave({ view: 'chat', sel: caption.turn }); return; }
    const text = stripCardFences(lastReply?.text || '').trim();
    if (text) stageShow({ kind: 'reply', id: `r${caption.turn || 'last'}`, turn: caption.turn, text });
  }, [onLeave, caption.turn, lastReply]);
  const openWork = useCallback(() => open({ kind: 'view', id: 'chat' }), [open]);
  const chipInks = { work: inkOf('working', theme) };
  const openHealth = useCallback(() => open({ kind: 'view', id: 'settings' }), [open]);
  // Calm with today's three off: the band is empty, and the line sits just under the orb (layout.js statusAt).
  const statusRect = statusAt(layout, scene === 'calm' && !g.three && !captionOn);
  const statusStyle = { transform: `translate3d(${statusRect.x}px, ${statusRect.y}px, 0)`, width: statusRect.w, color: ink };

  return (
    <div className="stage" ref={ref} data-scene={scene} data-orb={orbState} data-palette={palette} data-work={activity || undefined}>
      <Orb state={orbState} orb={layout.orb} theme={theme} accent={accent} ambient={ambient} streams={streams} steps={steps} activity={activity} recall={inner.recall} plan={plan} ink={ink} onAsk={() => openComposer()} stageRef={ref} label={label} />
      <RecallLabel label={recallLabel} orb={layout.orb} theme={theme} />

      <div className={`stage-ring${scene === 'calm' ? ' stage-ring-on' : ''}`} aria-hidden={scene !== 'calm'}>
        {scene === 'calm' && layout.glance.map(slot => <Glance key={slot.id} slot={slot} item={g[slot.id]} onOpen={open} />)}
      </div>

      <Transcript voice={voice} rect={layout.band} on={talkOn} onFull={fullReply} />

      {captionOn && (
        <Caption
          caption={caption} status={status} rect={layout.band} ink={ink} onOpenReply={openReply} onOpenWork={openWork}
          chips={caption.said ? null : <WorkChips chips={caption.chips} inks={chipInks} onOpenWork={openWork} />}
        />
      )}
      {captionOn && caption.said && <WorkChips chips={caption.chips} rect={layout.status} inks={chipInks} onOpenWork={openWork} />}
      <HealthPill pill={pill} rect={layout.pill} onOpen={openHealth} />

      <p className={`stage-status${showStatus && !captionOn ? ' stage-status-on' : ''}${status.bad ? ' stage-status-bad' : ''}`} style={statusStyle} aria-hidden={!showStatus || captionOn}>
        {status.open ? (
          <button type="button" className="stage-status-btn" onClick={() => open(status.open)} tabIndex={showStatus && !captionOn ? 0 : -1}>
            <b>{status.word}</b>{status.detail && <span>{`${status.join}${status.detail}`}</span>}
          </button>
        ) : (
          <span className="stage-status-text"><b>{status.word}</b>{status.detail && <span>{`${status.join}${status.detail}`}</span>}</span>
        )}
      </p>

      {scene === 'conversation' && layout.aside?.kind === 'text' && <Headline text={state.text} rect={layout.aside} />}
      {(scene === 'show' || scene === 'needs-you') && !talkOn && <Headline text={state.text} rect={layout.band} band />}

      {openPanels.map((panel, i) => (
        <Panel
          key={panelKey(panel)}
          panel={panel}
          rect={layout.columns[i]}
          entering={entered === panelKey(panel)}
          onClose={() => stageDo({ type: 'close', key: panelKey(panel) })}
          onPin={() => stageDo({ type: 'pin', key: panelKey(panel) })}
          onTouch={touch}
          onFull={onLeave}
        />
      ))}

      {need && layout.aside?.kind === 'need' && (
        <NeedPanel
          key={need.id}
          item={need}
          rect={layout.aside}
          onLater={() => stageDo({ type: 'need-later' })}
          onDone={done => stageDo({ type: 'need-done', done })}
        />
      )}
      {!need && held && layout.aside?.kind === 'need' && <NeedDone key={`done-${held.id}`} done={held} rect={layout.aside} />}

      <div className="stage-chips" style={chipsStyle}>
        {chipPanels.map(panel => (
          <button key={panelKey(panel)} type="button" className="stage-chip" onClick={() => stageDo({ type: 'restore', key: panelKey(panel) })}>
            <span>{panelTitle(panel)}</span>
          </button>
        ))}
        {scene === 'show' && <button type="button" className="stage-chip stage-chip-quiet" onClick={() => stageDo({ type: 'calm' })}>That’s all <kbd className="stage-key">esc</kbd></button>}
      </div>

      {home.away && away > 0 && scene === 'calm' && !state.composer && (
        <button type="button" className="stage-chip stage-away-chip" style={{ transform: `translate3d(24px, ${size.h - 24 - 28}px, 0)` }} onClick={() => stageShow({ kind: 'away', id: 'away' })}>
          <span>While you were away</span><em className="num">{away}</em>
        </button>
      )}

      <Composer rect={layout.composer} open={state.composer} seed={seed} onClose={() => stageDo({ type: 'composer', open: false })} onSent={text => { feedVoice({ k: 'asked', text }); stageDo({ type: 'composer', open: false }); }} />
      {!state.composer && scene === 'calm' && (
        <p className="stage-hint" style={{ transform: `translate3d(${layout.composer.x + layout.composer.w / 2}px, ${layout.composer.y + 14}px, 0) translateX(-50%)` }} aria-hidden="true">
          <kbd className="stage-key">space</kbd> ask{hasTauri() ? ' · hold to talk' : ''}
        </p>
      )}

      {!hasTauri() && <DevDrawer />}
    </div>
  );
}
