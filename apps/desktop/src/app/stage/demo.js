// A scripted conversation, for a plain browser (`?fixture=1`) and the tests.
//
// It produces exactly the voice events the stage reads (voice.js), on a clock,
// so the whole stage (orb states, the words, the card that pushes the orb
// aside) can be looked at and screenshot without the app, the core or a
// microphone. Nothing here is shown in the real app: only fixture mode loads it.

const CARD = {
  type: 'list',
  title: 'Today',
  items: [
    { title: 'Dentist booking', sub: 'The clinic on Elm Street has a slot on Thursday at 10:00.', meta: 'open' },
    { title: 'Acme website changes', sub: 'Sam asked for two small edits to the home page.', meta: '1 d' },
    { title: 'Garden seed order', sub: 'The list is in your garden notes; nothing is ordered yet.', meta: '3 d' },
    { title: 'Call with Priya', sub: 'At 16:30, about the trip in May.', meta: '16:30' },
  ],
};

export const DEMO_HEARD = 'What is on my list today?';
export const DEMO_REPLY = `Four things are on your list. The one that can't wait is the dentist: Thursday at 10:00 is the earliest slot. Sam's changes are small, and the seed order can wait for the weekend.\n\n\`\`\`card\n${JSON.stringify(CARD)}\n\`\`\`\n\nShall I book the Thursday slot?`;

/** A mic level that looks recorded: syllables in bursts, breaths between phrases. 0..100. */
export function demoLevel(ms) {
  const t = ms / 1000;
  const phrase = Math.min(1, Math.max(0, 0.62 + Math.sin(t * 2.1 + 0.4))) ** 0.6;
  const syl = 0.55 + 0.45 * Math.sin(t * 17.3) * Math.sin(t * 7.1 + 1.3);
  const grain = 0.85 + 0.15 * Math.sin(t * 61.7);
  return Math.round(Math.max(0, Math.min(1, phrase * syl * grain)) * 92);
}

/** The script: [{at, ev}] in ms. Level frames are generated between 0 and `LISTEN_MS`. */
export const LISTEN_MS = 2700;
export function demoScript() {
  const out = [{ at: 0, ev: { k: 'voice', v: 'listening' } }];
  const words = DEMO_HEARD.split(' ');
  words.forEach((_, i) => out.push({ at: 420 + i * 360, ev: { k: 'partial', text: words.slice(0, i + 1).join(' ') } }));
  out.push({ at: LISTEN_MS, ev: { k: 'voice', v: 'transcribing' } });
  out.push({ at: 2950, ev: { k: 'heard', text: DEMO_HEARD } });
  out.push({ at: 3050, ev: { k: 'loop', v: 'thinking' } });
  out.push({ at: 3300, ev: { k: 'ack', text: 'One moment.' } });
  out.push({ at: 4300, ev: { k: 'stage', text: 'Reading your calendar' } });
  out.push({ at: 5600, ev: { k: 'stage', text: 'Checking your reminders' } });
  let at = 6900;
  const chunks = DEMO_REPLY.match(/[\s\S]{1,14}/g) || [];
  chunks.forEach((delta, i) => { out.push({ at, ev: { k: 'token', delta, started: i === 0 } }); at += 55; });
  out.push({ at: 7100, ev: { k: 'voice', v: 'speaking' } });
  out.push({ at: at + 40, ev: { k: 'reply', text: DEMO_REPLY } });
  out.push({ at: at + 60, ev: { k: 'turn', state: 'completed' } });
  out.push({ at: 16500, ev: { k: 'voice', v: 'idle' } });
  return out.sort((a, b) => a.at - b.at);
}

// Named moments of the script, for `?cue=` and the dev drawer's buttons.
export const CUES = Object.freeze({ listening: 1900, thinking: 3700, working: 5000, speaking: 9400 });

/** Play the script through `feed`. Returns stop(). `holdAt` freezes it at a moment (the mic stays live). */
export function playDemo(feed, { holdAt = Infinity, setTimer = setTimeout, clearTimer = clearTimeout, setTick = setInterval, clearTick = clearInterval, now = () => Date.now() } = {}) {
  const script = demoScript();
  const timers = [];
  let t0 = now();
  // Up to the held moment everything happens at once, so a screenshot of "thinking" is thinking.
  let skip = 0;
  if (Number.isFinite(holdAt)) {
    for (const step of script) if (step.at <= holdAt) { feed(step.ev); skip += 1; }
    t0 = now() - holdAt;
  }
  const holding = Number.isFinite(holdAt);
  if (!holding) for (const step of script.slice(skip)) timers.push(setTimer(() => feed(step.ev), step.at));
  const tick = setTick(() => {
    const ms = now() - t0;
    if (holding ? holdAt < LISTEN_MS : ms < LISTEN_MS) feed({ k: 'level', v: demoLevel(ms) });
  }, 33);
  return () => { timers.forEach(clearTimer); clearTick(tick); };
}
