// Push-to-talk: hold the talk key (Option+Space) or the mic button, speak, let go.
//
// The recording is made here, in the window, and sent to the core as one 16 kHz mono WAV:
//   app  -> {"type":"voice.turn","id","audio": <base64 wav>}
//   core -> {"role":"voice_heard","id","text"}             what was understood (local whisper.cpp)
//   core -> app_reply frames                               the answer as it streams (socket.js)
//   core -> {"role":"voice_audio","id","audio": <base64 wav>}   the answer spoken (local Kokoro/Piper)
//   core -> {"role":"voice_error","id","error"}            in plain words
// Nothing is recorded while the key is up, and audio never leaves this computer.
import { feedVoice } from './stage/voice.js';

const RATE = 16000;
const MAX_SECONDS = 60;
// After the wake word there is no key to let go of: listening ends after this much quiet.
const SILENCE_END_MS = 1200;
const SPEECH_LEVEL = 0.04;

let stream = null;
let context = null;
let node = null;
let chunks = [];
let recording = false;
let player = null;
let sendFrame = () => false;
let currentId = '';
let auto = false;
let lastLoud = 0;
let startedAt = 0;

export function setVoiceSender(fn) { sendFrame = fn; }

function downsample(input, fromRate) {
  if (fromRate === RATE) return input;
  const ratio = fromRate / RATE;
  const out = new Float32Array(Math.floor(input.length / ratio));
  for (let i = 0; i < out.length; i += 1) {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j += 1) sum += input[j];
    out[i] = sum / Math.max(1, end - start);
  }
  return out;
}

export function encodeWav(samples, rate = RATE) {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const text = (offset, s) => { for (let i = 0; i < s.length; i += 1) view.setUint8(offset + i, s.charCodeAt(i)); };
  text(0, 'RIFF'); view.setUint32(4, 36 + samples.length * 2, true); text(8, 'WAVE');
  text(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  text(36, 'data'); view.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i += 1) {
    const v = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(44 + i * 2, v < 0 ? v * 0x8000 : v * 0x7fff, true);
  }
  return new Uint8Array(buffer);
}

function toBase64(bytes) {
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

export async function startTalking(opts = {}) {
  if (recording) return true;
  auto = opts.auto === true;
  if (player) { player.pause(); player = null; }
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
  } catch {
    feedVoice({ k: 'error', text: 'Microphone access is off. Turn it on in System Settings, Privacy & Security, Microphone.' });
    return false;
  }
  context = new AudioContext();
  const source = context.createMediaStreamSource(stream);
  node = context.createScriptProcessor(4096, 1, 1);
  chunks = [];
  node.onaudioprocess = e => {
    const data = e.inputBuffer.getChannelData(0);
    chunks.push(new Float32Array(data));
    let peak = 0;
    for (let i = 0; i < data.length; i += 64) peak = Math.max(peak, Math.abs(data[i]));
    feedVoice({ k: 'level', v: Math.round(Math.min(1, peak * 2.5) * 100) });
    const now = Date.now();
    if (peak > SPEECH_LEVEL) lastLoud = now;
    if (auto && now - startedAt > 1500 && now - lastLoud > SILENCE_END_MS) stopTalking();
  };
  source.connect(node);
  node.connect(context.destination);
  recording = true;
  startedAt = Date.now();
  lastLoud = startedAt;
  feedVoice({ k: 'voice', v: 'listening' });
  setTimeout(() => { if (recording) stopTalking(); }, MAX_SECONDS * 1000);
  return true;
}

export async function stopTalking() {
  if (!recording) return false;
  recording = false;
  const rate = context?.sampleRate || 48000;
  try { node?.disconnect(); } catch {}
  stream?.getTracks().forEach(t => t.stop());
  try { await context?.close(); } catch {}
  const length = chunks.reduce((n, c) => n + c.length, 0);
  if (length < rate * 0.3) {                // under 0.3 s: a tap, not speech
    feedVoice({ k: 'voice', v: 'idle' });
    return false;
  }
  const all = new Float32Array(length);
  let at = 0;
  for (const c of chunks) { all.set(c, at); at += c.length; }
  chunks = [];
  currentId = `ptt-${Date.now().toString(36)}`;
  feedVoice({ k: 'voice', v: 'transcribing' });
  const sent = sendFrame({ type: 'voice.turn', id: currentId, audio: toBase64(encodeWav(downsample(all, rate))) });
  if (!sent) feedVoice({ k: 'error', text: 'Not connected to the agent right now.' });
  return sent;
}

/** Frames from the core about a voice turn. */
export function onVoiceFrame(frame) {
  if (frame && frame.role === 'wake_detected') { startTalking({ auto: true }); return; }
  if (!frame || typeof frame.role !== 'string' || !frame.role.startsWith('voice_')) return;
  if (frame.role === 'voice_heard') {
    feedVoice({ k: 'heard', text: frame.text || '' });
    feedVoice({ k: 'voice', v: 'idle' });
  } else if (frame.role === 'voice_audio' && frame.audio) {
    feedVoice({ k: 'voice', v: 'speaking' });
    player = new Audio(`data:audio/wav;base64,${frame.audio}`);
    player.onended = () => { feedVoice({ k: 'voice', v: 'idle' }); player = null; };
    player.play().catch(() => feedVoice({ k: 'voice', v: 'idle' }));
  } else if (frame.role === 'voice_error') {
    feedVoice({ k: 'error', text: frame.error || 'Voice did not work.' });
    feedVoice({ k: 'voice', v: 'idle' });
  }
}
