// The agent's voice has no level meter yet: the core says *that* it is speaking
// and *what* it says, not how loud each instant is. Until a TTS level frame
// exists, the orb's speaking waves are driven by an envelope synthesised from
// the words: one soft pulse per syllable at the speaking rate, a short gap at
// a comma, a longer one at a full stop. It is an honest approximation, timed
// from text, and it is replaced the moment a real level arrives (Orb.jsx).

export const SPEAK_WPM = 165;
const ATTACK = 45;
const RELEASE = 190;
const CAP = 512;

/** Syllables in a word, near enough: its vowel groups, less a silent final e. */
export function syllables(word) {
  const w = String(word || '').toLowerCase().replace(/[^a-zÀ-ɏ؀-ۿ0-9]/g, '');
  if (!w) return 0;
  if (/^[0-9]+$/.test(w)) return Math.min(4, w.length);
  // Arabic has no written short vowels: count letters instead.
  if (/[؀-ۿ]/.test(w)) return Math.max(1, Math.round(w.length / 2.5));
  const groups = w.replace(/e$/, '').match(/[aeiouyÀ-ɏ]+/g);
  return Math.max(1, groups ? groups.length : 1);
}

/** Text to pulses: [{t, a}], t in ms from `start`, a the pulse height 0..1. Pure. */
export function schedule(text, start = 0, wpm = SPEAK_WPM) {
  const out = [];
  // English runs about 1.45 syllables a word.
  const syl = 60000 / (wpm * 1.45);
  let t = start;
  const words = String(text || '').split(/\s+/).filter(Boolean);
  for (const word of words) {
    const n = syllables(word);
    for (let i = 0; i < n; i += 1) {
      // The first syllable of a word carries the stress.
      out.push({ t, a: i === 0 ? 1 : 0.62 });
      t += syl;
    }
    if (n > 0) t += syl * 0.18;
    if (/[.!?:;؟]["')\]]?$/.test(word)) t += 340;
    else if (/[,،—-]$/.test(word)) t += 160;
  }
  return { pulses: out, end: t };
}

export function pulseAt(dt) {
  if (dt < 0) return 0;
  if (dt < ATTACK) return dt / ATTACK;
  const k = (dt - ATTACK) / RELEASE;
  return k >= 1 ? 0 : (1 - k) * (1 - k);
}

// The streaming form: text arrives in pieces, pulses queue up behind the ones
// still to play. Fixed-size ring, nothing allocated while sampling.
export function createEnvelope({ wpm = SPEAK_WPM } = {}) {
  const times = new Float64Array(CAP);
  const amps = new Float32Array(CAP);
  let head = 0;
  let count = 0;
  let end = 0;
  let carry = '';

  function add(text, now) {
    const { pulses, end: until } = schedule(text, Math.max(now, end), wpm);
    for (const p of pulses) {
      if (count === CAP) { head = (head + 1) % CAP; count -= 1; }
      const at = (head + count) % CAP;
      times[at] = p.t;
      amps[at] = p.a;
      count += 1;
    }
    end = until;
  }

  return {
    /** Add streamed text. A word cut in half by the stream waits for its other half. */
    push(delta, now) {
      const text = carry + String(delta || '');
      const cut = text.search(/\S+$/);
      if (cut < 0 || /\s$/.test(text)) { carry = ''; add(text, now); return; }
      carry = text.slice(cut);
      add(text.slice(0, cut), now);
    },
    /** The stream ended: play the held word. */
    flush(now) {
      if (carry) add(carry, now);
      carry = '';
    },
    /** Speak exactly this (a sentence the core says is being spoken now). */
    say(text, now) {
      head = 0; count = 0; end = now; carry = '';
      add(text, now);
    },
    sample(now) {
      while (count > 0 && now - times[head] > ATTACK + RELEASE) { head = (head + 1) % CAP; count -= 1; }
      let level = 0;
      for (let i = 0; i < count && i < 6; i += 1) {
        const at = (head + i) % CAP;
        if (times[at] > now) break;
        level += amps[at] * pulseAt(now - times[at]);
      }
      return level > 1 ? 1 : level;
    },
    done: now => count === 0 && now >= end && !carry,
    reset() { head = 0; count = 0; end = 0; carry = ''; },
    get pending() { return count; },
  };
}
