// Today: your day at a glance. What is next, the day on one line, the three
// things for today, then what is scheduled and the reminders.
import React, { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { appStore, useAppState, useStore } from '../store.js';
import { useAct, useAssistantName, useNow } from '../hooks.js';
import { AskBtn, Btn, Empty, Note, Rows, Section, View } from '../ui.jsx';
import { ago, dayLabel, duration, hhmm, span, until } from '../format.js';
import { countdownStep, dayTimeline, downChecks, laneLabels, mergeChecks, nextPick, today3Rows } from '../logic.js';
import { prefill } from '../ask.js';
import { go } from '../nav.js';
import { assistantPossessive } from '../assistant.js';
import { greeting, presenceOf } from '../presence.js';
import { voiceStore } from '../stage/voice.js';

// What Today reads from the document. Each returns the same value (by identity
// or shallow-equal) while its own part is unchanged, so a delta for the strip
// or the memory does not re-render this view.
export const todaySelect = {
  today: d => d.today,
  down: d => downChecks(mergeChecks(d.health?.checks)).map(c => `${c.name}\u0001${c.detail}`),
  wins: d => (Array.isArray(d.life?.today?.wins) ? d.life.today.wins.length : 0),
};

// "in 13 h" for the next event: it ticks each minute, and each second only
// once the event is under an hour away. Nothing else on Today ticks faster
// than a minute.
function Countdown({ to, label = '' }) {
  const coarse = useNow(60);
  const fast = countdownStep(to, coarse) === 1;
  const fine = useNow(1, fast);
  const now = fast ? fine : coarse;
  const left = to - now;
  const text = left <= 0 ? 'now' : fast ? `in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}` : until(to, now);
  return <span className="ev-count num" data-countdown={fast ? 'second' : 'minute'}>{label}{text}</span>;
}

// The agent's one pick for now, on a quiet raised surface: the line is the heading, and who picked it is said
// underneath, in the small type of a caption.
function Next({ next }) {
  const pick = nextPick(next);
  const name = useAssistantName();
  if (!pick.has) {
    return (
      <section className="next next-none" aria-label="What is next">
        <p className="next-quiet">Nothing is pressing. When something is, {name} puts it here.</p>
        <AskBtn text="what's next?">Ask what’s next</AskBtn>
      </section>
    );
  }
  return (
    <section className="next" aria-labelledby="today-next">
      <h2 className="next-line" id="today-next">{pick.line}</h2>
      {pick.why && <p className="next-why">{pick.why}</p>}
      <p className="next-by"><i className="orb-dot" aria-hidden="true" />{assistantPossessive(name)} pick for what’s next</p>
    </section>
  );
}

// One canvas measures the names, in the line's own font, so a name is placed only where it fits whole.
let measureCtx = null;
function measurer(el) {
  if (!measureCtx && typeof document !== 'undefined') measureCtx = document.createElement('canvas').getContext('2d');
  const style = el ? getComputedStyle(el) : null;
  // Measured at the bold weight the live or next name is drawn in, so any name fits at either weight.
  const font = style ? `600 12px ${style.fontFamily}` : '600 12px sans-serif';
  return text => {
    if (!measureCtx) return String(text).length * 7;
    measureCtx.font = font;
    return measureCtx.measureText(String(text)).width + 2;
  };
}

function useWidth(ref) {
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    setWidth(el.clientWidth);
    if (typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return width;
}

function Timeline({ events, reminders, date }) {
  const now = useNow(60);
  const track = useRef(null);
  const width = useWidth(track);
  const tl = useMemo(() => dayTimeline({ events, reminders, now, date }), [events, reminders, now, date]);
  const labels = useMemo(() => laneLabels(tl.blocks, width, measurer(track.current)), [tl.blocks, width]);
  const lanes = labels.reduce((n, l) => Math.max(n, l.lane + 1), 0);
  const nowPx = tl.now === null ? null : (tl.now / 100) * width;
  // The time of now sits in the axis; an hour label it would touch gives way to it.
  const nowSide = nowPx === null ? '' : nowPx < 22 ? 'start' : nowPx > width - 22 ? 'end' : '';
  const nowSpan = nowPx === null ? null : nowSide === 'start' ? [nowPx, nowPx + 40] : nowSide === 'end' ? [nowPx - 40, nowPx] : [nowPx - 20, nowPx + 20];
  const hourShown = h => {
    if (!nowSpan) return true;
    const x = (h.left / 100) * width;
    return x + 18 + 6 < nowSpan[0] || x - 18 - 6 > nowSpan[1];
  };
  const label = tl.blocks.length
    ? `The day: ${tl.blocks.map(b => `${b.title} ${hhmm(b.start)} to ${hhmm(b.end)}`).join(', ')}`
    : 'The day: nothing on the calendar';
  let sum;
  if (tl.live) sum = <>In <b>{tl.live.title}</b> until <span className="num">{hhmm(tl.live.end)}</span>.</>;
  else if (tl.next) sum = <>Free for <b className="num">{span(tl.free)}</b>, then <b>{tl.next.title}</b> at <span className="num">{hhmm(tl.next.start)}</span>{duration(tl.next.start, tl.next.end) && <> for <span className="num">{duration(tl.next.start, tl.next.end)}</span></>}.</>;
  else if (tl.blocks.length) sum = <>Nothing else is scheduled today.</>;
  else sum = <>Nothing is on the calendar today. Events from your calendar show on this line.</>;
  const state = (b, pre = 'tl') => (b.live ? ` ${pre}-live` : b.next ? ` ${pre}-next` : b.past ? ` ${pre}-past` : '');
  const tipSide = left => (left > 70 ? ' tl-tip-end' : left < 12 ? ' tl-tip-start' : '');
  const byId = useMemo(() => new Map(tl.blocks.map(b => [b.id, b])), [tl.blocks]);
  return (
    <div className="tl-wrap">
      <div className="tl" role="img" aria-label={label} style={{ '--tl-lanes': lanes }}>
        <div className="tl-names" aria-hidden="true">
          {labels.map(l => (
            <span key={l.id} className={`tl-name${l.end ? ' tl-name-end' : ''}${state(byId.get(l.id) || {}, 'tl-name')}`} style={{ left: l.end ? l.x - 7 : l.x, top: `calc(${lanes - 1 - l.lane} * var(--tl-lane))`, maxWidth: l.w + 7 }}>{l.title}</span>
          ))}
        </div>
        <div className="tl-track" ref={track}>
          {tl.hours.map(h => <i key={h.h} className="tl-hour" style={{ left: `${h.left}%` }} />)}
          {tl.blocks.map(b => (
            <span key={b.id} className={`tl-block${state(b)}${tipSide(b.left)}`} style={{ left: `${b.left}%`, width: `${b.width}%` }}>
              <span className="tl-tip" aria-hidden="true"><b className="num">{hhmm(b.start)}–{hhmm(b.end)}</b> {b.title}</span>
            </span>
          ))}
          {tl.ticks.map(t => (
            <i key={t.id} className={`tl-tick tl-tick-${t.state}${tipSide(t.left)}`} style={{ left: `${t.left}%` }}>
              <span className="tl-tip" aria-hidden="true"><b className="num">{hhmm(t.when)}</b> {t.text}</span>
            </i>
          ))}
          {tl.now !== null && <i className="tl-now" style={{ left: `${tl.now}%` }} />}
        </div>
        <div className="tl-axis num" aria-hidden="true">
          {tl.hours.filter(hourShown).map(h => <span key={h.h} style={{ left: `${h.left}%` }}>{h.label}</span>)}
          {tl.now !== null && <b className={`tl-axis-now${nowSide ? ` tl-axis-${nowSide}` : ''}`} style={{ left: `${tl.now}%` }}>{hhmm(now)}</b>}
        </div>
      </div>
      <p className="tl-sum">{sum}</p>
    </div>
  );
}

function EventRow({ event, now, isNext }) {
  const past = event.end <= now;
  const live = event.start <= now && event.end > now;
  const place = [event.where, event.calendar].filter(Boolean).join(' · ');
  return (
    <div className={`ev${past ? ' ev-past' : ''}${isNext || live ? ' ev-next' : ''}`}>
      <span className="ev-time num">{hhmm(event.start)}<i>{hhmm(event.end)}</i></span>
      <span className="ev-body">
        <span className="ev-title" title={event.title}>{event.title}</span>
        <span className="ev-where">{[duration(event.start, event.end), place].filter(Boolean).join(' · ')}</span>
      </span>
      {live && <Countdown to={event.end} label="ends " />}
      {isNext && !live && <Countdown to={event.start} />}
    </div>
  );
}

function Reminder({ reminder, now }) {
  const act = useAct();
  const done = reminder.state === 'done';
  return (
    <div className={`line${done ? ' line-done' : ''}`}>
      <span className="line-lead num">{hhmm(reminder.when)}</span>
      <span className="line-body">
        <span className="line-text" title={reminder.text}>{reminder.text}</span>
        {reminder.state === 'due' && <span className="line-sub line-warn num">due {ago(reminder.when, now)}</span>}
        <Note note={act.note} />
      </span>
      {!done && (
        <span className="line-acts">
          <Btn small disabled={act.busy} onClick={() => act.run('reminder_done', { target: reminder.id })}>Done</Btn>
          <Btn small kind="quiet" disabled={act.busy} onClick={() => act.run('reminder_snooze', { target: reminder.id, minutes: 30 })} aria-label={`Snooze ${reminder.text} 30 minutes`}>Snooze 30</Btn>
        </span>
      )}
    </div>
  );
}

function Down({ down }) {
  if (down.length === 0) return null;
  const [name, detail] = down[0].split('\u0001');
  return (
    <div className="alert" role="alert">
      <span className="alert-mark" aria-hidden="true" />
      <p className="alert-text">
        <b>{name} is down.</b> {detail}
        {down.length > 1 && <span className="num"> And {down.length - 1} more.</span>}
      </p>
      <Btn small kind="quiet" onClick={() => go('settings')}>Open health</Btn>
    </div>
  );
}

// One of the day's three things: tick it off with Done (`today3_done`, numbered as the core numbers them).
function Three({ row }) {
  const act = useAct();
  return (
    <div className={`line${row.done ? ' line-done' : ''}`}>
      <span className="line-lead num">{row.n}</span>
      <span className="line-body">
        <span className="line-text line-text-2" title={row.text}>{row.text}</span>
        <Note note={act.note} />
      </span>
      {row.done ? (
        <span className="line-mark" aria-label="done">done</span>
      ) : (
        <span className="line-acts">
          <Btn small disabled={act.busy} onClick={() => act.run('today3_done', { target: row.n })} aria-label={`Done: ${row.text}`}>Done</Btn>
        </span>
      )}
    </div>
  );
}

// `TodayContent` is the view without the page frame (title row, scroller,
// page padding): it lays itself out from its own container's width, so it can
// also sit in a narrower panel (520px and up). The default export is the page.
export function TodayContent() {
  const today = useAppState(todaySelect.today);
  const down = useAppState(todaySelect.down);
  const wins = useAppState(todaySelect.wins);
  const name = useAssistantName();
  const now = useNow(60);
  const events = today?.events || [];
  const reminders = today?.reminders || [];
  const three = useMemo(() => today3Rows(today?.today3), [today?.today3]);
  const nextEvent = events.find(e => e.start > now);
  const doneCount = three.filter(r => r.done).length;

  return (
    <div className="vc">
      <Down down={down} />
      <Next next={today?.next} />

      <Section title="The day" count={events.length || undefined} labelId="today-day">
        <Timeline events={events} reminders={reminders} date={today?.date} />
      </Section>

      <div className="grid-2">
        <div className="col">
          <Section title="Today's three" count={three.length || undefined} aside={three.length ? `${doneCount} of ${three.length} done` : undefined} labelId="today-three">
            {three.length === 0 ? (
              <Empty action={<AskBtn text="what are my three things for today?">Ask {name} to pick three</AskBtn>}>No three things picked yet. The three that matter most today go here, to tick off as you go.</Empty>
            ) : (
              <Rows items={three} estimate={44} label="Today's three" keyOf={r => r.n} render={r => <Three row={r} />} />
            )}
            {wins > 0 && (
              <button type="button" className="more" onClick={() => go('life')}>
                <span className="num">{wins}</span> {wins === 1 ? 'win' : 'wins'} logged today
              </button>
            )}
          </Section>
        </div>

        <div className="col">
          <Section title="Now and next" count={events.length + reminders.length || undefined} labelId="today-now">
            {events.length === 0 ? (
              <Empty>Nothing on your calendar today. Events show here with a countdown to the next one.</Empty>
            ) : (
              <Rows items={events} estimate={44} label="Events today" render={e => <EventRow event={e} now={now} isNext={e === nextEvent} />} />
            )}
            <h3 className="sub-title">Reminders</h3>
            {reminders.length === 0 ? (
              <Empty action={<Btn small onClick={() => prefill('remind me to ')}>Add a reminder</Btn>}>No reminders for today. Say “remind me to…” and it lands here.</Empty>
            ) : (
              <Rows items={reminders} estimate={44} label="Reminders" render={r => <Reminder reminder={r} now={now} />} />
            )}
          </Section>
        </div>
      </div>
    </div>
  );
}

// Open the strip and put the keyboard on the first thing waiting there (an approval's Allow, a question's answer).
function showNeeds() {
  window.dispatchEvent(new Event('pa-needs-show'));
  requestAnimationFrame(() => requestAnimationFrame(() => {
    const list = document.querySelector('.need-list');
    if (!list) return;
    list.scrollIntoView({ block: 'nearest' });
    list.querySelector('button:not(:disabled), input')?.focus();
  }));
}

// The top of Today: the agent's orb, a greeting for the hour and one line on what it is doing now. The orb is
// drawn in CSS (a few gradients), not the stage's canvas: it is a presence here, not the stage.
function Presence({ date }) {
  const name = useAssistantName();
  const now = useNow(60);
  const phase = useStore(voiceStore, v => v.phase);
  const pick = useCallback(s => {
    const p = presenceOf({ data: s.data, phase, link: s.link, name });
    return { state: p.state, line: p.line, tone: p.tone, needsLine: p.needsLine, setup: p.setup || '' };
  }, [phase, name]);
  const p = useStore(appStore, pick);
  const hour = new Date(now * 1000).getHours();
  return (
    <div className="hello" data-state={p.state}>
      <span className="hello-orb" aria-hidden="true"><i /></span>
      <div className="hello-words">
        <div className="hello-line">
          <h1 className="view-title">{greeting(hour)}</h1>
          {date && <p className="hello-date">{dayLabel(date)}</p>}
        </div>
        <p className={`hello-status${p.tone === 'bad' ? ' hello-bad' : ''}`} role="status">
          <span>{p.line}</span>
          {p.setup && (
            <>
              <span className="hello-sep" aria-hidden="true">·</span>
              <button type="button" className="hello-needs"
                onClick={() => window.dispatchEvent(new CustomEvent('pa-setup-open', { detail: { step: 4 } }))}>{p.setup}</button>
            </>
          )}
          {p.needsLine && (
            <>
              <span className="hello-sep" aria-hidden="true">·</span>
              <button type="button" className="hello-needs" onClick={showNeeds}>{p.needsLine}</button>
            </>
          )}
        </p>
      </div>
    </div>
  );
}

function TodayPage() {
  const date = useAppState(d => d.today?.date);
  return (
    <View title={date ? dayLabel(date) : 'Today'} head={<Presence date={date} />} className="view-today">
      <TodayContent />
    </View>
  );
}

// The shell re-renders for its own reasons (the palette, the strip toggle);
// a view with no props does not have to follow it.
export default React.memo(TodayPage);
