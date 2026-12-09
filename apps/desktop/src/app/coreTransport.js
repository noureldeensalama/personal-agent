// The real transport: a WebSocket straight to the core on loopback.
//
// The core asks every connection to authenticate first:
//   core -> {"role":"system","content":"authenticate"}
//   app  -> {"auth": <token>, "client": "desktop"}
//   core -> {"role":"system","content":"authed","agent_name": "..."}
// The token is a file only this user can read (<app support>/run/ws-token); the Tauri shell hands it
// over (`core_token`). If the core is not running, the shell is asked once to start it (`core_start`).
// A plain browser (design work) may pass `?token=` instead.

export const CORE_URL = 'ws://127.0.0.1:47810';
const RETRY_MS = [500, 1000, 1500, 2000, 3000];   // a cold first start can take a while: keep trying often

async function tauriInvoke(cmd, args) {
  const { invoke } = await import('@tauri-apps/api/core');
  return invoke(cmd, args);
}

export function coreTransport(opts = {}) {
  const url = opts.url || CORE_URL;
  const invoke = opts.invoke || tauriInvoke;
  const WS = opts.WebSocket || globalThis.WebSocket;
  let frameCb = () => {};
  let linkCb = () => {};
  const listeners = new Set();
  let ws = null;
  let up = false;
  let attempt = 0;
  let askedToStart = false;
  let closed = false;

  async function token() {
    try {
      const fromUrl = new URLSearchParams(globalThis.location?.search || '').get('token');
      if (fromUrl) return fromUrl;
    } catch {}
    return invoke('core_token');
  }

  function setUp(value) {
    if (up === value) return;
    up = value;
    linkCb(value);
  }

  function retry() {
    if (closed) return;
    const wait = RETRY_MS[Math.min(attempt, RETRY_MS.length - 1)];
    attempt += 1;
    setTimeout(open, wait);
  }

  async function open() {
    if (closed) return;
    let secret;
    try {
      secret = await token();
    } catch {
      if (!askedToStart) {
        askedToStart = true;
        try { await invoke('core_start'); } catch {}
      }
      retry();
      return;
    }
    let sock;
    try {
      sock = new WS(url);
    } catch {
      retry();
      return;
    }
    ws = sock;
    let authed = false;
    sock.onmessage = event => {
      let frame;
      try { frame = JSON.parse(event.data); } catch { return; }
      if (!authed) {
        if (frame.role === 'system' && frame.content === 'authenticate') {
          sock.send(JSON.stringify({ auth: secret, client: 'desktop' }));
        } else if (frame.role === 'system' && frame.content === 'authed') {
          authed = true;
          attempt = 0;
          setUp(true);
          for (const fn of listeners) fn(frame);
        }
        return;
      }
      frameCb(frame);
      for (const fn of listeners) fn(frame);
    };
    sock.onclose = () => {
      if (ws === sock) ws = null;
      setUp(false);
      retry();
    };
    sock.onerror = () => { try { sock.close(); } catch {} };
  }

  return {
    onFrame(cb) { frameCb = cb; },
    onLink(cb) { linkCb = cb; },
    // Extra listeners (the setup wizard, push-to-talk) see every frame too.
    listen(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    send(frame) {
      if (!ws || ws.readyState !== 1 || !up) return false;
      ws.send(JSON.stringify(frame));
      return true;
    },
    async start() {
      open();
      return false;
    },
    close() {
      closed = true;
      try { ws?.close(); } catch {}
    },
  };
}
