// The voice by ear: what the Settings view says about the agent's
// voices and their sound. Pure functions over health.settings, so they are
// tested without a window (tests/voiceLogic.test.mjs).

export const EXPRESSION = { low: 'Steady', normal: 'Natural', high: 'Lively' };
export const PAUSE = { short: 'Short', normal: 'Normal', long: 'Long' };
const SPEED = { min: 0.8, max: 1.2, step: 0.05 };

const num = v => (typeof v === 'number' ? v : Number.parseFloat(v));

// "1.05×": how much faster than the voice's own pace.
export function speedText(value) {
  const v = num(value);
  return `${(Number.isFinite(v) && v > 0 ? v : 1).toFixed(2)}×`;
}

// The slider's range from the values the core accepts ("0.80" … "1.20").
export function speedRange(options) {
  const steps = (options?.voice_speed || []).map(num).filter(Number.isFinite).sort((a, b) => a - b);
  if (steps.length < 2) return { ...SPEED };
  return { min: steps[0], max: steps[steps.length - 1], step: Math.round((steps[1] - steps[0]) * 100) / 100 || SPEED.step };
}

// A speed on the slider's steps, inside its range.
export function snapSpeed(value, range = SPEED) {
  const v = num(value);
  if (!Number.isFinite(v)) return null;
  const clamped = Math.min(range.max, Math.max(range.min, v));
  return Math.round(Math.round(clamped / range.step) * range.step * 100) / 100;
}

// Every installed voice as the core lists it, the live one marked. An older
// core sends no `voices` (only options.voice): then there is no list, and the
// view keeps its plain select.
export function voiceRows(settings) {
  const s = settings || {};
  if (!Array.isArray(s.voices)) return [];
  return s.voices
    .filter(r => r && r.id)
    .map(r => ({ ...r, label: r.label || r.id, current: s.voice ? r.id === s.voice : !!r.current }));
}

// "British · male · medium"
export function voiceSub(row) {
  return [row.accent, row.gender, row.quality].filter(Boolean).join(' · ');
}

// The live voice's sound: the settings' own fields, else the current row's profile.
export function liveProfile(settings) {
  const s = settings || {};
  const row = (s.voices || []).find(r => r && r.id === s.voice);
  const p = row?.profile || {};
  const speed = num(s.voice_speed) > 0 ? num(s.voice_speed) : num(p.speed) > 0 ? num(p.speed) : null;
  return {
    speed,
    expressiveness: s.voice_expressiveness || p.expressiveness || '',
    pause: s.voice_pause || p.pause || '',
  };
}

// "1.05× · natural · normal pauses", for a row's own sound.
export function profileText(profile) {
  if (!profile) return '';
  const parts = [];
  if (num(profile.speed) > 0) parts.push(speedText(profile.speed));
  if (EXPRESSION[profile.expressiveness]) parts.push(EXPRESSION[profile.expressiveness].toLowerCase());
  if (PAUSE[profile.pause]) parts.push(`${profile.pause} pauses`);
  return parts.join(' · ');
}

// Whether the core can take the sound settings (it lists their values).
export function canTune(settings) {
  const o = settings?.options || {};
  return !!(o.voice_speed?.length && o.voice_expressiveness?.length && o.voice_pause?.length && settings?.voice);
}
