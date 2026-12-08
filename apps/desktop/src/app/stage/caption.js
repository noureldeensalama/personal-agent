// The words under the orb while work is in flight, and the line's health at the top of the stage. Pure: the
// stage draws them (Stage.jsx Caption, HealthPill), the tests drive them with the core's frame shapes.
//
// The phone's home screen reads the same way:
//
//   working · 12 min                         the state's word in the orb's colour, and how long it has been at it
//   Tidy the downloads — moving files (3 of 8)   what it is doing now (the live item), with its Stop
//   The last thing it said, two lines        tap: the whole reply in Chat
//
// and, when more than one thing is in flight, small chips ("Weekly review · Find a dentist · +1"), each with its Stop.
import { assistantName } from '../assistant.js';

const str = v => (typeof v === 'string' ? v : v == null ? '' : String(v));
const fold = text => str(text).split(/\s+/).filter(Boolean).join(' ');

/** "Reading the file" -> "reading the file"; "PDF export" and "X" stay. */
export function lowerFirst(text) {
  const t = str(text);
  return /^[A-Z][a-z]/.test(t) ? t[0].toLowerCase() + t.slice(1) : t;
}

/** At most `limit` characters, cut at a word, with "…". */
export function short(text, limit = 22) {
  const clean = fold(text);
  if (clean.length <= limit) return clean;
  const cut = clean.slice(0, limit);
  // A word that ends right at the limit is kept whole.
  const end = clean[limit] === ' ' ? cut : cut.lastIndexOf(' ') > 0 ? cut.slice(0, cut.lastIndexOf(' ')) : cut;
  return `${end.replace(/[\s,;:—\-·]+$/u, '')}…`;
}

/**
 * One live item as a chip: a short name, and whether it can be stopped from here. The core refuses to stop a
 * routine job from the window, so a job never offers Stop, whatever `can_stop` says.
 */
export function workChip(item) {
  const full = fold(item?.title) || fold(item?.step);
  const id = str(item?.id);
  const kind = str(item?.kind);
  return { id, kind, title: short(full), full, canStop: item?.can_stop === true && kind !== 'job' && id !== '' };
}

/** The chips that fit (`max`) and how many more there are. */
export function chipRow(chips, max = 2) {
  const list = chips || [];
  return { shown: list.slice(0, max), more: Math.max(0, list.length - max) };
}

/** "Tidy the downloads — moving files (3 of 8)", "Weekly review — reading notes". */
export function doingLine(item) {
  const title = fold(item?.title);
  const step = fold(item?.step);
  const total = Number(item?.steps_total) || 0;
  const count = total > 0 ? `${Number(item?.steps_done) || 0} of ${total}` : '';
  let tail = step;
  if (count && !step.includes(count)) tail = step ? `${lowerFirst(step)} (${count})` : count;
  else if (step) tail = lowerFirst(step);
  if (!title) return tail;
  if (!tail || title.toLowerCase().includes(tail.toLowerCase())) return title;
  return `${title} — ${tail}`;
}

/** How long it has run: "40 s", "12 min", "1 h 5 min"; '' with no start. `started` and `nowSec` in epoch seconds. */
export function elapsed(started, nowSec) {
  const s0 = Number(started) || 0;
  if (s0 <= 0) return '';
  const seconds = Math.floor(Math.max(0, Number(nowSec) - s0));
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min`;
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  return minutes === 0 ? `${hours} h` : `${hours} h ${minutes} min`;
}

/**
 * A reply as one calm line: cards and code left out, markdown marks dropped, whitespace folded, cut at a word
 * near `limit` characters ("…").
 */
export function gist(text, limit = 180) {
  const out = [];
  let fenced = false;
  for (const raw of str(text).split('\n')) {
    const line = raw.trim();
    if (line.startsWith('```')) { fenced = !fenced; continue; }
    if (fenced || !line) continue;
    let clean = line.replace(/^[#>]+/, '');
    clean = clean.trimStart().replace(/^(?:[-*•] )/, '');
    clean = clean.replace(/\*\*|__|`/g, '').trim();
    if (clean) out.push(clean);
  }
  const folded = fold(out.join(' '));
  if (folded.length <= limit) return folded;
  const cut = folded.slice(0, limit);
  const end = folded[limit] === ' ' ? cut : cut.lastIndexOf(' ') > 0 ? cut.slice(0, cut.lastIndexOf(' ')) : cut;
  return `${end.replace(/[\s,;:—-]+$/u, '')}…`;
}

/** A reply still coming in: its newest words, about two lines' worth, cut at a word ("… mostly because"). */
export function newestWords(text, keep = 110) {
  const t = str(text);
  if (t.length <= keep) return t;
  const tail = t.slice(t.length - keep);
  const space = tail.indexOf(' ');
  return `…${space >= 0 ? tail.slice(space + 1) : tail}`;
}

/**
 * The caption for the live list (`strip.live`) and the last reply (`appStore.reply`: {text, final, turn}):
 *   { doing, started, current: chip|null, said, saying, turn, chips: [chip] }
 * A turn is the orb's "thinking": the caption is about the work, not the conversation. One thing in flight is
 * the doing line alone; chips only when there is more than one.
 */
export function liveCaption(live, reply = null) {
  const work = (live || []).filter(item => item && item.kind !== 'turn');
  const caption = { doing: '', started: 0, current: null, said: '', saying: false, turn: '', chips: [] };
  const first = work[0];
  if (first) {
    caption.doing = doingLine(first);
    caption.started = Number(first.started) || 0;
    caption.current = workChip(first);
  }
  if (work.length > 1) caption.chips = work.map(workChip);
  const text = str(reply?.text);
  if (text.trim()) {
    caption.saying = reply.final !== true;
    caption.said = caption.saying ? newestWords(gist(text, Infinity)) : gist(text);
    caption.turn = str(reply.turn);
  }
  return caption;
}

// ── The line's health ──────────────────────────────────────────────────────────────────────────────────────

/** "just now", "12 min ago", "3 h ago", "2 d ago". Both in epoch ms. */
export function ago(atMs, nowMs) {
  const seconds = Math.max(0, (Number(nowMs) - Number(atMs)) / 1000);
  if (seconds < 60) return 'just now';
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return `${Math.floor(seconds / 86400)} d ago`;
}

// The transport retries the socket by itself (coreTransport.js): for this long after the line dropped the pill
// says it is on its way back, not how long ago it was last heard.
export const RECONNECT_GRACE_MS = 60000;

/**
 * The pill at the top of the stage: how the line to the assistant is, in true words only.
 *
 *   Live                          the document was read on this line
 *   Connecting                    the window is new and has not heard the core yet
 *   Reconnecting                  the line is back and the document is on its way, or it dropped under a minute ago
 *   Last seen 12 min ago          the line has been down longer; what shows is what it last sent
 *   Offline                       never heard on this run
 *
 * `link`: the app store's loading | ready | offline; `linkUp`: the transport says the socket is open again;
 * `downAt`: when the line dropped (epoch ms, 0 = never); `now`: epoch ms.
 *   -> { tone: 'live' | 'waiting' | 'off', text, label }
 */
export function healthPill({ link, linkUp = false, downAt = 0, now = Date.now() }) {
  const say = (tone, text) => ({ tone, text, label: `Line to ${assistantName()}: ${text}` });
  if (link === 'ready') return say('live', 'Live');
  if (link === 'loading') return say('waiting', linkUp || downAt ? 'Reconnecting' : 'Connecting');
  if (linkUp) return say('waiting', 'Reconnecting');
  if (!downAt) return say('off', 'Offline');
  if (now - downAt < RECONNECT_GRACE_MS) return say('waiting', 'Reconnecting');
  return say('off', `Last seen ${ago(downAt, now)}`);
}
