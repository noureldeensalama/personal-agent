// The transcript under the orb, as data: at most four short lines.
//
//   you    the user's words, one line, dim, with a small "you"; while they speak
//          it is the partial transcript, updated in place, its newest words kept
//   agent  the agent's reply: only its latest sentence or two, never the whole of it;
//          while the voice reads it, the sentence being spoken is the bright one
//   more   there is more of the reply than these lines: "full reply ↗" opens it
//
// Pure: (voice state, how many characters fit) -> lines. Stage.jsx draws them.
import { stripCardFences } from '../../cards.js';

// Between two sentences: the space after an end mark (and any closing quote), or a line break.
const BETWEEN = /(?<=[.!?]["'”’)\]]*)\s+|\n+/;

/** The reply in sentences, trimmed, empty ones dropped. "3.5" and "1,200.00" are not two. */
export function sentences(text) {
  return String(text || '').split(BETWEEN).map(s => s.trim()).filter(Boolean);
}

/** The last `max` characters of `text`, cut at a word, with an ellipsis in front when cut. */
export function tailOf(text, max) {
  const t = String(text || '').trim();
  if (t.length <= max) return t;
  const cut = t.slice(t.length - max);
  const space = cut.indexOf(' ');
  return `…${space > 0 && space < 24 ? cut.slice(space + 1) : cut}`;
}

/** The first `max` characters of `text`, cut at a word, with an ellipsis after when cut. */
export function headOf(text, max) {
  const t = String(text || '').trim();
  if (t.length <= max) return t;
  const cut = t.slice(0, max);
  const space = cut.lastIndexOf(' ');
  return `${space > max - 24 ? cut.slice(0, space) : cut}…`;
}

/** Characters that fit on one line of the band at 14 px (about 7 px a character). */
export const perLine = width => Math.max(24, Math.floor((Number(width) || 360) / 7.2));

/**
 * What the band shows for `voice` (stage/voice.js state) in a band `width` px wide:
 *   { you: {text, live} | null, agent: {past, now, live, note} | null, more: bool }
 */
export function transcriptOf(voice, width = 360) {
  const line = perLine(width);
  const out = { you: null, agent: null, more: false };
  const words = voice?.partial || voice?.heard || '';
  if (words) {
    const live = !!voice.partial;
    // While the user speaks their newest words matter; once heard, the start of the question does.
    out.you = { text: live ? tailOf(words, line - 6) : headOf(words, line - 6), live };
  }
  const prose = stripCardFences(voice?.reply || '').trim();
  if (prose) {
    const list = sentences(prose);
    const speaking = voice.phase === 'speaking';
    let at = list.length - 1;
    if (speaking && voice.sentence) {
      const said = String(voice.sentence).trim();
      const found = list.findIndex(s => s === said || s.includes(said) || said.includes(s));
      if (found >= 0) at = found;
    }
    const budget = 2 * line - 4;
    const now = tailOf(list[at], budget);
    const before = at > 0 ? list[at - 1] : '';
    const past = before && before.length + now.length + 1 <= budget ? before : '';
    out.agent = { past, now, live: speaking, note: false };
    const shown = (past ? 1 : 0) + 1;
    out.more = at + 1 - shown > 0 || at < list.length - 1 || now !== list[at];
  } else if (voice?.note) {
    out.agent = { past: '', now: headOf(voice.note, 2 * line - 4), live: false, note: true };
  }
  return out;
}

/** The turn before this one, as it leaves: the user's line and the end of the reply, one line each. */
export function leavingOf(voice, width = 360) {
  const line = perLine(width);
  const heard = voice?.prevHeard ? headOf(voice.prevHeard, line - 6) : '';
  const list = sentences(stripCardFences(voice?.prevReply || ''));
  const reply = list.length ? tailOf(list[list.length - 1], line) : '';
  return heard || reply ? { heard, reply } : null;
}

/** Where "full reply ↗" goes: the Chat view, at the turn whose reply it is (the newest when the core named none). */
export function fullReplyTarget(voice) {
  return { view: 'chat', sel: String(voice?.replyTurn || '') };
}

/** How long the words stay once the turn is over, ms: a few seconds, a little more for a longer answer. */
export function lingerMs(reply) {
  const n = stripCardFences(String(reply || '')).length;
  return 5000 + Math.min(7000, n * 25);
}
