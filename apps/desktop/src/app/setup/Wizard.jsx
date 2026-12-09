// First-run setup: six short steps, each skippable, all re-runnable from Settings.
// Everything is saved as it is chosen (the core writes it), so closing halfway loses nothing.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { STEPS, onPaired, setupRequest } from './setupApi.js';
import { socket } from '../socket.js';
import Swatches from '../Swatches.jsx';
import { ACCENTS, applyAccent, cleanAccent, currentAccent } from '../../accent.js';
import './setup.css';

const PROVIDER_HELP = {
  openrouter: 'One key, many models. Get one at openrouter.ai/keys.',
  anthropic: 'Claude models, direct. Get a key at console.anthropic.com.',
  openai: 'GPT models, direct. Get a key at platform.openai.com/api-keys.',
  nvidia: 'Free hosted models with a free account key (rate-limited). Get one at build.nvidia.com.',
  ollama: 'Models running on this computer. Install Ollama and pull a model first.',
};

function Orb({ name, state = 'idle', pulse = 0, celebrate = false }) {
  return (
    <div className={`su-orb su-orb--${state}`} aria-hidden="true">
      <div className="su-orb-glow" />
      {celebrate ? <><i className="su-orb-ring" /><i className="su-orb-ring" /></> : null}
      <div className="su-orb-core" key={pulse} data-pulse={pulse ? '1' : undefined} />
      <div className="su-orb-caption">{name || 'Personal Agent'}</div>
    </div>
  );
}

function Actions({ onBack, onSkip, onNext, nextLabel = 'Continue', busy, nextDisabled }) {
  return (
    <div className="su-actions">
      {onBack ? <button type="button" className="su-btn su-btn-quiet" onClick={onBack}>Back</button> : <span />}
      <div className="su-actions-right">
        {onSkip ? <button type="button" className="su-btn su-btn-quiet" onClick={onSkip}>Skip for now</button> : null}
        <button type="submit" className="su-btn su-btn-primary" disabled={busy || nextDisabled}>
          {busy ? 'Saving…' : nextLabel}
        </button>
      </div>
    </div>
  );
}

function Problem({ text }) {
  if (!text) return null;
  return <p className="su-problem" role="alert">{text}</p>;
}

// The accent colour, picked beside the name: the orb in the rail takes it at once. Saved as it is picked (the setup
// `accent` op), like every other choice here; a refusal puts the saved one back.
function AccentChoice({ state, onSaved, nav }) {
  const [value, setValue] = useState(cleanAccent(state.accent));
  const [error, setError] = useState('');
  const timer = useRef(0);
  const pending = useRef(null);   // the save waiting for the choice to rest; sent at once if the step closes first
  const flush = () => {
    clearTimeout(timer.current);
    const save = pending.current;
    pending.current = null;
    save?.();
  };
  useEffect(() => flush, []);   // eslint-disable-line react-hooks/exhaustive-deps
  const pick = name => {
    const saved = cleanAccent(state.accent);
    setValue(name);
    setError('');
    applyAccent(name);
    nav.blip();
    clearTimeout(timer.current);
    pending.current = async () => {
      const out = await setupRequest('accent', { accent: name });
      if (out.error) {
        if (currentAccent() === name) applyAccent(saved);
        setValue(saved);
        setError(out.error);
        return;
      }
      onSaved({ accent: out.accent || name });
    };
    timer.current = setTimeout(flush, 280);
  };
  return (
    <div className="su-field su-accent">
      <span id="su-accent-label">Colour</span>
      <Swatches value={value} options={state.accents?.length ? state.accents : ACCENTS} onPick={pick} label="Colour" size="lg" />
      <span className="su-accent-hint">The orb, buttons and highlights. You can change it in Settings.</span>
      <Problem text={error} />
    </div>
  );
}

// ---- 1. name --------------------------------------------------------------------------------------------
function NameStep({ state, onSaved, nav }) {
  const [name, setName] = useState(state.agent_name && state.agent_name !== 'Personal Agent' ? state.agent_name : '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const input = useRef(null);
  useEffect(() => { input.current?.focus(); }, []);
  async function submit(e) {
    e.preventDefault();
    const value = name.trim() || 'Personal Agent';
    setBusy(true);
    const out = await setupRequest('name', { name: value });
    setBusy(false);
    if (out.error) return setError(out.error);
    onSaved(out);
    nav.next();
  }
  return (
    <form onSubmit={submit} className="su-step">
      <h1>What should your agent be called?</h1>
      <p className="su-lede">It uses this name everywhere: on screen, out loud, on your phone and in notifications.</p>
      <label className="su-field">
        <span>Name</span>
        <input ref={input} value={name} maxLength={40} placeholder="Personal Agent" autoComplete="off"
          onChange={e => { setName(e.target.value); nav.preview(e.target.value); }} />
      </label>
      <AccentChoice state={state} onSaved={onSaved} nav={nav} />
      <Problem text={error} />
      <Actions onSkip={nav.next} busy={busy} />
    </form>
  );
}

// ---- 2. personality -----------------------------------------------------------------------------------------
function PersonalityStep({ state, onSaved, nav }) {
  const presets = state.presets || [];
  const [preset, setPreset] = useState(state.personality || 'friendly');
  const [custom, setCustom] = useState(state.personality_custom || '');
  const [line, setLine] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    const t = setTimeout(async () => {
      const out = await setupRequest('preview', { preset, custom });
      if (live && !out.error) setLine(out.preview || '');
    }, preset === 'custom' ? 350 : 0);
    return () => { live = false; clearTimeout(t); };
  }, [preset, custom]);
  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    const out = await setupRequest('personality', { preset, custom });
    setBusy(false);
    if (out.error) return setError(out.error);
    onSaved(out);
    nav.next();
  }
  return (
    <form onSubmit={submit} className="su-step">
      <h1>How should {state.agent_name || 'it'} talk?</h1>
      <p className="su-lede">Pick a tone, or describe your own. You can change it any time in Settings.</p>
      <div className="su-choices" role="radiogroup" aria-label="Personality">
        {[...presets, { id: 'custom', label: 'Describe it yourself' }].map(p => (
          <label key={p.id} className={`su-choice${preset === p.id ? ' is-on' : ''}`}>
            <input type="radio" name="personality" value={p.id} checked={preset === p.id} onChange={() => setPreset(p.id)} />
            <span className="su-choice-title">{p.label}</span>
          </label>
        ))}
      </div>
      {preset === 'custom' ? (
        <label className="su-field">
          <span>Describe how it should talk</span>
          <textarea rows={3} maxLength={600} value={custom} placeholder="Short and direct. Dry humour is fine. Never use exclamation marks."
            onChange={e => setCustom(e.target.value)} />
        </label>
      ) : null}
      <figure className="su-preview" aria-live="polite">
        <figcaption>Sounds like</figcaption>
        <blockquote>{line || '…'}</blockquote>
      </figure>
      <Problem text={error} />
      <Actions onBack={nav.back} onSkip={nav.next} busy={busy} nextDisabled={preset === 'custom' && !custom.trim()} />
    </form>
  );
}

// ---- 3. voice ---------------------------------------------------------------------------------------------
function VoiceStep({ state, onSaved, nav }) {
  const [voices, setVoices] = useState(null);
  const [installed, setInstalled] = useState(true);
  const [voice, setVoice] = useState(state.voice || '');
  const [mode, setMode] = useState(state.mic_mode || 'push_to_talk');
  const [playing, setPlaying] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const audio = useRef(null);
  const [progress, setProgress] = useState('');
  const load = () => setupRequest('voices').then(out => {
    if (out.error) return setError(out.error);
    setVoices(out.voices || []);
    setInstalled(out.installed !== false);
    setVoice(v => v || (out.voices || []).find(x => x.installed)?.id || (out.voices || [])[0]?.id || '');
  });
  useEffect(() => {
    load();
    const off = socket.listen(frame => {
      if (frame?.role !== 'setup') return;
      if (frame.op === 'voice_progress') setProgress(frame.line || 'Installing…');
      if (frame.op === 'voice_installed') {
        setProgress('');
        if (frame.ok) load(); else setError(frame.error || 'The voice install stopped.');
      }
    });
    return () => { off(); audio.current?.pause(); };
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  async function install() {
    setError('');
    setProgress('Starting…');
    const out = await setupRequest('voice_install');
    if (out.error) { setProgress(''); setError(out.error); }
  }
  async function play(id) {
    setError('');
    setPlaying(id);
    const out = await setupRequest('voice_sample', { voice: id });
    if (!out.ok) { setPlaying(''); return setError(out.error || 'That voice could not play.'); }
    audio.current?.pause();
    audio.current = new Audio(`data:audio/wav;base64,${out.audio}`);
    audio.current.onended = () => setPlaying('');
    audio.current.play().catch(() => setPlaying(''));
  }
  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    const out = await setupRequest('voice', { voice, mic_mode: mode });
    setBusy(false);
    if (out.error) return setError(out.error);
    onSaved(out);
    nav.next();
  }
  return (
    <form onSubmit={submit} className="su-step">
      <h1>Pick a voice</h1>
      <p className="su-lede">Voices run on this computer. What you say is transcribed here too; no audio is uploaded.</p>
      {!installed ? (
        <div className="su-note su-install">
          <div>
            <p className="su-install-title">Local voice isn't installed yet</p>
            <p>About 400 MB: a speech-to-text model and one voice. Everything stays on this computer.</p>
            {progress ? <p className="su-progress" aria-live="polite"><span className="su-spinner" aria-hidden="true" />{progress}</p> : null}
          </div>
          <button type="button" className="su-btn su-btn-primary" disabled={!!progress} onClick={install}>
            {progress ? 'Installing…' : 'Install voice'}
          </button>
        </div>
      ) : null}
      {voices === null ? <p className="su-quiet">Loading voices…</p> : (
        <ul className="su-voices" role="radiogroup" aria-label="Voice">
          {voices.map(v => (
            <li key={v.id} className={`su-voice${voice === v.id ? ' is-on' : ''}`}>
              <label>
                <input type="radio" name="voice" value={v.id} checked={voice === v.id} onChange={() => setVoice(v.id)} />
                <span className="su-voice-name">{v.label}</span>
                <span className="su-voice-meta">{v.accent} · {v.gender}{v.installed ? '' : ' · downloads on first use'}</span>
              </label>
              <button type="button" className="su-btn su-btn-small" disabled={!installed || !!playing}
                onClick={() => play(v.id)} aria-label={`Play a sample of ${v.label}`}>
                {playing === v.id ? 'Playing…' : 'Play'}
              </button>
            </li>
          ))}
        </ul>
      )}
      <fieldset className="su-fieldset">
        <legend>How you start talking</legend>
        <label className="su-radio">
          <input type="radio" name="mic" checked={mode === 'push_to_talk'} onChange={() => setMode('push_to_talk')} />
          <span><strong>Hold Option+Space</strong> while you speak. Nothing listens otherwise.</span>
        </label>
        <label className="su-radio">
          <input type="radio" name="mic" checked={mode === 'wake_word'} onChange={() => setMode('wake_word')} />
          <span><strong>Wake word.</strong> Needs a wake word you train yourself (see the README). Push-to-talk keeps working.</span>
        </label>
      </fieldset>
      <Problem text={error} />
      <Actions onBack={nav.back} onSkip={nav.next} busy={busy} />
    </form>
  );
}

// ---- 4. brain -----------------------------------------------------------------------------------------------
function BrainStep({ state, onSaved, nav }) {
  const [providers, setProviders] = useState([]);
  const [provider, setProvider] = useState(state.provider || 'openrouter');
  const [key, setKey] = useState('');
  const [test, setTest] = useState(null);           // null | {ok, error, models}
  const [model, setModel] = useState(state.model || '');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  useEffect(() => { setupRequest('providers').then(out => setProviders(out.providers || [])); }, []);
  const current = providers.find(p => p.id === provider);
  const needsKey = current ? current.needs_key : true;
  function choose(id) { setProvider(id); setTest(null); setKey(''); setModel(''); setError(''); }
  async function runTest(withKey) {
    setBusy('test'); setError('');
    const out = await setupRequest('provider_test', { provider, key: typeof withKey === 'string' ? withKey : key });
    setBusy('');
    setTest(out);
    if (out.ok) {
      setKey('');
      const models = out.models || [];
      setModel(models.includes(out.default_model) ? out.default_model : (models.includes(model) ? model : models[0] || ''));
    }
  }
  async function submit(e) {
    e.preventDefault();
    if (!test?.ok) return runTest();

    setBusy('save');
    const out = await setupRequest('provider_save', { provider, model });
    setBusy('');
    if (out.error) return setError(out.error);
    onSaved(out);
    nav.next();
  }
  return (
    <form onSubmit={submit} className="su-step">
      <h1>Connect a model</h1>
      <p className="su-lede">Your own key, your own account. The key goes into the {navigator.platform?.startsWith('Win') ? 'Windows Credential Manager' : 'macOS Keychain'} and nowhere else.</p>
      <div className="su-choices su-choices--4" role="radiogroup" aria-label="Provider">
        {providers.map(p => (
          <label key={p.id} className={`su-choice${provider === p.id ? ' is-on' : ''}`}>
            <input type="radio" name="provider" value={p.id} checked={provider === p.id} onChange={() => choose(p.id)} />
            <span className="su-choice-title">{p.label}</span>
            {p.has_key ? <span className="su-choice-meta">Key saved</span> : null}
          </label>
        ))}
      </div>
      <p className="su-quiet">{PROVIDER_HELP[provider]}</p>
      {needsKey ? (
        <label className="su-field">
          <span>API key</span>
          <div className="su-inline">
            <input type="password" value={key} autoComplete="off" spellCheck={false}
              onPaste={e => { const pasted = e.clipboardData.getData('text').trim(); if (pasted) setTimeout(() => runTest(pasted), 0); }}
              placeholder={current?.has_key ? 'Saved. Paste a new one to replace it.' : (current?.hint || 'Paste your key')}
              onChange={e => { setKey(e.target.value); setTest(null); }} />
            <button type="button" className="su-btn" disabled={busy === 'test' || (!key && !current?.has_key)} onClick={() => runTest()}>
              {busy === 'test' ? 'Testing…' : 'Test'}
            </button>
          </div>
        </label>
      ) : (
        <button type="button" className="su-btn" disabled={busy === 'test'} onClick={() => runTest()}>{busy === 'test' ? 'Checking…' : 'Find local models'}</button>
      )}
      {test ? (
        test.ok
          ? <p className="su-ok" role="status"><span className="su-tick" aria-hidden="true" />Connected. {test.models.length} models available.</p>
          : <p className="su-problem" role="alert">{test.error}</p>
      ) : null}
      {test?.ok ? (
        <label className="su-field">
          <span>Model</span>
          <select value={model} onChange={e => setModel(e.target.value)}>
            {[...test.models].sort((a, b) => (b === test.default_model) - (a === test.default_model)).map(m => (
              <option key={m} value={m}>{m === test.default_model ? `${m} (recommended)` : m}</option>
            ))}
          </select>
        </label>
      ) : null}
      <Problem text={error} />
      <Actions onBack={nav.back} onSkip={nav.next} busy={busy === 'save'} nextLabel={test?.ok ? 'Use this model' : 'Test key'}
        nextDisabled={needsKey && !key && !current?.has_key} />
    </form>
  );
}

// ---- 5. permissions -----------------------------------------------------------------------------------------
function PermissionsStep({ nav }) {
  const [rows, setRows] = useState([]);
  const [opened, setOpened] = useState({});
  const [mic, setMic] = useState('');
  useEffect(() => {
    setupRequest('permissions').then(out => setRows(out.permissions || []));
    // The microphone is the one permission a window can read itself; the other two are asked of the helper later.
    let status = null;
    navigator.permissions?.query({ name: 'microphone' }).then(st => {
      status = st; setMic(st.state); st.onchange = () => setMic(st.state);
    }).catch(() => {});
    return () => { if (status) status.onchange = null; };
  }, []);
  async function open(id) {
    await setupRequest('open_settings', { pane: id });
    setOpened(o => ({ ...o, [id]: true }));
  }
  return (
    <form onSubmit={e => { e.preventDefault(); nav.next(); }} className="su-step">
      <h1>Allow what it needs</h1>
      <p className="su-lede">macOS asks you to switch these on yourself. Each one is optional; skip any you don't want.</p>
      <ul className="su-perms">
        {rows.map(r => (
          <li key={r.id}>
            <div>
              <strong>{r.title}</strong>
              <p>{r.why}</p>
            </div>
            {r.id === 'microphone' && mic === 'granted'
              ? <span className="su-granted"><span className="su-tick" aria-hidden="true" />Allowed</span>
              : <button type="button" className="su-btn su-btn-small" onClick={() => open(r.id)}>
                  {opened[r.id] ? 'Opened' : 'Open Settings'}
                </button>}
          </li>
        ))}
      </ul>
      <p className="su-quiet">In System Settings, find Personal Agent in the list and switch it on. Screen Recording may ask you to reopen the app.</p>
      <Actions onBack={nav.back} onSkip={nav.next} />
    </form>
  );
}

// ---- 6. phone -----------------------------------------------------------------------------------------------
function PhoneStep({ nav }) {
  const [pair, setPair] = useState(null);
  const [paired, setPaired] = useState('');
  useEffect(() => {
    let live = true;
    setupRequest('pair', { device: 'iphone' }).then(out => { if (live) setPair(out); });
    const off = onPaired(name => setPaired(name));
    return () => { live = false; off(); setupRequest('pair_close'); };
  }, []);
  return (
    <form onSubmit={e => { e.preventDefault(); nav.next(); }} className="su-step">
      <h1>Pair your iPhone</h1>
      <p className="su-lede">Open the Personal Agent app on your phone and scan this code. Both need to be on the same Wi-Fi.</p>
      <div className="su-pair">
        {pair === null ? <p className="su-quiet">Making a code…</p> : null}
        {pair?.error ? <p className="su-problem" role="alert">{pair.error}</p> : null}
        {pair?.qr_svg ? (
          <>
            <img className={`su-qr${paired ? ' is-done' : ''}`} src={pair.qr_svg} alt="Pairing code for the iPhone app" width="208" height="208" />
            <div className="su-pair-side">
              {paired
                ? <p className="su-ok" role="status"><span className="su-tick" aria-hidden="true" />Paired with {paired}.</p>
                : <p className="su-quiet" aria-live="polite">Waiting for your phone…</p>}
              <p className="su-quiet">Or type this code in the app: <code className="su-code su-code-inline">{pair.code}</code></p>
              <p className="su-quiet">The code works once and expires in 10 minutes. Away from home, see the README for Tailscale.</p>
            </div>
          </>
        ) : null}
      </div>
      <Actions onBack={nav.back} onSkip={nav.next} nextLabel={paired ? 'Continue' : 'Finish without a phone'} />
    </form>
  );
}

// ---- done ---------------------------------------------------------------------------------------------------
function Done({ state, onClose, onAsk }) {
  const [suggestion, setSuggestion] = useState('');
  useEffect(() => { setupRequest('finish').then(out => setSuggestion(out.suggestion || '')); }, []);
  const name = state.agent_name || 'Personal Agent';
  return (
    <div className="su-step su-done">
      <div className="su-bloom" aria-hidden="true" />
      <h1>Say hi to {name}</h1>
      <p className="su-lede">Hold <kbd>Option</kbd>+<kbd>Space</kbd> to talk, or type below. Anything it would send, submit or delete waits for your OK.</p>
      {suggestion ? (
        <button type="button" className="su-try" onClick={() => onAsk(suggestion)}>
          <span className="su-try-label">Try</span>
          <span>“{suggestion}”</span>
        </button>
      ) : null}
      <div className="su-actions">
        <span />
        <button type="button" className="su-btn su-btn-primary" onClick={onClose}>Open {name}</button>
      </div>
    </div>
  );
}

export default function Wizard({ onClose, onAsk, startAt = 0 }) {
  const [state, setState] = useState(null);
  const [step, setStep] = useState(startAt);
  const [previewName, setPreviewName] = useState('');
  const [dir, setDir] = useState('fwd');
  const [pulse, setPulse] = useState(0);
  useEffect(() => {
    setupRequest('state').then(out => {
      setState(out.error ? { presets: [] } : out);
      if (!out.error && out.accent) applyAccent(out.accent);
    });
  }, []);
  const nav = useMemo(() => ({
    next: () => { setDir('fwd'); setStep(s => Math.min(s + 1, STEPS.length)); },
    back: () => { setDir('back'); setStep(s => Math.max(s - 1, 0)); },
    preview: value => { setPreviewName(value); setPulse(p => p + 1); },
    blip: () => setPulse(p => p + 1),
  }), []);
  if (!state) return <div className="su-shell su-loading"><Orb state="thinking" /></div>;
  const saved = next => setState(s => ({ ...s, ...next }));
  const name = previewName.trim() || state.agent_name;
  const Steps = [NameStep, PersonalityStep, VoiceStep, BrainStep, PermissionsStep, PhoneStep];
  const Current = Steps[step];
  return (
    <div className="su-shell">
      <aside className="su-rail">
        <Orb name={name} state={step === STEPS.length ? 'speaking' : 'idle'} pulse={pulse} celebrate={step === STEPS.length} />
        <ol className="su-steps" aria-label="Setup steps">
          {STEPS.map((s, i) => (
            <li key={s.id} className={i === step ? 'is-now' : i < step ? 'is-done' : ''} aria-current={i === step ? 'step' : undefined}>
              <button type="button" onClick={() => { setDir(i < step ? 'back' : 'fwd'); setStep(i); }}>{s.title}</button>
            </li>
          ))}
        </ol>
        <button type="button" className="su-btn su-btn-quiet su-later" onClick={onClose}>Set up later</button>
      </aside>
      <main className={`su-main su-dir-${dir}`}>
        {Current
          ? <Current key={step} state={{ ...state, agent_name: name }} onSaved={saved} nav={nav} />
          : <Done state={{ ...state, agent_name: name }} onClose={onClose} onAsk={text => { onAsk?.(text); onClose(); }} />}
      </main>
    </div>
  );
}
