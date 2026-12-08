import React from 'react';
import { createRoot } from 'react-dom/client';
import '../tokens.css';
import './app.css';
import './life.css';
import './chat.css';
import Shell from './Shell.jsx';
import { connect } from './socket.js';
import { appStore } from './store.js';
import { assistantName } from './assistant.js';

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
        <button type="button" className="btn btn-plain" onClick={() => this.setState(s => ({ error: null, key: s.key + 1 }))}>Reload the window</button>
        <pre>{String(this.state.error?.stack || this.state.error).slice(0, 1200)}</pre>
      </div>
    );
  }
}

applyTheme();
createRoot(document.getElementById('root')).render(<Boundary><Shell /></Boundary>);
connect().catch(error => {
  appStore.patch({ link: 'offline', error: String(error?.message || error) });
});
