// The notch's rules, pure: what the always-on-top pill shows for a given app document, live reply and link, and
// how big it (and its window) must be. No React, no socket, no clock of its own, so tests/notch.test.mjs drives
// every rule directly.
//
// Precedence, highest first (one thing at a time; the main window has room for the rest):
//   offline  >  starting  >  an approval waiting  >  what just happened to an answer  >  not set up  >
//   cannot answer  >  a reply streaming  >  a question waiting  >  thinking / working  >  ready
// An approval outranks everything the agent can do because nothing runs until the user answers it; a dead link
// outranks the approval because an answer could not reach the core anyway.
import { presenceOf } from '../app/presence.js';
import { needsRows } from '../app/logic.js';

/* ---- geometry (notch.css uses the same numbers) ------------------------------------------------------------ */

export const REST = Object.freeze({ w: 220, h: 34 });   // the smallest pill; it widens to fit its line
export const REST_MAX_W = 320;
export const REPLY_W = 380;
export const CARD_W = 400;
// The card's rows, in px. notch.css sets these exact line heights and gaps, so the card the CSS draws and the
// window Rust sizes are the same box.
export const CARD = Object.freeze({
  head: 34,          // the pill's own row stays on top as the card's header
  padX: 14,
  risk: 20,          // "High risk" (18 + 2 below)
  titleLine: 20,
  titleMax: 2,
  detailGap: 8,      // above the exact action
  detailPad: 16,     // its padding (7 + 7) and border (1 + 1)
  detailLine: 18,
  detailMax: 6,
  actionsGap: 12,
  actions: 32,
  padBottom: 14,
});
// Characters per line, a little under what fits, so an estimate errs toward one line too many (the exact action
// absorbs the slack) rather than a clipped line.
const TITLE_CHARS = 48;
const DETAIL_CHARS = 46;
export const REPLY_CHARS = 54;
// The resting pill's row: padding (13 + 14), the orb (12) and its gap (9), and about 6.9 px a character at 13 px.
const ROW_CHROME = 48;
const ROW_CHAR_PX = 6.9;
// Room the window keeps around the pill for its shadow. Small on purpose: the transparent margin still takes
// clicks meant for whatever is under it.
export const FRAME = Object.freeze({ side: 8, top: 4, bottom: 14 });

/* ---- timing ---------------------------------------------------------------------------------------------- */

export const REPLY_HOLD_MS = 6000;    // a finished reply stays this long, then the pill rests
export const REPLY_STALE_MS = 30000;  // a reply that stopped streaming without a final frame is over
export const NOTE_MS = 2200;          // "Allowed once." after an answer
export const EXPIRED_GRACE_S = 10;    // an approval past its clock is shown as expired this long, then let go
export const SETTLE_MS = 320;         // the collapse's duration plus a frame: when the window may shrink after it

/* ---- the model: the app document, the link and the latest reply -------------------------------------------- */

export function initialModel() {
  return { data: null, link: 'connecting', reply: null };
}

/** One frame from the core -> the next model (the same object when nothing changed). */
export function reduce(model, frame, nowMs) {
  if (!frame || typeof frame !== 'object') return model;
  const { role } = frame;
  if (role === 'app_state') {
    if (!frame.data || typeof frame.data !== 'object') return model;
    return { ...model, data: frame.data, link: 'live' };
  }
  if (role === 'app_delta') {
    // A delta before the first document has nothing to patch (the client asks for the document instead).
    if (!model.data || !frame.data || typeof frame.data !== 'object') return model;
    let changed = false;
    const data = { ...model.data };
    for (const key of Object.keys(frame.data)) {
      if (!Object.is(data[key], frame.data[key])) { data[key] = frame.data[key]; changed = true; }
    }
    return changed ? { ...model, data } : model;
  }
  if (role === 'app_reply') {
    // `text` is the whole reply so far, about ten frames a second, then one with `final: true`.
    if (typeof frame.text !== 'string') return model;
    return {
      ...model,
      reply: { turn: String(frame.turn || ''), text: frame.text, final: frame.final === true, origin: String(frame.origin || ''), at: nowMs },
    };
  }
  return model;
}

/** A delta arrived before any document: ask for the whole one. */
export function wantsState(model, frame) {
  return !!frame && frame.role === 'app_delta' && !model.data;
}

/** The link went up or down. */
export function withLink(model, up) {
  const link = up ? 'live' : 'offline';
  return model.link === link ? model : { ...model, link };
}

/* ---- words ----------------------------------------------------------------------------------------------- */

// Markdown that would show as stray marks: a heading, quote or list marker at the start, and paired emphasis or
// code. Marks inside words stay (a path like ~/Downloads/trip_photos, a snake_case name).
const LEAD = /^\s*(?:#{1,6}\s+|>\s*|[-*•+]\s+|\d+[.)]\s+)/;
function plain(line) {
  return line
    .replace(LEAD, '')
    .replace(/(\*\*|__)(?=\S)(.+?)(?<=\S)\1/g, '$2')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/(^|[\s(])[*_](?=\S)(.+?)(?<=\S)[*_](?=$|[\s).,;:!?])/g, '$1$2');
}

/** The newest line of a reply, short enough for the pill: its last words when it is long ("…the rest of it"). */
export function latestLine(text, max = REPLY_CHARS) {
  const lines = String(text || '').split('\n').map(l => plain(l).replace(/\s+/g, ' ').trim()).filter(Boolean);
  const line = lines[lines.length - 1] || '';
  if (line.length <= max) return line;
  const cut = line.length - (max - 1);
  let tail = line.slice(cut);
  // Cut in the middle of a word: start at the next whole one when it is near.
  const space = tail.indexOf(' ');
  if (line[cut - 1] !== ' ' && space >= 0 && space < max / 3) tail = tail.slice(space + 1);
  return `…${tail.trimStart()}`;
}

/** "3:42" from seconds left. */
export function clockLeft(seconds) {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/* ---- the approval ---------------------------------------------------------------------------------------- */

/** The approvals the pill may show, oldest first as the core orders them; one answered here is gone at once. */
export function approvalsOf(data, nowS, answered = null) {
  return needsRows(data?.strip?.needs_you).filter(n => {
    if (n.kind !== 'approval') return false;
    if (answered && answered.has(n.id)) return false;
    const expires = Number(n.expires) || 0;
    return !(expires > 0 && nowS - expires > EXPIRED_GRACE_S);
  });
}

const wrapped = (line, chars) => Math.max(1, Math.ceil(line.length / chars));

/** How many lines the title and the exact action take in the card (estimated, clamped). */
export function cardLines(item) {
  const title = String(item?.title || '').trim();
  const titleLines = Math.min(CARD.titleMax, wrapped(title, TITLE_CHARS));
  const detail = String(item?.detail || '').replace(/\s+$/, '');
  let detailLines = 0;
  if (detail) {
    for (const line of detail.split('\n')) {
      detailLines += wrapped(line, DETAIL_CHARS);
      if (detailLines >= CARD.detailMax) break;
    }
    detailLines = Math.min(CARD.detailMax, detailLines);
  }
  return { titleLines, detailLines };
}

/** The card's size for one approval. */
export function cardSize(item) {
  const { titleLines, detailLines } = cardLines(item);
  let h = CARD.head + titleLines * CARD.titleLine + CARD.actionsGap + CARD.actions + CARD.padBottom;
  if (item?.risk === 'high') h += CARD.risk;
  if (detailLines) h += CARD.detailGap + CARD.detailPad + detailLines * CARD.detailLine;
  return { w: CARD_W, h };
}

/** The resting pill, as wide as its line needs (in 20 px steps, so a small change of words does not resize the
 *  window), between REST.w and REST_MAX_W; longer lines end in an ellipsis. */
export function restSize(line) {
  const want = ROW_CHROME + String(line || '').length * ROW_CHAR_PX;
  return { w: Math.min(REST_MAX_W, Math.max(REST.w, Math.ceil(want / 20) * 20)), h: REST.h };
}

/* ---- the view -------------------------------------------------------------------------------------------- */

/** Whether a reply is still worth showing, and whether it is still streaming. */
export function replyPhase(reply, nowMs) {
  if (!reply || !reply.text.trim()) return '';
  const age = nowMs - reply.at;
  if (reply.final) return age <= REPLY_HOLD_MS ? 'done' : '';
  return age <= REPLY_STALE_MS ? 'streaming' : '';
}

const ORB = { idle: 'ready', listening: 'thinking', thinking: 'thinking', speaking: 'answering', working: 'working', error: 'error', 'needs-you': 'ready', asleep: 'offline' };
// ('needs-you' reaches this table only for an approval past its grace that the core still lists: nothing to show.)

/**
 * What the pill shows now.
 * -> { mode: 'rest' | 'reply' | 'approval' | 'note',
 *      state: the orb ('ready' | 'thinking' | 'answering' | 'working' | 'needs-you' | 'error' | 'setup' | 'offline' | 'starting'),
 *      line, tone: '' | 'bad' | 'ok', size: {w, h},
 *      approval, index, waiting, left (seconds, or null when untimed), expired }
 */
export function notchView({ model, name, nowMs, note = null, answered = null }) {
  const nowS = nowMs / 1000;
  const data = model.data;
  const rest = (state, line, tone = '') => ({ mode: 'rest', state, line, tone, size: restSize(line) });
  if (model.link === 'offline') return rest('offline', `${name} is not connected`, 'bad');
  if (!data) return rest('starting', `${name} is starting`);

  const freshNote = note && nowMs - note.at <= NOTE_MS ? note : null;
  const approvals = approvalsOf(data, nowS, answered);
  if (approvals.length) {
    const approval = approvals[0];
    const expires = Number(approval.expires) || 0;
    const left = expires > 0 ? Math.max(0, expires - nowS) : null;
    // A failed answer is said where the user is looking: the card's own top line.
    const failed = freshNote && !freshNote.ok ? freshNote : null;
    const more = approvals.length > 1 ? ` · 1 of ${approvals.length}` : '';
    return {
      mode: 'approval',
      state: 'needs-you',
      line: failed ? failed.message : `${name} wants to${more}`,
      tone: failed ? 'bad' : '',
      size: cardSize(approval),
      approval,
      index: 0,
      waiting: approvals.length,
      left,
      expired: left !== null && left <= 0,
    };
  }
  if (freshNote) return { mode: 'note', state: freshNote.ok ? 'ready' : 'error', line: freshNote.message, tone: freshNote.ok ? 'ok' : 'bad', size: restSize(freshNote.message) };

  if (data.health?.model && !data.health.model.provider) return rest('setup', `${name} needs a model to start`);

  const live = data.strip?.live || [];
  const replying = replyPhase(model.reply, nowMs);
  const phase = replying === 'streaming' ? 'replying' : live.some(l => l && l.kind === 'turn') ? 'thinking' : 'idle';
  const presence = presenceOf({ data, phase, link: 'live', name });
  if (presence.state === 'error') return rest('error', presence.line, 'bad');

  if (replying) {
    const line = latestLine(model.reply.text);
    if (line) return { mode: 'reply', state: replying === 'streaming' ? 'answering' : 'ready', line, tone: '', size: { w: REPLY_W, h: REST.h } };
  }

  const questions = needsRows(data.strip?.needs_you).filter(n => n.kind === 'question').length;
  if (questions) return rest('needs-you', questions === 1 ? `${name} has a question` : `${name} has ${questions} questions`);

  return rest(ORB[presence.state] || 'ready', presence.line);
}

/* ---- the window ------------------------------------------------------------------------------------------ */

/** The window around a pill of this size: the pill plus room for its shadow. */
export function windowSize(size) {
  return { w: size.w + FRAME.side * 2, h: size.h + FRAME.top + FRAME.bottom };
}

const same = (a, b) => !!a && !!b && a.w === b.w && a.h === b.h;

/**
 * How the window follows the pill. Growing, the window takes the bigger box first, so the pill has room to grow
 * into; shrinking, it waits until the pill has settled, so nothing is cut off mid-collapse.
 * -> { now: size to set at once, or null; later: size to set after SETTLE_MS, or null }
 */
export function resizePlan(current, target) {
  if (!current) return { now: target, later: null };
  if (same(current, target)) return { now: null, later: null };
  const union = { w: Math.max(current.w, target.w), h: Math.max(current.h, target.h) };
  const now = same(union, current) ? null : union;
  const later = same(union, target) ? null : target;
  return { now, later };
}
