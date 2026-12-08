// The voice turn, on every view of the app window that is not the stage.
//
// Why it exists: only the stage draws the voice, so on Today or Chat a press of
// the talk key would show nothing anywhere, and nobody could tell whether the
// mic was open.
//
// One capsule at the foot of the view: the mic state in words, the live step
// while the agent works. It reads the stage's own voice store (stage/voice.js),
// so it says what the orb would. Nothing moves: the word changes, that is all.
import React, { useEffect } from 'react';
import { useStore } from './store.js';
import { feedVoice, voiceStore } from './stage/voice.js';
import { startFeed } from './stage/feed.js';
import { VOICE_STAGE_WORDS } from '../panel/copy.js';
import { MicIcon } from './appIcons.jsx';
import { useAssistantName } from './hooks.js';

// What the capsule says for a phase, whether the mic is open then, and whether to draw a mic
// at all: a typed or phone turn, or an answer in writing, is not the mic.
const NOT_VOICE = new Set(['app', 'phone']);
export function capsuleView(voice) {
  const view = phaseView(voice);
  if (!view) return null;
  const icon = view.mic || view.phase === 'transcribing'
    || (view.phase !== 'replying' && !NOT_VOICE.has(voice?.origin || ''));
  return { ...view, icon };
}

function phaseView(voice) {
  const phase = voice?.phase || 'idle';
  switch (phase) {
    case 'listening': return { phase, mic: true, word: VOICE_STAGE_WORDS.listening, detail: 'mic open' };
    case 'followup': return { phase, mic: true, word: VOICE_STAGE_WORDS.followup, detail: 'mic open' };
    case 'transcribing': return { phase, mic: false, word: VOICE_STAGE_WORDS.transcribing, detail: 'mic closed' };
    case 'thinking': return { phase, mic: false, word: VOICE_STAGE_WORDS.thinking, detail: '' };
    case 'working': return { phase, mic: false, word: VOICE_STAGE_WORDS.working, detail: voice.step || '' };
    case 'speaking': return { phase, mic: false, word: VOICE_STAGE_WORDS.speaking, detail: '' };
    case 'replying': return { phase, mic: false, word: 'Answering', detail: '' };
    case 'error': return { phase, mic: false, word: 'Voice problem', detail: voice.error || '', bad: true };
    default: return null;
  }
}

const TALKING = new Set(['speaking', 'replying']);

// The phases Chat already draws in its own thread ("Thinking 4 s", the reply as it streams):
// there the capsule keeps to what Chat cannot show, the mic and a voice fault.
const CHAT_SHOWS = new Set(['thinking', 'working', 'speaking', 'replying']);

// Only what the capsule reads: the whole store changes on every token of a reply.
export const capsuleFields = s => ({ phase: s.phase, step: s.step, error: s.error, endedAt: s.endedAt, origin: s.origin });

export default function VoiceCapsule({ onOpen, micOnly = false }) {
  const voice = useStore(voiceStore, capsuleFields);
  const name = useAssistantName();
  // The feed is started by the stage too; a window opened straight onto a view never mounts it.
  useEffect(() => { startFeed(); }, []);
  // The stage ends a "speaking" nobody finished (stage/voice.js QUIET_MS); off the stage this does.
  const talking = TALKING.has(voice.phase);
  useEffect(() => {
    if (!talking) return undefined;
    const t = setInterval(() => feedVoice({ k: 'quiet' }), 30000);
    return () => clearInterval(t);
  }, [talking]);
  // An error stays long enough to be read, then the capsule goes (the stage settles at 6 s).
  const failed = voice.phase === 'error';
  useEffect(() => {
    if (!failed) return undefined;
    const t = setTimeout(() => feedVoice({ k: 'settle' }), 10000);
    return () => clearTimeout(t);
  }, [failed, voice.endedAt]);
  const view = capsuleView(voice);
  if (!view || (micOnly && CHAT_SHOWS.has(view.phase))) return null;
  const said = view.detail ? `${view.word}, ${view.detail}` : view.word;
  return (
    <div className="voice-cap" data-phase={view.phase} data-mic={view.mic ? 'open' : 'closed'} data-bad={view.bad ? '1' : undefined} role="status" aria-live="polite">
      <button type="button" className="voice-cap-btn" onClick={onOpen} title={said} aria-label={`${said}. Show ${name}`}>
        {view.icon && <span className="voice-cap-icon" aria-hidden="true"><MicIcon /></span>}
        <b className="voice-cap-word">{view.word}</b>
        {view.detail && <span className="voice-cap-detail">{view.detail}</span>}
      </button>
    </div>
  );
}
