// The app window: a rail of views, the view, and the strip (what the agent is doing, what needs you).
import React, { Suspense, lazy, useEffect, useRef, useState, useCallback } from 'react';
import { VIEWS, go, useNav, navStore, parseHash, viewForKey } from './nav.js';
import { useAppState, useLink, useStore } from './store.js';
import { useAssistantName } from './hooks.js';
import { hasTauri, socket } from './socket.js';
import Strip from './Strip.jsx';
import Palette from './Palette.jsx';
import { LinkState, Toasts } from './ui.jsx';
import { composeStore, focusComposer } from './ask.js';
import Mark from '../Mark.jsx';
import { TodayIcon, MemoryIcon, SettingsIcon, SidebarIcon, CommandIcon, LifeIcon, ChatIcon } from './appIcons.jsx';
import Today from './views/Today.jsx';
import Memory from './views/Memory.jsx';
import Settings from './views/Settings.jsx';
import Life from './views/Life.jsx';
import { STAGE_HASH, startsOnStage, stageShow, onStageWanted } from './stage/bus.js';
import { PaneBoundary } from '../panel/ErrorBoundary.jsx';
import VoiceCapsule from './VoiceCapsule.jsx';

// The stage (the orb, the cards it can show) is its own chunk: the views do not pay for it.
const Stage = lazy(() => import('./stage/Stage.jsx'));
// The chat draws cards and markdown: its own chunk too.
const Chat = lazy(() => import('./views/Chat.jsx'));

const ICON = { today: TodayIcon, chat: ChatIcon, life: LifeIcon, memory: MemoryIcon, settings: SettingsIcon };
const VIEW = { today: Today, chat: Chat, life: Life, memory: Memory, settings: Settings };
const STRIP_KEY = 'pa-strip';

function readStrip() {
  try { return localStorage.getItem(STRIP_KEY) !== 'closed'; } catch { return true; }
}

function wantsPalette() {
  try { return new URLSearchParams(window.location.search).get('palette'); } catch { return null; }
}

function setWindowTitle(title) {
  if (typeof document !== 'undefined') document.title = title;
  if (!hasTauri()) return;
  import('@tauri-apps/api/window')
    .then(({ getCurrentWindow }) => getCurrentWindow().setTitle(title))
    .catch(() => {});
}

// Where a bare Space or "/" must be left alone: typing, and any control that
// Space itself presses.
export function ownsKey(target, key) {
  const tagName = target?.tagName;
  if (tagName === 'INPUT' || tagName === 'TEXTAREA' || tagName === 'SELECT' || target?.isContentEditable) return true;
  if (key !== ' ') return false;
  if (tagName === 'BUTTON' || tagName === 'A' || tagName === 'SUMMARY') return true;
  const role = target?.getAttribute?.('role');
  return role === 'button' || role === 'radio' || role === 'option' || role === 'checkbox';
}

function Rail({ view, off = false, stage = false, onStage, onView }) {
  const needs = useAppState(d => d.strip?.needs_you?.length || 0);
  const name = useAssistantName();
  return (
    <nav className="rail" aria-label="Views">
      {onStage ? (
        <button
          type="button"
          className={`rail-btn rail-home${stage ? ' rail-on' : ''}`}
          aria-current={stage ? 'page' : undefined}
          aria-label={name}
          aria-keyshortcuts="Meta+0"
          disabled={off}
          onClick={onStage}
        >
          <Mark size={24} />
          <span className="rail-tip" aria-hidden="true">{name}<kbd>⌘0</kbd></span>
        </button>
      ) : (
        <div className="rail-mark" aria-hidden="true"><Mark size={24} /></div>
      )}
      <ul className="rail-list">
        {VIEWS.map(v => {
          const Icon = ICON[v.id];
          const current = v.id === view && !stage;
          const badge = v.id === 'today' ? needs : 0;
          return (
            <li key={v.id}>
              <button
                type="button"
                className={`rail-btn${current ? ' rail-on' : ''}`}
                aria-current={current ? 'page' : undefined}
                aria-label={`${v.label}${badge ? `, ${badge} waiting` : ''}`}
                aria-keyshortcuts={`Meta+${v.key}`}
                disabled={off}
                onClick={() => (onView ? onView(v.id) : go(v.id))}
              >
                <Icon />
                {badge > 0 && <i className="rail-badge" aria-hidden="true" />}
                <span className="rail-tip" aria-hidden="true">{v.label}<kbd>⌘{v.key}</kbd></span>
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

export default function Shell() {
  const { view } = useNav();
  const { has } = useLink();
  const [stripOpen, setStripOpen] = useState(readStrip);
  // `?palette=dan` opens the palette on a query once (design work, screenshots).
  const seed = useRef(typeof window !== 'undefined' ? wantsPalette() : null);
  const [palette, setPalette] = useState(seed.current !== null);
  const composeKey = useStore(composeStore, s => s.key);
  const name = useAssistantName();
  // The stage is the default screen; a deep link to a view wins.
  const [onStage, setOnStage] = useState(() => (typeof window === 'undefined' ? true : startsOnStage(window.location?.hash)));
  const stageRef = useRef(onStage);
  stageRef.current = onStage;
  const label = onStage ? name : VIEWS.find(v => v.id === view)?.label || 'Today';
  const showStage = useCallback(() => {
    setOnStage(true);
    try { window.history.replaceState(null, '', STAGE_HASH); } catch {}
  }, []);
  const showView = useCallback((id, sel = '', opts) => {
    setOnStage(false);
    go(id, sel, opts);
  }, []);
  // The agent asked the stage to show something while another view was up.
  useEffect(() => onStageWanted(showStage), [showStage]);
  // From the palette, "Go to" means the full view even when the stage is up.
  const paletteNav = useRef(null);
  const closePalette = useCallback(() => {
    seed.current = null;
    setPalette(false);
    if (!stageRef.current) return;
    const before = navStore.getState();
    paletteNav.current = before;
    setTimeout(() => {
      const after = navStore.getState();
      if (paletteNav.current === before && (after.view !== before.view || after.sel !== before.sel)) setOnStage(false);
    }, 0);
  }, []);

  const toggleStrip = useCallback(() => {
    setStripOpen(open => {
      try { localStorage.setItem(STRIP_KEY, open ? 'closed' : 'open'); } catch {}
      return !open;
    });
  }, []);

  // The stage is the agent itself: its name alone, not "<name> · <name>".
  useEffect(() => { setWindowTitle(onStage ? name : `${name} · ${label}`); }, [name, label, onStage]);

  // Something asked for the composer (Space, "/", an empty state's action):
  // the strip has to be there to hold it (the chat holds its own).
  useEffect(() => { if (composeKey > 0 && !stageRef.current && navStore.getState().view !== 'chat') setStripOpen(true); }, [composeKey]);
  // Today's "2 things need you" asks for the strip, where approvals are answered (Today.jsx showNeeds).
  useEffect(() => {
    const open = () => setStripOpen(true);
    window.addEventListener('pa-needs-show', open);
    return () => window.removeEventListener('pa-needs-show', open);
  }, []);

  useEffect(() => {
    const onKey = e => {
      if (e.defaultPrevented) return;
      if (!e.metaKey && !e.ctrlKey && !e.altKey && (e.key === ' ' || e.key === '/')) {
        if (ownsKey(e.target, e.key) || document.querySelector('.pal-veil')) return;
        e.preventDefault();
        focusComposer();
        return;
      }
      if (!e.metaKey || e.altKey || e.ctrlKey) return;
      // ⌘1-⌘4 and ⌘J (Chat): a view. Every other letter is left alone (⌘K below, and the Edit menu's).
      const keyed = !e.shiftKey && /^[1-9a-z]$/i.test(e.key) ? viewForKey(e.key) : null;
      if (keyed) {
        e.preventDefault();
        // On the stage a view is shown as a panel beside the orb; the rail still opens it in full.
        if (stageRef.current) stageShow({ kind: 'view', id: keyed.id });
        else go(keyed.id);
      } else if (e.key === '0' && !e.shiftKey) {
        e.preventDefault();
        showStage();
      } else if (e.key === '\\') {
        e.preventDefault();
        toggleStrip();
      } else if (e.key === 'k' || e.key === 'K') {
        e.preventDefault();
        setPalette(p => !p);
      }
    };
    const onHash = () => {
      if (startsOnStage(window.location.hash)) { setOnStage(true); return; }
      setOnStage(false);
      navStore.patch(parseHash(window.location.hash));
    };
    // The user is looking now: that is what moves "while you were away" forward.
    const onFocus = () => socket.seen();
    window.addEventListener('keydown', onKey);
    window.addEventListener('hashchange', onHash);
    window.addEventListener('focus', onFocus);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('hashchange', onHash);
      window.removeEventListener('focus', onFocus);
    };
  }, [toggleStrip, showStage]);

  // No document at all: one state for the whole window, not five half-empty views.
  if (!has) {
    return (
      <div className="shell shell-bare">
        <Rail view={view} off />
        <main className="main main-bare" aria-label={name}>
          <LinkState full />
        </main>
      </div>
    );
  }

  const Current = VIEW[view] || Today;
  if (onStage) {
    return (
      <div className="shell shell-stage">
        <Rail view={view} stage onStage={showStage} onView={showView} />
        <main className="main" aria-label={name}>
          <div className="main-tools">
            <button type="button" className="tool-btn" onClick={() => setPalette(true)} aria-label="Open the command palette" title="Command palette (⌘K)" aria-keyshortcuts="Meta+K">
              <CommandIcon /><span>K</span>
            </button>
          </div>
          <PaneBoundary what="The stage">
            <Suspense fallback={<div className="stage" />}>
              <Stage onLeave={home => showView(home.view, home.sel)} />
            </Suspense>
          </PaneBoundary>
        </main>
        {palette && <PaneBoundary what="The palette" onClose={closePalette}><Palette onClose={closePalette} initialQuery={seed.current || ''} onStage /></PaneBoundary>}
        <Toasts />
      </div>
    );
  }
  return (
    <div className={`shell${stripOpen ? '' : ' shell-nostrip'}`}>
      <Rail view={view} onStage={showStage} onView={showView} />
      <main className="main" aria-label={label} data-view={view}>
        <div className="main-tools">
          <button type="button" className="tool-btn" onClick={() => setPalette(true)} aria-label="Open the command palette" title="Command palette (⌘K)" aria-keyshortcuts="Meta+K">
            <CommandIcon /><span>K</span>
          </button>
          <button type="button" className="tool-btn" onClick={toggleStrip} aria-label={stripOpen ? 'Hide the side strip' : 'Show the side strip'} title={`${stripOpen ? 'Hide' : 'Show'} the side strip (⌘\\)`} aria-pressed={stripOpen} aria-keyshortcuts="Meta+\">
            <SidebarIcon />
          </button>
        </div>
        {/* One view that throws costs that view, not the window: the rail, the strip and the
            composer stay. Keyed by view, so going to another view and back tries it again. */}
        <PaneBoundary key={view} what={label}>
          {view === 'chat' ? <Suspense fallback={<div className="view" />}><Current /></Suspense> : <Current />}
        </PaneBoundary>
        <VoiceCapsule onOpen={showStage} micOnly={view === 'chat'} />
      </main>
      {stripOpen && <PaneBoundary what="The strip"><Strip /></PaneBoundary>}
      {palette && <PaneBoundary what="The palette" onClose={closePalette}><Palette onClose={closePalette} initialQuery={seed.current || ''} /></PaneBoundary>}
      <Toasts />
    </div>
  );
}
