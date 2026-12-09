// The fixture document: a SYNTHETIC app state shaped exactly like the core's (core/app_state.py `build`), built
// around "now" so countdowns count and ages read as minutes. Every person, place and task here is invented.
//
//   ?fixture=1 normal · ?fixture=empty · ?fixture=long · ?fixture=offline   (fixtures/transport.js)
import { fixtureLife } from './life.js';

const HOUR = 3600;

/** "2026-03-12" for the local day of `sec`. */
export function isoDay(sec) {
  const d = new Date(sec * 1000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/** Epoch seconds of `hh:mm` on the local day of `sec`. */
export function at(sec, hh, mm = 0) {
  const d = new Date(sec * 1000);
  d.setHours(hh, mm, 0, 0);
  return Math.floor(d.getTime() / 1000);
}

const VOICES = [
  { id: 'af_heart', label: 'Heart', accent: 'American', gender: 'female', quality: 'A', recommended: true, current: true,
    profile: { speed: 1.0, expressiveness: 'normal', pause: 'normal', volume: 1.0 } },
  { id: 'am_michael', label: 'Michael', accent: 'American', gender: 'male', quality: 'B', recommended: false, current: false,
    profile: { speed: 1.05, expressiveness: 'low', pause: 'short', volume: 1.0 } },
  { id: 'bf_emma', label: 'Emma', accent: 'British', gender: 'female', quality: 'B', recommended: false, current: false,
    profile: { speed: 0.95, expressiveness: 'high', pause: 'long', volume: 1.0 } },
];

export function fixtureSettings(over = {}) {
  return {
    agent_name: 'Personal Agent',
    quiet_hours: [23, 7],
    digest_times: ['08:00', '14:00', '21:00'],
    autonomy: 'safe',
    voice: 'af_heart',
    mic_mode: 'push_to_talk',
    spoken_replies: true,
    accent: 'teal',
    voice_speed: 1.0,
    voice_expressiveness: 'normal',
    voice_pause: 'normal',
    voices: VOICES.map(v => ({ ...v, profile: { ...v.profile } })),
    options: {
      autonomy: ['off', 'safe', 'full'],
      mic_mode: ['push_to_talk', 'wake_word'],
      voice: VOICES.map(v => v.id),
      voice_speed: ['0.80', '0.85', '0.90', '0.95', '1.00', '1.05', '1.10', '1.15', '1.20'],
      voice_expressiveness: ['low', 'normal', 'high'],
      voice_pause: ['short', 'normal', 'long'],
      accent: ['teal', 'violet', 'blue', 'amber', 'rose', 'lime'],
    },
    ...over,
  };
}

export function fixtureState(now) {
  const day = isoDay(now);
  return {
    at: now,
    last_seen: now - 3 * HOUR,
    stage: { scene: 'calm', items: [] },
    today: {
      date: day,
      next: { line: 'Book the dentist for Thursday at 10:00', why: 'The earliest slot this week, and it tends to go by noon.', at: now - 1200, by: 'agent' },
      events: [
        { id: 'e:standup', start: at(now, 9, 30), end: at(now, 9, 45), title: 'Team stand-up', where: 'Video call', calendar: 'Work' },
        { id: 'e:review', start: at(now, 15), end: at(now, 16), title: 'Design review: Acme website', where: 'Room 2', calendar: 'Work' },
        { id: 'e:priya', start: at(now, 16, 30), end: at(now, 17), title: 'Call with Priya', where: '', calendar: 'Personal' },
        { id: 'e:climb', start: at(now, 19), end: at(now, 20, 30), title: 'Climbing with Sam', where: 'Climbing centre', calendar: 'Personal' },
      ],
      reminders: [
        { id: 'r1', when: at(now, 8), text: 'Water the tomato seedlings', state: at(now, 8) <= now ? 'due' : 'upcoming' },
        { id: 'r2', when: at(now, 13, 30), text: 'Send Alex the slides from Monday', state: at(now, 13, 30) <= now ? 'due' : 'upcoming' },
        { id: 'r3', when: at(now, 18), text: 'Pick up the parcel at the post office', state: at(now, 18) <= now ? 'due' : 'upcoming' },
      ],
      today3: [
        { n: 1, text: 'Finish the Acme home page edits Sam asked for', done: true },
        { n: 2, text: 'Book the dentist', done: false },
        { n: 3, text: 'Order seeds for the garden', done: false },
      ],
    },
    strip: {
      live: [
        { id: 'task:t42', kind: 'task', title: 'Tidy the Downloads folder', step: 'Moving PDFs into Documents/Receipts', started: now - 420, steps_done: 3, steps_total: 5, can_stop: true },
        { id: 'job:morning_brief', kind: 'job', title: 'Morning brief', step: '', started: now - 40, steps_done: 0, steps_total: 0, can_stop: false },
      ],
      needs_you: [
        { id: 'appr:a1', kind: 'approval', title: 'Email the summary to alex@example.com', risk: 'high', expires: now + 240, created: now - 60,
          detail: 'To: alex@example.com\nSubject: Acme site review, summary\n\nHi Alex,\nThe home page edits are in. Two questions are\nleft for Thursday; the notes are attached.\n\nSam' },
        { id: 'q:q7', kind: 'question', title: 'Should the meeting notes go in the Acme folder or in Notes?', options: ['Acme folder', 'Notes'] },
      ],
      away: [
        { at: now - 2 * HOUR, kind: 'alarm', title: 'Reminder', text: 'Water the tomato seedlings', ref: 'r1' },
        { at: now - 2.5 * HOUR, kind: 'task', title: 'Rename the trip photos', text: 'Renamed 48 photos in Pictures/Trip by date taken.', ref: 'task:t40' },
        { at: now - 2.6 * HOUR, kind: 'job', title: 'Morning brief', text: 'Three meetings today; the design review moved to 15:00.', ref: '' },
        { at: now - 2.8 * HOUR, kind: 'note', title: 'Learned', text: 'Learned: you prefer short answers before 9:00.', ref: '' },
      ],
    },
    memory: {
      files: [
        { id: 'me', title: 'About you', facts: 14, updated: now - 5 * HOUR },
        { id: 'projects/acme-website', title: 'Acme website', facts: 9, updated: now - 26 * HOUR },
        { id: 'projects/garden-notes', title: 'Garden notes', facts: 6, updated: now - 3 * 24 * HOUR },
        { id: 'people/sam', title: 'Sam', facts: 4, updated: now - 2 * 24 * HOUR },
        { id: 'lessons', title: 'Lessons', facts: 7, updated: now - 8 * HOUR },
      ],
    },
    cards: [
      { id: 'c3', at: now - 2.6 * HOUR, kind: 'brief', section: 'Morning', headline: 'Three meetings today', detail: 'The design review moved to 15:00.', buttons: [] },
    ],
    life: fixtureLife(now),
    health: {
      checks: [
        { name: 'core', ok: true, detail: 'running' },
        { name: 'brain', ok: true, detail: 'ready' },
        { name: 'speech to text', ok: true, detail: 'whisper.cpp on 127.0.0.1:47811' },
        { name: 'text to speech', ok: true, detail: 'Kokoro on 127.0.0.1:47812' },
        { name: 'calendar', ok: false, detail: 'Calendar access is off: allow it in System Settings, Privacy & Security, Calendars.' },
      ],
      settings: fixtureSettings(),
      voice: { language: 'en', silence_s: 1.2 },
      model: { provider: 'openrouter', model: 'anthropic/claude-sonnet-4.5' },
      failures: {
        window_s: 86400,
        healed: 2,
        needs_you: 0,
        by_area: { 'text to speech': 2 },
        open: [],
      },
      notes: [],
    },
  };
}

/** What `app_get` answers for the normal fixture: a memory file and a task, by id. */
export function fixtureItems(now) {
  return {
    memory_file: {
      me: {
        id: 'me',
        title: 'About you',
        sections: [
          { name: 'Basics', facts: [
            { text: 'Works as a product designer at a small studio.', date: isoDay(now - 40 * 86400), source: 'chat', pinned: true },
            { text: 'Lives with Sam; they climb together on Thursdays.', date: isoDay(now - 12 * 86400), source: 'chat', pinned: false },
          ] },
          { name: 'Preferences', facts: [
            { text: 'Prefers short answers before 9:00.', date: isoDay(now - 3 * 3600), source: 'learned', pinned: false },
            { text: 'Likes meetings after 10:00.', date: isoDay(now - 9 * 86400), source: 'voice', pinned: false },
          ] },
        ],
      },
      'projects/acme-website': {
        id: 'projects/acme-website',
        title: 'Acme website',
        sections: [
          { name: 'Facts', facts: [
            { text: 'The client contact is Alex (alex@example.com).', date: isoDay(now - 20 * 86400), source: 'chat', pinned: false },
            { text: 'Launch is planned for the end of next month.', date: isoDay(now - 6 * 86400), source: 'chat', pinned: false },
          ] },
        ],
      },
    },
    task: {
      t42: {
        id: 't42',
        goal: 'Tidy the Downloads folder',
        state: 'running',
        legs: [
          { n: 1, title: 'List what is in Downloads', state: 'done', summary: '' },
          { n: 2, title: 'Sort by type', state: 'done', summary: '' },
          { n: 3, title: 'Move receipts to Documents/Receipts', state: 'done', summary: '' },
          { n: 4, title: 'Move images to Pictures/Downloads', state: 'todo', summary: '' },
          { n: 5, title: 'List what is left for you to decide', state: 'todo', summary: '' },
        ],
        files: [],
        result: '',
      },
    },
  };
}
