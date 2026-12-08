// Plain formatting for the app window. Everything takes epoch seconds, as the
// core sends them, and a `now` so nothing here reads the clock itself.
const pad = n => String(n).padStart(2, '0');

export function hhmm(sec) {
  if (!sec) return '';
  const d = new Date(sec * 1000);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function hourKey(sec) {
  const d = new Date(sec * 1000);
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}-${d.getHours()}`;
}

function sameDay(a, b) {
  const x = new Date(a * 1000);
  const y = new Date(b * 1000);
  return x.getFullYear() === y.getFullYear() && x.getMonth() === y.getMonth() && x.getDate() === y.getDate();
}

const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

// "14:05" today, "Thu 14:05" otherwise.
export function when(sec, now) {
  if (!sec) return '';
  if (sameDay(sec, now)) return hhmm(sec);
  const d = new Date(sec * 1000);
  if (Math.abs(now - sec) < 6 * 86400) return `${DAYS[d.getDay()].slice(0, 3)} ${hhmm(sec)}`;
  return `${d.getDate()} ${MONTHS[d.getMonth()].slice(0, 3)}`;
}

// "3 min", "2 h", "4 d": how long ago (or how far ahead) without a sign.
export function span(seconds) {
  const s = Math.abs(Math.round(seconds));
  if (s < 60) return `${s} s`;
  // Whole minutes first, then hours and the minutes left: 2 h 59 min 40 s is "3 h", never "2 h 60 min".
  const mins = Math.round(s / 60);
  if (mins < 60) return `${mins} min`;
  if (mins < 1440) {
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    return m && h < 6 ? `${h} h ${m} min` : `${h} h`;
  }
  return `${Math.round(s / 86400)} d`;
}

export function ago(sec, now) {
  if (!sec) return 'never';
  const diff = now - sec;
  if (diff < 45) return 'just now';
  return `${span(diff)} ago`;
}

// "2 h" for an event's length; nothing for one with no end.
export function duration(start, end) {
  return end > start ? span(end - start) : '';
}

export function until(sec, now) {
  const diff = sec - now;
  if (diff <= 0) return 'now';
  return `in ${span(diff)}`;
}

// "4:07" for an approval that is about to lapse.
export function clock(secondsLeft) {
  const s = Math.max(0, Math.round(secondsLeft));
  return `${Math.floor(s / 60)}:${pad(s % 60)}`;
}

export function number(n) {
  if (typeof n !== 'number' || !Number.isFinite(n)) return '0';
  const fixed = Number.isInteger(n) ? String(n) : n.toFixed(2);
  const [whole, frac] = fixed.split('.');
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return frac ? `${grouped}.${frac}` : grouped;
}

// "Friday 4 December" from a YYYY-MM-DD date.
export function dayLabel(date) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date || '');
  if (!m) return date || '';
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return `${DAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

export function shortDate(date) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date || '');
  if (!m) return date || '';
  return `${Number(m[3])} ${MONTHS[Number(m[2]) - 1].slice(0, 3)}`;
}

// Away items grouped by the hour they happened in, newest first.
export function groupByHour(items) {
  const sorted = [...items].sort((a, b) => b.at - a.at);
  const groups = [];
  for (const item of sorted) {
    const key = hourKey(item.at);
    const last = groups[groups.length - 1];
    if (last && last.key === key) last.items.push(item);
    else groups.push({ key, at: item.at, items: [item] });
  }
  return groups;
}
