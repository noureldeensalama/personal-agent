// The conversation the fixture core answers `app_get chat` with: a SYNTHETIC
// morning for the normal fixture, nothing for the empty one, and 260 messages
// for the long one, paged 60 at a time.
const PAGE = 60;

const TABLE = [
  'Three things are open this week, oldest first:',
  '',
  '| What | Waiting | Next step |',
  '|---|---:|---|',
  '| Dentist booking | 3 d | pick Thursday 10:00 or Friday 14:00 |',
  '| Acme home page edits | 1 d | two small changes from Sam |',
  '| Garden seed order | 5 h | the list is in your garden notes |',
  '',
  'Do the **dentist** first: the Thursday slot tends to go by noon.',
].join('\n');

const CARD = [
  'Here is your day.',
  '',
  '```card',
  JSON.stringify({ type: 'timeline', title: 'Today', items: [
    { time: '09:30', title: 'Team stand-up', sub: 'Video call', state: 'done' },
    { time: '15:00', title: 'Design review: Acme website', sub: 'Room 2', state: 'next' },
    { time: '19:00', title: 'Climbing with Sam', state: 'next' },
  ] }),
  '```',
  '',
  'Nothing clashes. The call with Priya is at 16:30.',
].join('\n');

const STEPS = [
  '## The plan for the Downloads folder',
  '',
  '1. List everything older than 30 days.',
  '2. Move receipts to Documents/Receipts and images to Pictures/Downloads.',
  '3. Leave anything unclear in place and list it for you.',
  '',
  '- Nothing is deleted.',
  '- Nothing leaves this computer.',
  '',
  'The rule it uses for receipts:',
  '',
  '```python',
  'is_receipt = name.lower().endswith(".pdf") and "invoice" in text.lower()',
  '```',
  '',
  '> You asked for it to be done by Friday.',
].join('\n');

/** The normal morning: the user's words and the agent's replies with a table, a card, a plan and code; one by voice, one from the phone. */
export function morning(at) {
  const rows = [
    ['user', "what's on today?", at - 7200, 'app', 'app-0700'],
    ['assistant', CARD, at - 7190, 'app', 'app-0700'],
    ['user', 'what is still open this week?', at - 3600, 'voice', 'v-0800'],
    ['assistant', TABLE, at - 3590, 'voice', 'v-0800'],
    ['user', 'remind me to send Alex the slides at half one', at - 3000, 'app', 'app-0810'],
    ['assistant', 'Done: I will remind you at 13:30 to send Alex the slides from Monday.', at - 2990, 'app', 'app-0810'],
    ['user', 'can you tidy my Downloads folder?', at - 1800, 'app', 'app-0830'],
    ['assistant', STEPS, at - 1780, 'app', 'app-0830'],
    ['user', 'is the design review still at 3?', at - 600, 'phone', 'phone-0850'],
    ['assistant', 'Yes, 15:00 in Room 2.', at - 595, 'phone', 'phone-0850'],
  ];
  return rows.map(([role, text, t, origin, turn], n) => ({ n, role, text, at: t, origin, turn }));
}

const LONG_WORDS = 'This reply is long on purpose: it keeps going with plain words so a row wraps over several lines and the window has something real to measure. ';

/** 260 messages: every fifth reply is long, every seventh has a list, the oldest have no time. */
export function longChat(at) {
  return Array.from({ length: 260 }, (_, n) => {
    const user = n % 2 === 0;
    const text = user ? `Question ${n / 2 + 1}: what about item ${n}?`
      : n % 10 === 1 ? LONG_WORDS.repeat(8)
        : n % 14 === 3 ? `Three things:\n\n- one\n- two\n- three for row ${n}`
          : `Answer to question ${(n + 1) / 2}.`;
    return { n, role: user ? 'user' : 'assistant', text, at: n < 100 ? 0 : at - (260 - n) * 120, origin: n % 9 === 0 ? 'voice' : '', turn: n < 100 ? '' : `t${Math.floor(n / 2)}` };
  });
}

/** `app_get chat` with `id` the cursor ("" = the newest page), as app_state.chat_page answers it. */
export function chatMaker(all, session = 'fixture-session') {
  return id => {
    const want = String(id ?? '').trim();
    const end = want === '' || Number.isNaN(Number(want)) ? all.length : Math.max(0, Math.min(all.length, Number(want)));
    const start = Math.max(0, end - PAGE);
    return { session, messages: all.slice(start, end), before: start, more: start > 0, total: all.length };
  };
}
