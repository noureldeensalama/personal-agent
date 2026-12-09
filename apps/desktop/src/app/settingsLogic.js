// What the Settings view works out from what the user types: quiet hours and the digest times. Pure, like
// logic.js, and tested the same way (tests/settingsLogic.test.mjs).

// "23 to 7", "23:00-07:00", "11pm to 8am", "0-8" -> [from, to] in whole hours; null when unreadable.
export function parseQuiet(text) {
  const hours = [];
  const re = /(\d{1,2})(?::(\d{2}))?\s*(am|pm)?/gi;
  let m;
  while ((m = re.exec(String(text || ''))) && hours.length < 3) {
    let h = Number(m[1]);
    const ap = (m[3] || '').toLowerCase();
    if (ap === 'pm' && h < 12) h += 12;
    if (ap === 'am' && h === 12) h = 0;
    if (h === 24) h = 0;
    if (h > 23) return null;
    hours.push(h);
  }
  if (hours.length !== 2 || hours[0] === hours[1]) return null;
  return hours;
}

export function quietText(range) {
  if (!Array.isArray(range) || range.length !== 2) return '';
  return `${String(range[0]).padStart(2, '0')}:00 to ${String(range[1]).padStart(2, '0')}:00`;
}

// "15:00" (or "3pm", "15") -> "15:00"; '' when unreadable.
export function parseClock(text) {
  const m = /^\s*(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\s*$/i.exec(String(text || ''));
  if (!m) return '';
  let h = Number(m[1]);
  const min = Number(m[2] || 0);
  const ap = (m[3] || '').toLowerCase();
  if (ap === 'pm' && h < 12) h += 12;
  if (ap === 'am' && h === 12) h = 0;
  if (h > 23 || min > 59) return '';
  return `${String(h).padStart(2, '0')}:${String(min).padStart(2, '0')}`;
}

// The digest runs morning, afternoon, night. The afternoon one is the one between 11:00 and 19:00
// (else the middle one): the one Settings lets the user move.
export function afternoonIndex(times) {
  const list = Array.isArray(times) ? times : [];
  const at = list.findIndex(t => { const h = Number(String(t).slice(0, 2)); return h >= 11 && h < 19; });
  if (at >= 0) return at;
  return list.length >= 3 ? 1 : -1;
}

const PROVIDERS = { openrouter: 'OpenRouter', anthropic: 'Anthropic', openai: 'OpenAI', ollama: 'Ollama' };

// `health.model` ({provider, model}, chosen in setup) as the Model row says it: "OpenRouter · model-id". Null when
// setup has not picked one yet (missing, `{}`, or blank strings), so the row can offer to run setup again.
export function modelLine(model) {
  const m = model && typeof model === 'object' ? model : {};
  const id = String(m.model || '').trim();
  const key = String(m.provider || '').trim();
  if (!id) return null;
  const provider = PROVIDERS[key.toLowerCase()] || key;
  return provider ? `${provider} · ${id}` : id;
}
