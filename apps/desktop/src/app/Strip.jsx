// The strip: what the agent is doing now, what is waiting on you, and what
// happened while you were away, with a one-line composer underneath. It is the
// same on every view, so "did it go?" never needs a click.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { appStore, useAppState, useStore } from './store.js';
import { useAct, useAssistantName, useNow, ScrollContext } from './hooks.js';
import { Btn, Note, Rows } from './ui.jsx';
import { clock, hhmm, span, when } from './format.js';
import { liveLabel, needsRows, summariseAway } from './logic.js';
import { isCoreCheck } from './health.js';
import { ask, askStore, askView, composeStore, findTurn } from './ask.js';
import { StopIcon, ArrowIcon, ChevronIcon, ShieldIcon, AskIcon } from './appIcons.jsx';
import { planLine, usePlan } from './turnPlan.js';

// Running things shown before "N more": a long list must not push an approval
// with a clock on it below the fold; the rest are one click away.
const LIVE_SHOWN = 3;

function LiveRow({ item, now }) {
  const act = useAct();
  // A turn working through a plan says which step it is on ("step 3 of 6: Read the file"; turnPlan.js).
  const plan = usePlan(item.kind === 'turn' ? item.id : '');
  const planned = plan && !plan.done ? planLine(plan.items) : '';
  const progress = planned ? '' : item.steps_total > 0 ? `${item.steps_done}/${item.steps_total}` : item.steps_done > 0 ? `step ${item.steps_done}` : '';
  return (
    <li className="live">
      <span className="live-dot" aria-hidden="true" />
      <div className="live-body">
        <div className="live-title" title={item.title}>{item.title}</div>
        <div className={`live-step${planned ? ' live-plan' : ''}`} title={planned || undefined}>{planned || item.step || 'Working'}</div>
        <div className="live-meta num">
          {span(now - item.started)}{progress && ` · ${progress}`}
          <Note note={act.note} />
        </div>
      </div>
      {item.can_stop && (
        <Btn small kind="quiet" disabled={act.busy} onClick={() => act.run('stop', { target: item.id })} aria-label={`Stop ${item.title}`}>
          <StopIcon /> Stop
        </Btn>
      )}
    </li>
  );
}

// An approval is the most important thing in the window: what the agent wants to do, in its own words and in
// full, how risky the core thinks it is, how long it waits, and two large buttons. Nothing runs until one is
// pressed. The core sends no separate "to whom": the title (the action as the agent described it) carries it.
function Approval({ item, now, first }) {
  const act = useAct();
  const name = useAssistantName();
  const timed = Number(item.expires) > 0;
  const left = item.expires - now;
  const expired = timed && left <= 0;
  const high = item.risk === 'high';
  const titleId = `need-${item.id}`;
  return (
    <li className={`need need-approval${high ? ' need-high' : ''}`} aria-labelledby={titleId}>
      <div className="need-top">
        <span className={`need-kind${high ? ' need-kind-high' : ''}`}><ShieldIcon />{high ? 'High risk' : 'Approval'}</span>
        {timed && (
          <span className={`need-clock num${left < 60 ? ' need-clock-low' : ''}`} aria-label={expired ? 'Expired' : `Expires in ${clock(left)}`}>
            {expired ? 'expired' : `${clock(left)} left`}
          </span>
        )}
      </div>
      <p className="need-lead">{name} wants to</p>
      <p className="need-title" id={titleId}>{item.title}</p>
      {item.detail ? (
        // Exactly what will happen (the command, the email, the file), word for word: this is what is approved.
        <pre className="need-detail" tabIndex={0} aria-label="Exactly what will happen">{item.detail}</pre>
      ) : null}
      <p className="need-gate">{expired ? 'This request ran out of time.' : 'Nothing happens until you choose.'}</p>
      <div className="need-actions need-actions-two">
        <Btn kind={first ? 'primary' : 'plain'} disabled={act.busy || expired} onClick={() => act.run('approve', { target: item.id, scope: 'once' })} aria-describedby={titleId}>Allow once</Btn>
        <Btn disabled={act.busy || expired} onClick={() => act.run('deny', { target: item.id, scope: 'once' })} aria-describedby={titleId}>Deny</Btn>
        <Note note={act.note} />
      </div>
    </li>
  );
}

// One of the agent's open questions: a button per option, or a line to answer in your own words.
function Question({ item }) {
  const act = useAct();
  const [text, setText] = useState('');
  const options = Array.isArray(item.options) ? item.options : [];
  const answer = words => act.run('answer', { target: item.id, answer: words });
  const titleId = `need-${item.id}`;
  return (
    <li className="need need-question" aria-labelledby={titleId}>
      <div className="need-top"><span className="need-kind"><AskIcon />Question</span></div>
      <p className="need-title" id={titleId}>{item.title}</p>
      <div className="need-actions">
        {options.map(option => (
          <Btn key={option} disabled={act.busy} onClick={() => answer(option)}>{option}</Btn>
        ))}
        {options.length === 0 && (
          <form className="need-answer" onSubmit={e => { e.preventDefault(); if (text.trim()) answer(text.trim()); }}>
            <input className="field field-grow" value={text} onChange={e => setText(e.target.value)} placeholder="Your answer" aria-label={`Answer: ${item.title}`} autoComplete="off" />
            <Btn type="submit" disabled={act.busy || !text.trim()}>Answer</Btn>
          </form>
        )}
        <Note note={act.note} />
      </div>
    </li>
  );
}

const NEED = { approval: Approval, question: Question };

function AwayItem({ item, now }) {
  const [open, setOpen] = useState(false);
  return (
    <button type="button" className={`away-row${open ? ' away-open' : ''}`} aria-expanded={open} onClick={() => setOpen(o => !o)}>
      <span className="away-time num">{when(item.at, now)}</span>
      <span className="away-body">
        {item.title && <span className="away-title">{item.title}</span>}
        <span className="away-text">{item.text}</span>
        {open && item.ref && <span className="away-ref">{item.ref}</span>}
      </span>
    </button>
  );
}

function AwayGroup({ group, now, startOpen }) {
  const [open, setOpen] = useState(startOpen);
  const id = `away-${group.kind}`;
  return (
    <li className={`away-group away-group-${group.kind}`}>
      <button type="button" className="away-head" aria-expanded={open} aria-controls={id} onClick={() => setOpen(o => !o)}>
        <ChevronIcon open={open} />
        <span className="away-label num">{group.label}</span>
        <span className="away-latest num">{when(group.latest, now)}</span>
      </button>
      {!open && <p className="away-preview" title={group.items[0].text}>{group.items[0].title || group.items[0].text}</p>}
      {open && (
        <div id={id}>
          <Rows items={group.items} estimate={56} label={group.label} className="away-items" keyOf={(it, i) => `${it.at}-${i}`} render={it => <AwayItem item={it} now={now} />} />
        </div>
      )}
    </li>
  );
}

function Away({ items, lastSeen, now }) {
  const sum = useMemo(() => summariseAway(items), [items]);
  const name = useAssistantName();
  const [notes, setNotes] = useState(false);
  const shown = sum.groups.length + (notes && sum.learned.count ? 1 : 0);
  return (
    <section className="strip-sec" aria-labelledby="strip-away">
      <header className="strip-head">
        <h2 id="strip-away">While you were away</h2>
        {lastSeen > 0 && <span className="strip-aside num">since {hhmm(lastSeen)}</span>}
      </header>
      {sum.total === 0 ? (
        <p className="strip-empty">Nothing happened since you last looked. Finished tasks, alarms and reports collect here while you are away.</p>
      ) : (
        <>
          {shown === 0 && <p className="strip-empty">Only {name}’s own notes since you last looked.</p>}
          <ul className="away" data-total={sum.total}>
            {sum.groups.map(g => <AwayGroup key={g.kind} group={g} now={now} startOpen={g.kind === 'alarm'} />)}
            {notes && sum.learned.count > 0 && <AwayGroup group={sum.learned} now={now} startOpen />}
          </ul>
          {sum.learned.count > 0 && (
            <button type="button" className="away-toggle" aria-pressed={notes} onClick={() => setNotes(n => !n)}>
              {notes ? 'Hide notes' : 'Show notes'} <span className="num faint">{sum.learned.count} {name} wrote to itself</span>
            </button>
          )}
        </>
      )}
    </section>
  );
}

// What became of the last thing the user said, under the field: sending, the
// step the turn is on, and the answer itself as the core streams it.
function AskStatus({ live }) {
  const asked = useStore(askStore, s => s);
  const reply = useStore(appStore, s => s.reply || null);
  const turn = asked.state === 'sent' ? findTurn(asked, live) : null;
  useEffect(() => {
    if (turn && !asked.seen) askStore.patch({ seen: true, turn: asked.turn || turn.id });
  }, [turn, asked.seen, asked.turn]);
  const view = askView(asked, live, reply);
  if (!view) return null;
  return (
    <div className={`asked asked-${view.phase}`}>
      <p className="asked-words" title={asked.text}>{asked.text}</p>
      <p className="asked-line" role={view.phase === 'failed' ? 'alert' : 'status'}>
        {view.phase === 'working' && <span className="live-dot" aria-hidden="true" />}
        {view.line}
      </p>
    </div>
  );
}

function Composer({ live }) {
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const field = useRef(null);
  const compose = useStore(composeStore, s => s);
  const name = useAssistantName();
  useEffect(() => {
    if (compose.key === 0) return;
    // The Chat view is open beside it: its own field takes the words and the focus.
    if (typeof document !== 'undefined' && document.getElementById?.('pa-chat-field')) return;
    if (compose.text !== null) setText(compose.text);
    const el = field.current;
    if (!el) return;
    el.focus();
    const end = compose.text !== null ? compose.text.length : el.value.length;
    try { el.setSelectionRange(end, end); } catch {}
  }, [compose]);
  const send = async e => {
    e.preventDefault();
    const words = text.trim();
    if (!words || busy) return;
    setBusy(true);
    const res = await ask(words);
    setBusy(false);
    if (res.ok) setText('');
  };
  return (
    <form className="composer" onSubmit={send}>
      <div aria-live="polite"><AskStatus live={live} /></div>
      <div className="composer-line">
        <input
          id="pa-composer"
          ref={field}
          className="composer-field"
          value={text}
          onChange={e => setText(e.target.value)}
          onKeyDown={e => { if (e.key === 'Escape') e.currentTarget.blur(); }}
          placeholder={`Ask ${name}…`}
          aria-label={`Message ${name}`}
          aria-keyshortcuts="Space /"
          autoComplete="off"
          spellCheck={false}
        />
        {!text && <kbd className="composer-key" aria-hidden="true">space</kbd>}
        <button type="submit" className="composer-send" disabled={!text.trim() || busy} aria-label={`Send to ${name}`}>
          <ArrowIcon />
        </button>
      </div>
    </form>
  );
}

export default function Strip() {
  const strip = useAppState(d => d.strip);
  const lastSeen = useAppState(d => d.last_seen || 0);
  // A core row that is down (core, brain) means nothing can run: "Idle" would say all is well.
  const down = useAppState(d => {
    const check = (d.health?.checks || []).find(c => c && c.ok === false && isCoreCheck(c));
    return check ? String(check.detail || 'The model is not answering.') : '';
  });
  const name = useAssistantName();
  const live = strip?.live || [];
  const away = strip?.away || [];
  const needs = useMemo(() => needsRows(strip?.needs_you), [strip?.needs_you]);
  const firstApproval = needs.find(n => n.kind === 'approval');
  const timed = live.length > 0 || needs.some(n => n.kind === 'approval');
  const now = useNow(timed ? 1 : 60);
  const [allLive, setAllLive] = useState(false);
  const scroller = useRef(null);
  const shownLive = allLive ? live : live.slice(0, LIVE_SHOWN);

  return (
    <aside className="strip" aria-label={name}>
      <div className="strip-scroll" ref={scroller}>
        <ScrollContext.Provider value={scroller}>
          <section className="strip-sec" aria-labelledby="strip-now">
            <header className="strip-head">
              <h2 id="strip-now">Now</h2>
              {live.length > 0 && <span className="strip-aside num">{liveLabel(live.length)}</span>}
            </header>
            {!strip ? (
              <p className="strip-empty">Waiting for {name}…</p>
            ) : live.length === 0 && down ? (
              <p className="strip-idle"><span className="idle-word idle-down">Not answering</span><span className="idle-why">{down}</span></p>
            ) : live.length === 0 ? (
              <p className="strip-idle"><span className="idle-word">Idle</span></p>
            ) : (
              <>
                <ul className="live-list">{shownLive.map(item => <LiveRow key={item.id} item={item} now={now} />)}</ul>
                {live.length > LIVE_SHOWN && (
                  <button type="button" className="live-more" aria-expanded={allLive} onClick={() => setAllLive(v => !v)}>
                    {allLive ? 'Show fewer' : liveLabel(live.length - LIVE_SHOWN, true)}
                  </button>
                )}
              </>
            )}
          </section>

          <section className="strip-sec" aria-labelledby="strip-needs">
            <header className="strip-head">
              <h2 id="strip-needs">Needs you</h2>
              {needs.length > 0 && <span className="strip-aside strip-aside-accent num">{needs.length}</span>}
            </header>
            {needs.length === 0 ? (
              <p className="strip-empty">Nothing is waiting on you. When {name} needs a yes before it acts, or has a question, it waits here.</p>
            ) : (
              <ul className="need-list">
                {/* The accent goes to one thing: the first approval that is waiting, wherever a question sorts. */}
                {needs.map(item => {
                  const Row = NEED[item.kind];
                  return Row ? <Row key={item.id} item={item} now={now} first={item === firstApproval} /> : null;
                })}
              </ul>
            )}
          </section>

          <Away items={away} lastSeen={lastSeen} now={now} />
        </ScrollContext.Provider>
      </div>
      <Composer live={live} />
    </aside>
  );
}
