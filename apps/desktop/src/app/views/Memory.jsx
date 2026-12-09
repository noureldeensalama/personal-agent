// Memory: what the agent knows, as plain lists. Every fact shows where it came from
// and when, and can be corrected or removed in place.
//
// Two ways to look at it, chosen at the top and remembered in this window:
// List (the plain lists, the default) and Brain (views/brain/: the same memory
// as a living map of what links to what). A click in the Brain opens the same
// file the List opens, beside the map.
import React, { useState } from 'react';
import { useAppState, useStore } from '../store.js';
import { useAct, useAssistantName, useItem, useNow } from '../hooks.js';
import { Btn, Chip, Confirm, Empty, ItemState, Note, Pane, Rows, Section, View } from '../ui.jsx';
import { ago, shortDate } from '../format.js';
import { go, useNav } from '../nav.js';
import { prefill } from '../ask.js';
import Brain from './brain/Brain.jsx';
import { modeStore, setMemoryMode } from './brain/store.js';
import './brain/brain.css';

function Fact({ file, fact }) {
  const [editing, setEditing] = useState(false);
  const [shown, setShown] = useState(fact.text);
  const [text, setText] = useState(fact.text);
  const [removed, setRemoved] = useState(false);
  const act = useAct();
  const save = async () => {
    if (text.trim() === shown) { setEditing(false); return; }
    const res = await act.run('memory_fix', { file, old: shown, new: text.trim() });
    if (res.ok) { setShown(text.trim()); setEditing(false); }
  };
  const remove = async () => {
    const res = await act.run('memory_remove', { file, old: shown });
    if (res.ok) setRemoved(true);
  };
  if (removed) return <div className="fact fact-removed">Removed. <Note note={act.note} /></div>;
  return (
    <div className="fact">
      {editing ? (
        <div className="fact-edit">
          <textarea
            className="field field-area"
            value={text}
            rows={Math.min(6, Math.max(2, Math.ceil(text.length / 80)))}
            onChange={e => setText(e.target.value)}
            onKeyDown={e => { if (e.key === 'Escape') { setText(shown); setEditing(false); } if (e.key === 'Enter' && e.metaKey) save(); }}
            aria-label="Corrected fact"
            autoFocus
          />
          <div className="draft-acts">
            <Btn small disabled={act.busy || !text.trim()} onClick={save}>Save</Btn>
            <Btn small kind="quiet" onClick={() => { setText(shown); setEditing(false); }}>Cancel</Btn>
            <Note note={act.note} />
          </div>
        </div>
      ) : (
        <>
          <div className="fact-body">
            <p className="fact-text">{shown}</p>
            <p className="fact-meta">
              <span className="num">{shortDate(fact.date)}</span>
              {fact.source && <span>from {fact.source}</span>}
              {fact.pinned && <Chip tone="accent">pinned</Chip>}
              <Note note={act.note} />
            </p>
          </div>
          <div className="fact-acts">
            <Btn small kind="quiet" onClick={() => setEditing(true)} aria-label={`Fix: ${shown.slice(0, 60)}`}>Fix</Btn>
            <Confirm label="Remove" confirmLabel="Remove it?" onConfirm={remove} disabled={act.busy} />
          </div>
        </>
      )}
    </div>
  );
}

function File({ id, none = false }) {
  const item = useItem('memory_file', id);
  const name = useAssistantName();
  const idle = none
    ? `What ${name} remembers about you, your projects and the people in them opens here, one file at a time.`
    : `Choose a file to read what ${name} knows.`;
  const state = ItemState({ item, idle, what: 'memory file' });
  if (state) return state;
  const file = item.data;
  const sections = file.sections || [];
  return (
    <>
      <header className="detail-head">
        <div>
          <h2 className="detail-title">{file.title}</h2>
          <p className="detail-sub mono">{file.id}</p>
        </div>
        <div className="detail-acts only-narrow">
          <Btn kind="quiet" onClick={() => go('memory', '')}>Back</Btn>
        </div>
      </header>
      {sections.length === 0 ? <Empty>This file has no facts yet.</Empty> : sections.map(s => (
        <Section key={s.name} title={s.name} count={s.facts?.length || undefined}>
          {(s.facts || []).length === 0 ? <Empty>Empty.</Empty> : (
            <Rows items={s.facts} estimate={56} label={s.name} render={f => <Fact file={file.id} fact={f} />} />
          )}
        </Section>
      ))}
    </>
  );
}

// `MemoryContent` is the view without the page frame (title row, scroller,
// page padding): it lays itself out from its own container's width, so it can
// also sit in a narrower panel (520px and up). The default export is the page.
export function MemoryContent() {
  const memory = useAppState(d => d.memory);
  const { sel } = useNav();
  const now = useNow(60);
  const files = memory?.files || [];
  const name = useAssistantName();

  return (
    <div className="vc vc-split">
      <div className={`split${sel ? ' split-open' : ''}`}>
        <Pane className="pane-list" label="Memory files">
          {files.length === 0 ? <Empty action={<Btn small onClick={() => prefill('remember that ')}>Add a memory</Btn>}>{name} has no memory files yet. Tell it something to remember and it lands here.</Empty> : (
            <Rows items={files} estimate={52} label="Files" render={f => (
              <button type="button" className={`pick${sel === f.id ? ' pick-on' : ''}`} aria-current={sel === f.id ? 'true' : undefined} onClick={() => go('memory', f.id)}>
                <span className="pick-main">
                  <span className="pick-title" title={f.title}>{f.title}</span>
                  <span className="pick-sub num">{f.updated ? `updated ${ago(f.updated, now)}` : 'never updated'}</span>
                </span>
                <span className="pick-count num">{f.facts}</span>
              </button>
            )} />
          )}
        </Pane>
        <Pane className="pane-detail" label="Memory file">
          <File id={sel} key={sel} none={files.length === 0} />
        </Pane>
      </div>
    </div>
  );
}

const MODE_WORDS = { list: 'List', brain: 'Brain' };

/** List or Brain: the plain lists, or the map. */
export function MemoryMode({ mode }) {
  return (
    <div className="seg" role="radiogroup" aria-label="Show memory as">
      {Object.entries(MODE_WORDS).map(([value, text]) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={mode === value}
          tabIndex={mode === value ? 0 : -1}
          className={`seg-btn${mode === value ? ' seg-on' : ''}`}
          onClick={() => setMemoryMode(value)}
          onKeyDown={e => {
            if (e.key === 'ArrowLeft' || e.key === 'ArrowRight' || e.key === 'ArrowUp' || e.key === 'ArrowDown') {
              e.preventDefault();
              const next = mode === 'list' ? 'brain' : 'list';
              setMemoryMode(next);
              e.currentTarget.parentElement?.querySelector(`[data-mode="${next}"]`)?.focus();
            }
          }}
          data-mode={value}
        >
          {text}
        </button>
      ))}
    </div>
  );
}

// Brain mode: the map full-bleed; the file opened from it sits beside it.
function BrainContent() {
  const { sel } = useNav();
  return (
    <div className={`vc brain-split${sel ? ' brain-split-open' : ''}`}>
      <Brain />
      {sel && (
        <aside className="brain-detail" aria-label="Memory file">
          <div className="brain-detail-bar">
            <Btn small kind="quiet" onClick={() => go('memory', '')}>Close</Btn>
          </div>
          <Pane className="pane-detail" label="Memory file">
            <File id={sel} key={sel} />
          </Pane>
        </aside>
      )}
    </div>
  );
}

function MemoryPage() {
  const memory = useAppState(d => d.memory);
  const { mode } = useStore(modeStore, s => s);
  const files = memory?.files || [];
  const facts = files.reduce((n, f) => n + (f.facts || 0), 0);
  return (
    <View wide title="Memory" sub={memory ? `${facts} facts in ${files.length} files` : undefined} actions={memory ? <MemoryMode mode={mode} /> : undefined}>
      {mode === 'brain' ? <BrainContent /> : <MemoryContent />}
    </View>
  );
}

// The shell re-renders for its own reasons (the palette, the strip toggle);
// a view with no props does not have to follow it.
export default React.memo(MemoryPage);
