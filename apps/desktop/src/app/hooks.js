import { useEffect, useLayoutEffect, useMemo, useRef, useState, useCallback, createContext, useContext, useSyncExternalStore } from 'react';
import { socket } from './socket.js';
import { nowSec } from './clock.js';
import { assistantName, subscribeAssistantName } from './assistant.js';

export { nowSec };

/** The assistant's name, re-rendering when the user renames it (assistant.js). */
export function useAssistantName() {
  return useSyncExternalStore(subscribeAssistantName, assistantName, assistantName);
}

// One shared one-second clock. It runs only while something is subscribed and
// the window is visible, so a hidden app window costs no timers at all.
const tickers = new Set();
let timer = null;
function visible() {
  return typeof document === 'undefined' || document.visibilityState !== 'hidden';
}
function sync() {
  const want = tickers.size > 0 && visible();
  if (want && !timer) {
    timer = setInterval(() => { for (const t of [...tickers]) t(); }, 1000);
  } else if (!want && timer) {
    clearInterval(timer);
    timer = null;
  }
}
if (typeof document !== 'undefined' && document.addEventListener) {
  document.addEventListener('visibilitychange', () => {
    sync();
    if (visible()) for (const t of [...tickers]) t();
  });
}

// `step` seconds between re-renders: 1 for a countdown, 30 for "3 min ago".
export function useNow(step = 1, active = true) {
  const [now, setNow] = useState(nowSec);
  useEffect(() => {
    if (!active) return undefined;
    const tick = () => {
      const t = nowSec();
      setNow(prev => (t - prev >= step || t < prev ? t : prev));
    };
    tickers.add(tick);
    sync();
    return () => { tickers.delete(tick); sync(); };
  }, [step, active]);
  return now;
}

// Runs an app_do and keeps its outcome for the row that asked: the message is
// shown inline whether the action went through or was refused.
export function useAct() {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState(null);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  const run = useCallback(async (action, fields) => {
    setBusy(true);
    setNote(null);
    const res = await socket.appDo(action, fields);
    if (alive.current) {
      setBusy(false);
      setNote(res);
    }
    return res;
  }, []);
  return { busy, note, run, clear: () => setNote(null) };
}

// app_get with the three states a detail pane needs.
export function useItem(what, id) {
  const [state, setState] = useState({ loading: !!id, data: null, error: '' });
  const [nonce, setNonce] = useState(0);
  useEffect(() => {
    if (!id) { setState({ loading: false, data: null, error: '' }); return undefined; }
    let live = true;
    setState(s => ({ loading: true, data: s.data && s.data.id === id ? s.data : null, error: '' }));
    socket.appGet(what, id).then(res => {
      if (!live) return;
      setState(res.ok ? { loading: false, data: res.data, error: '' } : { loading: false, data: null, error: res.message });
    });
    return () => { live = false; };
  }, [what, id, nonce]);
  return { ...state, reload: () => setNonce(n => n + 1) };
}

// Layout effects do nothing (and warn) in a server render; the render tests use one.
const useIsoLayoutEffect = typeof window !== 'undefined' && window.document?.createElement && !globalThis.process?.versions?.node ? useLayoutEffect : useEffect;

// The scrolling pane a list lives in, so a long list can window itself against
// it instead of becoming a scroller inside a scroller.
export const ScrollContext = createContext(null);

export const WINDOW_OVER = 100;
const SSR_ROWS = 30;

// Windowing without a library: rows keep their natural height (measured as
// they render), only the ones near the viewport are mounted, and two spacers
// stand in for the rest. `tail`: before the scroller has been read, the last
// rows are the ones mounted (a conversation opens at its end).
// `keys`: each row's stable key, so a measured height stays with its row when earlier rows go in above (by index,
// a page loaded above gave every row its neighbour's height and the list jumped). `over`: rows before it windows.
export function useWindowed(count, estimate = 40, overscan = 8, tail = false, { keys = null, over = WINDOW_OVER } = {}) {
  const scrollerRef = useContext(ScrollContext);
  const listRef = useRef(null);
  const heights = useRef(new Map());
  const [version, setVersion] = useState(0);
  const [view, setView] = useState({ top: 0, height: 0, ready: false });
  // Without a known scroller (the content shown outside a page frame) every row renders.
  const on = count > over && !!scrollerRef;
  const keyAt = i => (keys && keys[i] !== undefined ? keys[i] : i);
  const keySig = keys ? keys.join('\u0001') : '';

  const offsets = useMemo(() => {
    const out = new Array(count + 1);
    let y = 0;
    for (let i = 0; i < count; i += 1) {
      out[i] = y;
      y += heights.current.get(keyAt(i)) ?? estimate;
    }
    out[count] = y;
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [count, estimate, version, keySig]);

  useIsoLayoutEffect(() => {
    if (!on) return undefined;
    const scroller = scrollerRef?.current;
    const list = listRef.current;
    if (!scroller || !list) return undefined;
    let frame = 0;
    const read = () => {
      frame = 0;
      const top = scroller.scrollTop - (list.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop);
      const height = scroller.clientHeight;
      setView(v => (v.ready && Math.abs(v.top - top) < 1 && v.height === height ? v : { top, height, ready: true }));
    };
    const onScroll = () => { if (!frame) frame = requestAnimationFrame(read); };
    read();
    scroller.addEventListener('scroll', onScroll, { passive: true });
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(onScroll) : null;
    ro?.observe(scroller);
    return () => {
      scroller.removeEventListener('scroll', onScroll);
      ro?.disconnect();
      if (frame) cancelAnimationFrame(frame);
    };
  }, [on, scrollerRef]);

  const keysRef = useRef(keys);
  keysRef.current = keys;
  const measure = useCallback(index => el => {
    if (!el) return;
    const h = el.offsetHeight;
    const ks = keysRef.current;
    const key = ks && ks[index] !== undefined ? ks[index] : index;
    if (h && heights.current.get(key) !== h) {
      heights.current.set(key, h);
      setVersion(v => v + 1);
    }
  }, []);

  if (!on) return { listRef, start: 0, end: count, padTop: 0, padBottom: 0, measure: () => undefined, windowed: false, offsetOf: () => -1 };

  let start = tail ? Math.max(0, count - SSR_ROWS) : 0;
  let end = tail ? count : Math.min(count, SSR_ROWS);
  if (view.ready) {
    const top = Math.max(0, view.top);
    const bottom = view.top + view.height;
    let lo = 0;
    let hi = count;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (offsets[mid + 1] <= top) lo = mid + 1; else hi = mid;
    }
    start = Math.max(0, lo - overscan);
    end = lo;
    while (end < count && offsets[end] < bottom) end += 1;
    end = Math.min(count, end + overscan);
  }
  return {
    listRef,
    start,
    end,
    padTop: offsets[start],
    padBottom: offsets[count] - offsets[end],
    measure,
    windowed: true,
    // Where row `index` starts in the list (measured, else estimated): to scroll to a row that is not mounted.
    offsetOf: index => offsets[Math.max(0, Math.min(count, index))],
  };
}
