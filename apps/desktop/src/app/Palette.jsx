// ⌘K: jump to a view, a memory file or a running task, run what is possible
// now, or just say it: anything that is not a command goes to the agent as typed.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { appStore } from './store.js';
import { socket } from './socket.js';
import { VIEWS, go } from './nav.js';
import { Marked, toast } from './ui.jsx';
import { quickVerb, rankCommands } from './logic.js';
import { ask } from './ask.js';
import { stageShow } from './stage/bus.js';
import { useAssistantName } from './hooks.js';
import { assistantName } from './assistant.js';

const RECENT_KEY = 'pa-palette-recent';
const RECENT_MAX = 5;

export function readRecent() {
  try {
    const list = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]');
    return Array.isArray(list) ? list.filter(r => r && r.label && r.act).slice(0, RECENT_MAX) : [];
  } catch { return []; }
}

// Newest first, one entry per label. Only jumps and things said to the agent
// are remembered: a "Stop" from an hour ago is not something to offer again.
export function pushRecent(list, cmd) {
  if (!cmd?.act || (cmd.act.kind !== 'go' && cmd.act.kind !== 'ask')) return list;
  const entry = { label: cmd.recentLabel || cmd.label, group: cmd.group, hint: cmd.act.kind === 'ask' ? '' : cmd.hint || '', act: cmd.act };
  return [entry, ...list.filter(r => r.label !== entry.label)].slice(0, RECENT_MAX);
}

export async function runCommand(cmd) {
  const a = cmd.act;
  if (!a) return;
  if (a.kind === 'go') go(a.view, a.sel || '');
  else if (a.kind === 'ask') {
    const res = await ask(a.text);
    toast(res.ok ? `Sent to ${assistantName()}.` : res.message || `That did not reach ${assistantName()}.`, { ok: res.ok });
  } else if (a.kind === 'stage') {
    stageShow(a.panel);
  } else if (a.kind === 'do') {
    const res = await socket.appDo(a.action, a.fields);
    toast(res.message || (res.ok ? 'Done.' : 'That did not go through.'), { ok: res.ok });
  }
}

// Other words the user might type for a view.
const VIEW_WORDS = {
  chat: 'conversation messages talk history reply said',
  life: 'life wins ideas sleep features today three',
  memory: 'remember facts knows notes brain',
  settings: 'voice name quiet hours health preferences',
};

const firstLine = text => String(text || '').split(/\s+##\s|\n/)[0].trim();

// Built when the palette opens (not subscribed): it is a snapshot to choose from.
export function buildCommands(data, query, recent = [], onStage = false, name = assistantName()) {
  const q = String(query || '').trim();
  const out = [];
  VIEWS.forEach(v => out.push({ id: `view:${v.id}`, group: 'Go to', label: v.label, hint: `⌘${v.key}`, keywords: VIEW_WORDS[v.id] || '', act: { kind: 'go', view: v.id } }));
  for (const item of data?.strip?.live || []) {
    if (item.can_stop) out.push({ id: `stop:${item.id}`, group: 'Do', label: `Stop ${firstLine(item.title)}`, act: { kind: 'do', action: 'stop', fields: { target: item.id } } });
  }
  out.push({ id: 'whats-next', group: 'Do', label: `Ask ${name} what’s next`, keywords: 'next plan', act: { kind: 'ask', text: "what's next?" } });
  // On the stage, "show" puts a thing beside the orb instead of leaving it.
  if (onStage) {
    VIEWS.forEach(v => { if (v.id !== 'settings') out.push({ id: `show:${v.id}`, group: 'Show', label: `Show ${v.label}`, hint: 'beside the orb', keywords: VIEW_WORDS[v.id] || '', act: { kind: 'stage', panel: { kind: 'view', id: v.id } } }); });
    out.push({ id: 'show:away', group: 'Show', label: 'Show while you were away', hint: 'beside the orb', act: { kind: 'stage', panel: { kind: 'away', id: 'away' } } });
  }
  const deep = [];
  for (const f of data?.memory?.files || []) {
    deep.push({ id: `memory:${f.id}`, group: 'Memory', label: f.title, hint: `${f.facts} facts`, act: { kind: 'go', view: 'memory', sel: f.id } });
  }

  if (!q) {
    const recents = recent.map((r, i) => ({ id: `recent:${i}`, group: 'Recent', label: r.label, hint: r.hint, act: r.act }));
    const seen = new Set(recents.map(r => r.label));
    return [...recents, ...out.filter(c => !seen.has(c.label))].slice(0, 40);
  }

  const hits = rankCommands([...out, ...deep], q).slice(0, 40);
  const said = { id: 'ask', group: 'Ask', label: `Ask ${name}: ${q}`, recentLabel: q, act: { kind: 'ask', text: q } };
  const verb = quickVerb(q);
  if (verb) return [{ ...said, id: 'verb', group: 'Ask', label: `${verb.label}: ${q.replace(/^\S+\s+/, '')}` }, ...hits];
  // A sentence is something to say, not something to find.
  const sentence = q.split(/\s+/).length >= 3 || /[?]$/.test(q);
  return sentence || hits.length === 0 ? [said, ...hits] : [...hits, said];
}

export default function Palette({ onClose, initialQuery = '', onStage = false }) {
  const [query, setQuery] = useState(initialQuery);
  const [at, setAt] = useState(0);
  const data = useRef(appStore.getState().data).current;
  const recent = useRef(readRecent()).current;
  const name = useAssistantName();
  const list = useMemo(() => buildCommands(data, query, recent, onStage, name), [data, query, recent, onStage, name]);
  const listRef = useRef(null);
  const active = Math.min(at, Math.max(0, list.length - 1));

  useEffect(() => {
    listRef.current?.querySelector?.('[aria-selected="true"]')?.scrollIntoView?.({ block: 'nearest' });
  }, [active]);

  const pick = cmd => {
    if (!cmd) return;
    try { localStorage.setItem(RECENT_KEY, JSON.stringify(pushRecent(recent, cmd))); } catch {}
    onClose();
    runCommand(cmd);
  };
  const onKey = e => {
    if (e.key === 'ArrowDown' || (e.ctrlKey && e.key === 'n')) { e.preventDefault(); setAt(Math.min(active + 1, list.length - 1)); }
    else if (e.key === 'ArrowUp' || (e.ctrlKey && e.key === 'p')) { e.preventDefault(); setAt(Math.max(active - 1, 0)); }
    else if (e.key === 'Enter') { e.preventDefault(); pick(list[active]); }
    else if (e.key === 'Escape') { e.preventDefault(); onClose(); }
  };

  return (
    <div className="pal-veil" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="pal" role="dialog" aria-modal="true" aria-label="Command palette">
        <input
          className="pal-input"
          autoFocus
          value={query}
          onChange={e => { setQuery(e.target.value); setAt(0); }}
          onKeyDown={onKey}
          placeholder={`Go somewhere, find a memory, or just tell ${name}`}
          aria-label="Command"
          role="combobox"
          aria-expanded="true"
          aria-controls="pal-list"
          aria-activedescendant={list[active] ? `pal-${active}` : undefined}
          spellCheck={false}
        />
        <ul className="pal-list" id="pal-list" role="listbox" ref={listRef}>
          {list.map((cmd, i) => (
            <li
              key={cmd.id}
              id={`pal-${i}`}
              role="option"
              aria-selected={i === active}
              className={`pal-row${i > 0 && list[i - 1].group !== cmd.group ? ' pal-row-gap' : ''}`}
              onMouseMove={() => setAt(i)}
              onClick={() => pick(cmd)}
            >
              <span className="pal-group">{i === 0 || list[i - 1].group !== cmd.group ? cmd.group : ''}</span>
              <span className="pal-label" title={cmd.label}><Marked text={cmd.label} ranges={cmd.ranges} /></span>
              {cmd.hint && <span className="pal-hint" title={cmd.hint}>{cmd.hint}</span>}
              {i === active && <kbd className="pal-key" aria-hidden="true">↵</kbd>}
            </li>
          ))}
        </ul>
        <p className="pal-foot" aria-hidden="true">
          <span><kbd>↑</kbd><kbd>↓</kbd> move</span>
          <span><kbd>↵</kbd> run</span>
          <span><kbd>esc</kbd> close</span>
          <span className="pal-foot-tip">Try “remind me to…” or “remember that…”</span>
        </p>
      </div>
    </div>
  );
}
