// One line to the developer console, from code that has no window of its own to show a fault in.
// Logging must never be the second failure: every path swallows its own errors.
// Tests swap the sink (setJsLogSink) to read what was said.
let sink = msg => {
  try { console.error(msg); } catch { /* no console */ }
};

export function jsLog(msg) {
  try { sink(String(msg).slice(0, 2000)); } catch { /* never the second failure */ }
}

/** Replace where lines go; returns the previous sink. */
export function setJsLogSink(next) {
  const before = sink;
  sink = next;
  return before;
}
