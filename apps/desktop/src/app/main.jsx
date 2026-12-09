import React from 'react';
import { createRoot } from 'react-dom/client';
import '../tokens.css';
import './app.css';
import './life.css';
import './chat.css';
import Shell from './Shell.jsx';
import Wizard from './setup/Wizard.jsx';
import { setupRequest } from './setup/setupApi.js';
import { ask } from './ask.js';
import { connect } from './socket.js';
import { appStore } from './store.js';
import { assistantName } from './assistant.js';
import { bootAccent } from '../accent.js';

const THEME_KEY = 'pa-theme';

// Dark unless the user chose light (or "auto", which follows the system). `?theme=light|dark` overrides
// for design work and screenshots.
function applyTheme() {
  let choice = 'dark';
  try { choice = new URLSearchParams(window.location.search).get('theme') || localStorage.getItem(THEME_KEY) || 'dark'; } catch {}
  const mq = window.matchMedia('(prefers-color-scheme: dark)');
  const set = () => {
    const light = choice === 'light' || (choice === 'auto' && !mq.matches);
    document.documentElement.dataset.theme = light ? 'light' : 'dark';
  };
  set();
  mq.addEventListener?.('change', set);
}

class Boundary extends React.Component {
  state = { error: null, key: 0 };
  static getDerivedStateFromError(error) { return { error }; }
  // To the developer console: a crash of this window must leave a trace somewhere.
  componentDidCatch(error, info) {
    console.error(`app window: ${error?.stack || error}\n${info?.componentStack || ''}`.slice(0, 2000));
  }
  render() {
    if (!this.state.error) return <React.Fragment key={this.state.key}>{this.props.children}</React.Fragment>;
    return (
      <div className="crash" role="alert">
        <h1>This window hit an error</h1>
        <p>{assistantName()} itself is still running; nothing in flight was lost.</p>
        <button type="button" className="btn" onClick={() => this.setState(s => ({ error: null, key: s.key + 1 }))}>Reload the window</button>
        <pre>{String(this.state.error?.stack || this.state.error).slice(0, 1200)}</pre>
      </div>
    );
  }
}

applyTheme();
// The accent the user picked, from this window's cache (or `?accent=`) before the first paint; the core's word follows
// with the document (socket.js).
bootAccent();
// First run: the setup wizard covers the window until setup is finished or put off. Settings opens it again
// with the `pa-setup-open` event. `?setup=1` forces it for design work.
export const SETUP_OPEN = 'pa-setup-open';

function Root() {
  const [setup, setSetup] = React.useState(false);
  const [startAt, setStartAt] = React.useState(0);
  React.useEffect(() => {
    // Ask at start, and keep asking until the core answers: on a fresh install its first start compiles Python and
    // can take longer than one request's wait. Gives up after two minutes; Settings can always open setup.
    let alive = true;
    const started = Date.now();
    let forced = null;
    try { forced = new URLSearchParams(window.location.search).get('setup'); } catch {}
    // `?setup=0` keeps the wizard closed (design mode: the views behind it, whatever the fixture says).
    const check = () => forced === '0' ? null : setupRequest('state').then(out => {
      if (!alive) return;
      if (out.error) { if (Date.now() - started < 120000) setTimeout(check, 2000); return; }
      if (!out.setup_done) setSetup(true);
    });
    check();
    if (forced && forced !== '0') { setStartAt(Math.max(0, Number(forced) - 1) || 0); setSetup(true); }   // ?setup=3 opens step 3
    const open = e => { setStartAt(Math.max(0, Number(e?.detail?.step || 1) - 1)); setSetup(true); };
    window.addEventListener(SETUP_OPEN, open);
    return () => { alive = false; window.removeEventListener(SETUP_OPEN, open); };
  }, []);
  return (
    <>
      <Shell />
      {setup ? <Wizard startAt={startAt} onClose={() => setSetup(false)} onAsk={text => ask(text)} /> : null}
    </>
  );
}

createRoot(document.getElementById('root')).render(<Boundary><Root /></Boundary>);
connect().catch(error => {
  appStore.patch({ link: 'offline', error: String(error?.message || error) });
});
