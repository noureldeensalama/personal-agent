// Settings: the agent's name and model, its voice, quiet hours, the health
// checks, and what it fixed by itself. A setting the core cannot change yet is
// shown as it stands with one line saying how to change it.
import React, { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { useAppState, useStore } from '../store.js';
import { useAct, useAssistantName } from '../hooks.js';
import { Btn, Chip, Empty, Note, Section, View } from '../ui.jsx';
import { downChecks, mergeChecks } from '../logic.js';
import { afternoonIndex, modelLine, parseClock, parseQuiet, quietText } from '../settingsLogic.js';
import { prefill } from '../ask.js';
import { EXPRESSION, PAUSE, canTune, liveProfile, profileText, snapSpeed, speedRange, speedText, voiceRows, voiceSub } from '../voiceLogic.js';
import { SpeakerIcon } from '../../icons.jsx';
import { homeItems, homeStore, setHomeShow } from '../stage/home.js';
import { DEFAULT_NAME } from '../assistant.js';
import { socket } from '../socket.js';
import Swatches from '../Swatches.jsx';
import { applyAccent, currentAccent, subscribeAccent } from '../../accent.js';

const LABELS = {
  autonomy: { full: 'Full: acts, then tells you', safe: 'Safe: asks before anything risky', off: 'Off: only answers' },
  mic_mode: { push_to_talk: 'Hold to talk (Option+Space)', wake_word: 'Wake word' },
};

const openSetup = () => window.dispatchEvent(new Event('pa-setup-open'));

const nice = (key, value) => LABELS[key]?.[value] || String(value).replace(/[-_]/g, ' ');

function Control({ label, hint, note, children }) {
  return (
    <div className="ctl">
      <div className="ctl-label">
        <span>{label}</span>
        {hint && <span className="ctl-hint">{hint}</span>}
      </div>
      <div className="ctl-input">
        {children}
        <Note note={note} />
      </div>
    </div>
  );
}

// A setting the core accepts: a real select over the values it allows.
function Choice({ id, label, hint, value, options }) {
  const act = useAct();
  const all = options.includes(value) || value === undefined || value === '' ? options : [value, ...options];
  return (
    <Control label={label} hint={hint} note={act.note}>
      <select className="field field-select" value={value ?? ''} disabled={act.busy} onChange={e => act.run('setting_set', { key: id, value: e.target.value })} aria-label={label}>
        {all.map(v => <option key={v} value={v}>{nice(id, v)}</option>)}
      </select>
    </Control>
  );
}

// Agent packs (agents/<name>/agent.yaml + prompt.md): listed by the core, each switched on or off here. Switching one
// on gives the model its instructions as a skill; the approval gate applies to every one of them all the same.
function Agents() {
  const [list, setList] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    const off = socket.listen(frame => {
      if (frame?.role !== 'agents') return;
      if (Array.isArray(frame.agents)) setList(frame.agents);
      setError(frame.error || '');
      setBusy('');
    });
    const ask = () => { if (!socket.send({ cmd: 'agents' })) setTimeout(ask, 500); };
    ask();
    return off;
  }, []);
  if (list === null) return <Empty>Loading agents…</Empty>;
  if (list.length === 0) return <Empty>No agents installed. Drop a folder with agent.yaml and prompt.md into the agents folder, then reopen Settings.</Empty>;
  const flip = (agent, on) => {
    setBusy(agent.name);
    if (!socket.send({ cmd: 'agent_toggle', name: agent.name, on })) { setBusy(''); setError('Not connected to the agent right now.'); }
  };
  return (
    <>
      <ul className="agents-list">
        {list.map(a => (
          <li key={a.name} className="agents-row">
            <div className="agents-words">
              <span className="agents-title">{a.title || a.name}</span>
              <span className="agents-desc">{a.error ? `Can't load: ${a.error}` : a.description}</span>
              {!a.error && <span className="agents-meta">{a.approval === 'always' ? 'Asks before every action' : 'Asks before anything risky'}{a.origin === 'user' ? ' · yours' : ''}</span>}
            </div>
            <div className="seg" role="radiogroup" aria-label={`${a.title || a.name}`}>
              {[[true, 'On'], [false, 'Off']].map(([v, text]) => (
                <button key={text} type="button" role="radio" aria-checked={!!a.on === v} disabled={!!a.error || busy === a.name}
                  className={`seg-btn${!!a.on === v ? ' seg-on' : ''}`} onClick={() => !!a.on !== v && flip(a, v)}>{text}</button>
              ))}
            </div>
          </li>
        ))}
      </ul>
      {error ? <p className="line-bad agents-error" role="alert">{error}</p> : null}
      <p className="set-hint">Add your own: a folder with <code>agent.yaml</code> and <code>prompt.md</code> in <code>~/Library/Application Support/PersonalAgent/agents</code>.</p>
    </>
  );
}

function Toggle({ id, label, hint, value }) {
  const act = useAct();
  return (
    <Control label={label} hint={hint} note={act.note}>
      <div className="seg" role="radiogroup" aria-label={label}>
        {[[true, 'On'], [false, 'Off']].map(([v, text]) => (
          <button key={text} type="button" role="radio" aria-checked={value === v} disabled={act.busy} className={`seg-btn${value === v ? ' seg-on' : ''}`} onClick={() => value !== v && act.run('setting_set', { key: id, value: v })}>
            {text}
          </button>
        ))}
      </div>
    </Control>
  );
}

// A setting the user types: saved on Return or on leaving the field, put back when the words do not read.
function Typed({ id, label, hint, shown, toValue, placeholder, wide = false }) {
  const act = useAct();
  const [text, setText] = useState(null); // null: showing the saved value
  const [bad, setBad] = useState('');
  const value = text === null ? shown : text;
  const save = async () => {
    if (text === null || text.trim() === shown) { setText(null); setBad(''); return; }
    const next = toValue(text);
    if (next === null) { setBad(`That does not read as ${placeholder}.`); return; }
    setBad('');
    const res = await act.run('setting_set', { key: id, value: next });
    if (res.ok) setText(null);
  };
  return (
    <Control label={label} hint={hint} note={bad ? { ok: false, message: bad } : act.note}>
      <input
        className={`field num${wide ? ' field-typed-wide' : ' field-typed'}`}
        value={value}
        disabled={act.busy}
        onChange={e => { setText(e.target.value); if (bad) setBad(''); }}
        onBlur={save}
        onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); save(); } if (e.key === 'Escape') { setText(null); setBad(''); e.currentTarget.blur(); } }}
        placeholder={placeholder}
        aria-label={label}
        autoComplete="off"
        spellCheck={false}
      />
    </Control>
  );
}

// The accent colour (health.settings.accent, one of options.accent). The swatches show what the page shows
// (accent.js, the one writer: the core's word, the wizard's pick, this row's pick), and a pick recolours the page at
// once, so arrowing through the swatches previews each colour. The core is told once the choice rests (one request,
// not one per arrow press) or at once if the row goes away first; a refusal puts back the colour from before.
function Accent({ options }) {
  const act = useAct();
  const value = useSyncExternalStore(subscribeAccent, currentAccent, currentAccent);
  const timer = useRef(0);
  const pending = useRef(null);    // the save waiting for the choice to rest
  const before = useRef(null);     // the colour on screen when this run of picks began
  const flush = () => {
    clearTimeout(timer.current);
    const save = pending.current;
    pending.current = null;
    save?.();
  };
  useEffect(() => flush, []);   // eslint-disable-line react-hooks/exhaustive-deps
  const pick = name => {
    if (before.current === null) before.current = currentAccent();
    applyAccent(name);
    clearTimeout(timer.current);
    pending.current = async () => {
      const back = before.current;
      before.current = null;
      const res = await act.run('setting_set', { key: 'accent', value: name });
      if (!res.ok && currentAccent() === name) applyAccent(back);
    };
    timer.current = setTimeout(flush, 280);
  };
  return (
    <Control label="Accent colour" hint="Buttons, highlights, focus and the orb, in this window and the notch." note={act.note?.ok ? null : act.note}>
      <Swatches value={value} options={options} onPick={pick} />
    </Control>
  );
}

// A value the core reports and nothing here changes.
function Shown({ label, hint, value }) {
  return (
    <div className="ctl ctl-fixed">
      <div className="ctl-label">
        <span>{label}</span>
        {hint && <span className="ctl-hint">{hint}</span>}
      </div>
      <div className="ctl-input"><span className="ctl-value num">{value}</span></div>
    </div>
  );
}

const LANGUAGES = { en: 'English', auto: 'Whatever you speak' };

// What the main screen shows beside the orb (stage/home.js). This window's own choice: nothing is asked of the
// core. Off by default: the orb, the time, and one line when something needs you now.
function HomeScreen() {
  const show = useStore(homeStore, s => s);
  const name = useAssistantName();
  return (
    <>
      <p className="ctl-hint set-home-lede">The main screen is the orb, the time, and one line when something needs you now. Anything {name} puts beside the orb leaves by itself unless you pin it. Add:</p>
      {homeItems(name).map(item => (
        <Control key={item.id} label={item.label} hint={item.hint}>
          <div className="seg" role="radiogroup" aria-label={`${item.label} on the main screen`}>
            {[[true, 'On'], [false, 'Off']].map(([v, text]) => (
              <button key={text} type="button" role="radio" aria-checked={show[item.id] === v} className={`seg-btn${show[item.id] === v ? ' seg-on' : ''}`} onClick={() => setHomeShow(item.id, v)}>
                {text}
              </button>
            ))}
          </div>
        </Control>
      ))}
    </>
  );
}

// One installed voice: Play says the audition line in it once (the user's click
// is the only thing that ever plays it), and "Use this voice" makes it the
// agent's, with that voice's own sound, from the next sentence.
function VoiceRow({ row }) {
  const act = useAct();
  const sub = [voiceSub(row), profileText(row.profile)].filter(Boolean).join(' · ');
  return (
    <li className={`voice${row.current ? ' voice-on' : ''}`}>
      <div className="voice-body">
        <span className="voice-name">
          {row.label}
          {row.current && <Chip tone="accent">in use</Chip>}
          {row.recommended && <Chip>recommended</Chip>}
        </span>
        {sub && <span className="voice-sub">{sub}</span>}
        <Note note={act.note} />
      </div>
      <div className="voice-acts">
        <Btn small kind="quiet" disabled={act.busy} aria-label={`Play ${row.label}`} onClick={() => act.run('voice_try', { target: row.id })}>
          <SpeakerIcon size={13} />Play
        </Btn>
        {!row.current && (
          <Btn small disabled={act.busy} aria-label={`Use ${row.label}`} onClick={() => act.run('voice_set', { target: row.id })}>Use this voice</Btn>
        )}
      </div>
    </li>
  );
}

function SoundChoice({ label, hint, value, names, busy, onPick }) {
  return (
    <Control label={label} hint={hint}>
      <div className="seg" role="radiogroup" aria-label={label}>
        {Object.entries(names).map(([v, text]) => (
          <button key={v} type="button" role="radio" aria-checked={value === v} disabled={busy} className={`seg-btn${value === v ? ' seg-on' : ''}`} onClick={() => value !== v && onPick(v)}>
            {text}
          </button>
        ))}
      </div>
    </Control>
  );
}

// The sound of the voice in use. Each change is kept at once (as every other
// setting here) and is heard from the agent's next sentence; "Hear it" plays the
// audition line with it, and stands out after a change until it is heard.
function Sound({ s, options, name }) {
  const agent = useAssistantName();
  const act = useAct();
  const hear = useAct();
  const live = liveProfile(s);
  const range = speedRange(options);
  const [draft, setDraft] = useState(null); // the slider while it moves
  const [changed, setChanged] = useState(false);
  const speed = draft ?? live.speed ?? 1;
  const keep = async (key, value) => {
    hear.clear();
    const res = await act.run('setting_set', { key, value });
    if (res.ok) setChanged(true);
    return res;
  };
  const keepSpeed = async () => {
    if (draft === null) return;
    const next = snapSpeed(draft, range);
    if (next !== null && next !== live.speed) await keep('voice_speed', next);
    setDraft(null);
  };
  const listen = async () => {
    act.clear();
    const res = await hear.run('voice_try', { target: s.voice });
    if (res.ok) setChanged(false);
  };
  const busy = act.busy || hear.busy;
  return (
    <>
      <Control label="Speed" hint={`How quickly ${name} talks. 1.00× is the voice's own pace.`}>
        <input
          type="range"
          className="range"
          min={range.min}
          max={range.max}
          step={range.step}
          value={speed}
          disabled={busy}
          aria-label="Speed"
          aria-valuetext={speedText(speed)}
          onChange={e => setDraft(Number(e.target.value))}
          onPointerUp={keepSpeed}
          onKeyUp={keepSpeed}
          onBlur={keepSpeed}
        />
        <span className="ctl-value num range-value">{speedText(speed)}</span>
      </Control>
      <SoundChoice label="Expressiveness" hint="Steady is even and newsreader-flat; lively varies tone and rhythm more, and now and then stretches a word." value={live.expressiveness} names={EXPRESSION} busy={busy} onPick={v => keep('voice_expressiveness', v)} />
      <SoundChoice label="Pause between sentences" hint="The breath between one sentence and the next." value={live.pause} names={PAUSE} busy={busy} onPick={v => keep('voice_pause', v)} />
      <Control label="Hear the sound" hint={`Plays one line in this voice, once. Nothing plays by itself, and not while ${agent} is listening or speaking.`} note={hear.note || act.note}>
        <Btn small kind={changed ? 'primary' : 'plain'} disabled={busy} onClick={listen}>
          <SpeakerIcon size={13} />Hear it
        </Btn>
      </Control>
    </>
  );
}

// A setting the core reports but does not let this window change yet.
function Fixed({ label, value, how, say }) {
  const name = useAssistantName();
  return (
    <div className="ctl ctl-fixed">
      <div className="ctl-label">
        <span>{label}</span>
        <span className="ctl-hint">{how}</span>
      </div>
      <div className="ctl-input">
        <span className="ctl-value num">{value}</span>
        <button type="button" className="more more-inline" onClick={() => prefill(say)}>Tell {name}</button>
      </div>
    </div>
  );
}

// The agent's own row: its name (the user's choice), the model behind it (`health.model`, {provider, model}, as
// the core's stage reads it), and whether it can answer now.
function Agent({ model, brain }) {
  const line = modelLine(model);
  return (
    <>
      <Typed id="agent_name" label="Name" hint="What the agent is called everywhere: here, on your phone, and when it speaks." shown={useAssistantName()} toValue={text => text.replace(/\s+/g, ' ').trim() || null} placeholder={`a name, like ${DEFAULT_NAME}`} wide />
      {line ? (
        <Shown label="Model" hint="Chosen in setup, with your own key. Run setup again to change it." value={<span className="ctl-model" title={line}>{line}</span>} />
      ) : (
        <Control label="Model" hint="No model is set up yet. Setup picks a provider and keeps your key in the system keychain.">
          <span className="ctl-value ctl-missing">Not set up yet</span>
          <Btn small kind="primary" onClick={openSetup}>Run setup again</Btn>
        </Control>
      )}
      {brain && (
        <Shown label="Answering" hint={brain.ok ? 'The model is loaded and ready.' : brain.detail || 'The model is not ready.'} value={brain.ok ? 'ready' : 'not ready'} />
      )}
    </>
  );
}

// The supervisor's last day (health.failures): what the agent fixed by itself, and what needs you.
function healingAside(failures) {
  if (!failures || typeof failures !== 'object') return undefined;
  const healed = Number(failures.healed) || 0;
  const needs = Number(failures.needs_you) || 0;
  if (needs) return <span className="line-bad num">self-healed {healed}, needs you {needs}</span>;
  return `self-healed ${healed}`;
}

function Healing({ failures }) {
  if (!failures || typeof failures !== 'object') {
    return <Empty>The core does not report what it fixed by itself yet.</Empty>;
  }
  const open = Array.isArray(failures.open) ? failures.open : [];
  if (open.length === 0) {
    return <p className="faint">{Number(failures.healed) ? 'Everything that went wrong in the last day was fixed without you.' : 'Nothing went wrong in the last day.'}</p>;
  }
  return (
    <ul className="checks">
      {open.map((f, i) => (
        <li key={`${f.area}:${f.kind}:${i}`} className="check check-bad">
          <span className="check-mark" aria-hidden="true" />
          <span className="check-name" title={f.kind}>{f.area}</span>
          <span className="check-detail" title={f.detail}>{f.detail}{Number(f.count) > 1 ? ` (${f.count} times)` : ''}</span>
          <span className="sr">needs you</span>
        </li>
      ))}
    </ul>
  );
}

// `SettingsContent` is the view without the page frame (title row, scroller,
// page padding): it lays itself out from its own container's width, so it can
// also sit in a narrower panel (520px and up). The default export is the page.
export function SettingsContent() {
  const health = useAppState(d => d.health);
  const name = useAssistantName();
  const s = health?.settings || {};
  const options = s.options || {};
  const checks = mergeChecks(health?.checks);
  const notes = health?.notes || [];
  const failing = downChecks(checks).length;
  const voice = health?.voice;
  const digestTimes = Array.isArray(s.digest_times) ? s.digest_times : [];
  const noon = afternoonIndex(digestTimes);
  const others = digestTimes.filter((_, i) => i !== noon);
  const voices = voiceRows(s);
  const inUse = voices.find(v => v.current);
  const brain = checks.find(c => c.name === 'brain');

  return (
    <div className="vc">
      <div className="grid-2">
        <div className="col">
          <Section title="Agent" labelId="set-agent">
            <Agent model={health?.model} brain={brain} />
          </Section>

          {options.accent?.length ? (
            <Section title="Appearance" labelId="set-look">
              <Accent options={options.accent} />
            </Section>
          ) : null}

          <Section title="Voice" labelId="set-voice" aside={voices.length ? `${voices.length} installed` : undefined}>
            {voices.length ? (
              <>
                <ul className="voices" aria-label="Installed voices">
                  {voices.map(v => <VoiceRow key={v.id} row={v} />)}
                </ul>
                {canTune(s) && <Sound s={s} options={options} name={inUse?.label || name} />}
              </>
            ) : options.voice?.length ? (
              <Choice id="voice" label="Voice" hint={`The local voice ${name} speaks with.`} value={s.voice} options={options.voice} />
            ) : (
              <Fixed label="Voice" value={s.voice || 'not set'} how="The installed voices were not reported, so this cannot be changed here." say="change your voice to " />
            )}
            {options.mic_mode?.length ? (
              <Choice id="mic_mode" label="Mic mode" hint="How you start talking to it." value={s.mic_mode} options={options.mic_mode} />
            ) : (
              <Fixed label="Mic mode" value={nice('mic_mode', s.mic_mode || 'not set')} how="The allowed modes were not reported, so this cannot be changed here." say="set the mic mode to " />
            )}
            <Toggle id="spoken_replies" label="Spoken replies" hint={`${name} reads its answers aloud.`} value={s.spoken_replies} />
            {voice && (
              <>
                <Shown label="Language" hint="What the microphone listens for." value={LANGUAGES[voice.language] || voice.language || 'not reported'} />
                <Shown label="End-of-speech pause" hint="How long a silence ends your turn." value={Number(voice.silence_s) > 0 ? `${Number(voice.silence_s)} s` : 'not reported'} />
              </>
            )}
          </Section>

          <Section title="Quiet and digest" labelId="set-quiet">
            <Typed id="quiet_hours" label="Quiet hours" hint={`${name} does not speak or message between these. Type two hours: 23 to 7.`} shown={quietText(s.quiet_hours) || ''} toValue={parseQuiet} placeholder="two hours, like 0 to 8" wide />
            <Typed
              id="digest_times"
              label="Afternoon digest"
              hint={others.length ? `When the afternoon brief arrives. The others stay at ${others.join(' and ')}.` : 'When the afternoon brief arrives.'}
              shown={noon >= 0 ? digestTimes[noon] : ''}
              toValue={text => parseClock(text) || null /* one "HH:MM": the core moves only the afternoon digest */}
              placeholder="a time, like 15:00"
            />
          </Section>

          <Section title="Main screen" labelId="set-home" aside="this window">
            <HomeScreen />
          </Section>

          <Section title="Agents" labelId="set-agents" aside="from the next conversation">
            <Agents />
          </Section>
        </div>

        <div className="col">
          <Section title="Health" count={checks.length || undefined} aside={failing ? <span className="line-bad num">{failing} down</span> : checks.length ? 'all ok' : undefined} labelId="set-doctor">
            {checks.length === 0 ? (
              <Empty>No health checks have been reported yet. To run them, type <code>pa doctor --save</code> in a terminal.</Empty>
            ) : (
              <ul className="checks">
                {checks.map(c => (
                  <li key={c.name} className={`check${c.ok ? '' : ' check-bad'}`}>
                    <span className="check-mark" aria-hidden="true" />
                    <span className="check-name" title={c.name}>{c.name}</span>
                    <span className="check-detail" title={c.detail}>{c.ok ? '' : <b>Down. </b>}{c.detail}</span>
                    <span className="sr">{c.ok ? 'ok' : 'down'}</span>
                  </li>
                ))}
              </ul>
            )}
          </Section>

          <Section title="Self-healing" labelId="set-healing" aside={healingAside(health?.failures)}>
            <Healing failures={health?.failures} />
          </Section>

          {notes.length > 0 && (
            <Section title="Notes" count={notes.length} labelId="set-notes">
              <ul className="plain">{notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
            </Section>
          )}

          <Section title="Setup" labelId="set-setup">
            <p className="set-hint">Name, personality, voice, model and key, permissions, and pairing a phone.</p>
            <Btn onClick={openSetup}>Run setup again</Btn>
          </Section>

          <p className="set-about">Personal Agent 0.1. It runs on this computer, with your own model key; nothing leaves it without your yes.</p>
        </div>
      </div>
    </div>
  );
}

function SettingsPage() {
  const list = useAppState(d => d.health?.checks);
  const checks = mergeChecks(list);
  const failing = downChecks(checks).length;
  return (
    <View title="Settings" sub={list ? (failing ? <span className="line-bad">{failing} of {checks.length} checks are down</span> : checks.length ? `All ${checks.length} checks pass` : undefined) : undefined}>
      <SettingsContent />
    </View>
  );
}

// The shell re-renders for its own reasons (the palette, the strip toggle);
// a view with no props does not have to follow it.
export default React.memo(SettingsPage);
