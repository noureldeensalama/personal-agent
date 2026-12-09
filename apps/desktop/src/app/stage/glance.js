// The few things worth a glance while the stage is calm, read from the app's
// own document. Pure: (data, now) -> at most four small items, each of which
// opens the panel that explains it. An item with nothing to say is left out,
// so an empty day is an empty ring, not a ring of zeros.
import { hhmm, span, dayLabel } from '../format.js';
import { needsRows, nextPick, today3Rows } from '../logic.js';
import { assistantName, assistantPossessive } from '../assistant.js';

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

export function needCounts(needs) {
  let approvals = 0;
  let questions = 0;
  for (const item of needsRows(needs)) {
    if (item.kind === 'approval') approvals += 1;
    else if (item.kind === 'question') questions += 1;
  }
  return { approvals, questions };
}

function needWords(c) {
  const parts = [];
  if (c.approvals) parts.push(plural(c.approvals, 'approval', 'approvals'));
  if (c.questions) parts.push(plural(c.questions, 'question', 'questions'));
  return parts;
}

export function glanceables(data, now) {
  const out = {};
  const d = new Date(now * 1000);
  const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  out.clock = { label: dayLabel(data?.today?.date || iso), value: hhmm(now), open: { kind: 'view', id: 'today' } };

  const events = [...(data?.today?.events || [])].filter(e => e && e.end > now).sort((a, b) => a.start - b.start);
  const event = events[0];
  if (event) {
    const live = event.start <= now;
    out.event = {
      label: live ? `Now, until ${hhmm(event.end)}` : `In ${span(event.start - now)}`,
      value: event.title,
      sub: live ? '' : hhmm(event.start),
      open: { kind: 'view', id: 'today' },
    };
  }

  // The one move the agent picked for now.
  const pick = nextPick(data?.today?.next);
  if (pick.has) out.next = { label: `${assistantPossessive(assistantName())} pick`, value: pick.line, sub: pick.why, open: { kind: 'view', id: 'today' } };

  const parts = needWords(needCounts(data?.strip?.needs_you));
  if (parts.length) {
    out.needs = { label: 'Needs you', value: parts[0], sub: parts.slice(1).join(' · '), accent: true, open: { kind: 'need' } };
  } else {
    // Today's three, while nothing waits on the user: how far along the day is.
    const three = today3Rows(data?.today?.today3);
    if (three.length) {
      const left = three.filter(r => !r.done);
      out.three = {
        label: "Today's three",
        value: left.length ? left[0].text : 'All three done',
        sub: `${three.length - left.length} of ${three.length} done`,
        open: { kind: 'view', id: 'today' },
      };
    }
  }
  return out;
}

/**
 * What the orb answers with one soft pulse when it changes: what waits on the
 * user. A string, so a delta that did not change it is no pulse.
 */
export function worldKey(data) {
  if (!data || !data.strip) return '';
  return (data.strip.needs_you || []).map(n => n.id).join(',');
}

const lowerFirst = s => (s && /^[A-Z][a-z]/.test(s) ? s[0].toLowerCase() + s.slice(1) : s || '');

/**
 * The small status word under the transcript, in the orb's colour, so the
 * colour always has a meaning the user can read: "listening", "thinking",
 * "working: reading the file · Tidy the downloads folder", "speaking", "needs
 * you: 1 approval". `join` is what goes between the word and its detail.
 * `down` is the failing core check ({name, detail}) when the agent cannot answer.
 */
export function statusLine({ orbState, voice, live = [], link, error, needs = [], down = null, unset = false }) {
  const say = (word, detail = '', extra = {}) => ({ word, detail, join: ': ', ...extra });
  if (link === 'offline') return say('offline', error || `${assistantName()} is not answering. It retries by itself.`);
  if (unset && orbState === 'idle') return say('set up', 'connect a model in Settings, Run setup again, to start talking');
  if (orbState === 'listening') return say('listening');
  if (orbState === 'thinking') return say(voice.phase === 'transcribing' ? 'hearing you' : 'thinking');
  if (orbState === 'speaking') return say(voice.phase === 'replying' ? 'answering' : 'speaking');
  if (orbState === 'error') return say(voice.phase === 'error' ? 'problem' : 'not answering', voice.error || down?.detail || 'The model is not answering.', { bad: true });
  if (orbState === 'working') {
    if (voice.phase === 'working') return say('working', lowerFirst(voice.step));
    const first = live[0];
    const more = live.length > 1 ? ` · ${live.length - 1} more` : '';
    const open = { kind: 'view', id: 'chat' };
    if (!first) return say(orbState, '', { open });
    const progress = first.steps_total > 0 ? ` ${first.steps_done}/${first.steps_total}` : '';
    return say(orbState, `${lowerFirst(first.step) || 'on it'} · ${first.title}${progress}${more}`, { open });
  }
  if (orbState === 'needs-you') return say('needs you', needWords(needCounts(needs)).join(' · '), { open: { kind: 'need' } });
  if (orbState === 'asleep') return say('quiet hours');
  if (voice.phase === 'followup') return say('still listening');
  return say('');
}
