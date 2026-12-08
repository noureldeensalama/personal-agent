// Today: your day at a glance. What is next, the day on one line, the three
// things for today, then what is scheduled and the reminders.
import React, { useMemo } from 'react';
import { useAppState } from '../store.js';
import { useAct, useAssistantName, useNow } from '../hooks.js';
import { AskBtn, Btn, Empty, Note, Rows, Section, View } from '../ui.jsx';
import { ago, dayLabel, duration, hhmm, span, until } from '../format.js';
import { countdownStep, dayTimeline, downChecks, mergeChecks, nextPick, today3Rows } from '../logic.js';
import { prefill } from '../ask.js';
import { go } from '../nav.js';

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

function Next({ next }) {
  const pick = nextPick(next);
  const name = useAssistantName();
  if (!pick.has) {
    return (
      <div className="hint-next" aria-label="What is next">
        <span className="hint-eyebrow">Next</span>
        <div className="hint-body"><p className="hint-line">Nothing is pressing.</p></div>
        <AskBtn text="what's next?">Ask {name} what’s next</AskBtn>
      </div>
    );
  }
  return (
    <div className="next" aria-label="What is next">
      <span className="next-eyebrow">Next</span>
      <p className="next-line">{pick.line}</p>
      {pick.why && <p className="next-why">{pick.why}</p>}
    </div>
  );
}

function Timeline({ events, reminders, date }) {
  const now = useNow(60);
  const tl = useMemo(() => dayTimeline({ events, reminders, now, date }), [events, reminders, now, date]);
  const label = tl.blocks.length
    ? `The day: ${tl.blocks.map(b => `${b.title} ${hhmm(b.start)} to ${hhmm(b.end)}`).join(', ')}`
    : 'The day: nothing on the calendar';
  let sum;
  if (tl.live) sum = <>In <b>{tl.live.title}</b> until <span className="num">{hhmm(tl.live.end)}</span>.</>;
  else if (tl.next) sum = <>Free for <b className="num">{span(tl.free)}</b>, then <b>{tl.next.title}</b> at <span className="num">{hhmm(tl.next.start)}</span>{duration(tl.next.start, tl.next.end) && <> for <span className="num">{duration(tl.next.start, tl.next.end)}</span></>}.</>;
  else if (tl.blocks.length) sum = <>Nothing else is scheduled today.</>;
  else sum = <>Nothing is on the calendar today.</>;
  return (
    <div className="tl-wrap">
      <div className="tl" role="img" aria-label={label}>
        <div className="tl-track">
          {tl.hours.map(h => <i key={h.h} className="tl-hour" style={{ left: `${h.left}%` }} />)}
          {tl.blocks.map(b => (
            <span
              key={b.id}
              className={`tl-block${b.past ? ' tl-past' : ''}${b.live ? ' tl-live' : ''}${b.next ? ' tl-next' : ''}`}
              style={{ left: `${b.left}%`, width: `${b.width}%` }}
              title={`${hhmm(b.start)}–${hhmm(b.end)} ${b.title} (${duration(b.start, b.end)})`}
            >
              {b.named && <span className="tl-block-title">{b.title}</span>}
            </span>
          ))}
          {tl.ticks.map(t => (
            <i key={t.id} className={`tl-tick tl-tick-${t.state}`} style={{ left: `${t.left}%` }} title={`${hhmm(t.when)} ${t.text}`} />
          ))}
          {tl.now !== null && (
            <i className={`tl-now${tl.now > 88 ? ' tl-now-end' : ''}`} style={{ left: `${tl.now}%` }}><b className="num">{hhmm(now)}</b></i>
          )}
        </div>
        <div className="tl-axis num" aria-hidden="true">
          {tl.hours.map(h => <span key={h.h} style={{ left: `${h.left}%` }}>{h.label}</span>)}
        </div>
      </div>
      <p className="tl-sum">{sum}</p>
    </div>
  );
}

function Event({ event, now, isNext }) {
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
              <Empty action={<AskBtn text="what are my three things for today?">Ask {name} to pick three</AskBtn>}>No three things picked for today yet.</Empty>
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
              <Empty>Nothing on your calendar today.</Empty>
            ) : (
              <Rows items={events} estimate={44} label="Events today" render={e => <Event event={e} now={now} isNext={e === nextEvent} />} />
            )}
            <h3 className="sub-title">Reminders</h3>
            {reminders.length === 0 ? (
              <Empty action={<Btn small onClick={() => prefill('remind me to ')}>Add a reminder</Btn>}>No reminders for today.</Empty>
            ) : (
              <Rows items={reminders} estimate={44} label="Reminders" render={r => <Reminder reminder={r} now={now} />} />
            )}
          </Section>
        </div>
      </div>
    </div>
  );
}

function TodayPage() {
  const date = useAppState(d => d.today?.date);
  return (
    <View title={date ? dayLabel(date) : 'Today'}>
      <TodayContent />
    </View>
  );
}

// The shell re-renders for its own reasons (the palette, the strip toggle);
// a view with no props does not have to follow it.
export default React.memo(TodayPage);
