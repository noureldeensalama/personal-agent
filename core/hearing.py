"""One microphone capture, judged: why words did or did not come out of it.

A spoken request that gives no words can be a broken audio stream (blocks dropped), a mic that is too quiet, or
whisper itself; without a record the logs cannot tell which. The voice sidecar reports what each capture held
(voice.capture_stats). This turns that into one verdict, one log line, and the line the user is shown.
Standard library only.
"""
import re

STARVED_RATIO = 0.75
FOREIGN = re.compile(r"\(\s*(?:speaking\s+)?(?:in\s+)?(?:a\s+)?foreign\s+language\s*\)|\[\s*(?:foreign|speaking\s+\w+)[^\]]*\]",
                     re.I)
NO_SPEECH_LINE = "I didn't catch that. Try again."
_LINES = {
    "starved": "The mic dropped out. Say that again?",
    "too_quiet": "I couldn't hear you: the mic was very quiet.",
    "foreign_language": "I heard speech, but not English. Try again in English.",
}


def verdict(stats, gate="", heard_chars=0):
    s = stats if isinstance(stats, dict) else {}
    if not s or s.get("error"):
        return "unknown"
    if heard_chars:
        return "heard" if gate in ("", "ok") else "dropped_" + str(gate)
    wall = float(s.get("wall_s") or 0.0)
    audio = float(s.get("audio_s") or 0.0)
    if s.get("starved") or (wall >= 2.0 and audio < wall * STARVED_RATIO):
        return "starved"
    discarded = str(s.get("discarded") or "")
    if discarded == "unheard":
        return "nothing_said"
    if discarded in ("too_quiet", "too_short", "no_frames"):
        return discarded
    whisper = s.get("whisper") if isinstance(s.get("whisper"), dict) else {}
    if float(whisper.get("at") or 0.0) + 1.0 < float(s.get("at") or 0.0):
        return "not_transcribed"
    if FOREIGN.search(str(whisper.get("raw") or "")):
        return "foreign_language"
    filt = s.get("filter") if isinstance(s.get("filter"), dict) else {}
    # The filter record must be from this clip too, or a stale one could turn an empty result into an invention.
    if (filt.get("filtered") and str(whisper.get("raw") or "").strip()
            and float(filt.get("at") or 0.0) >= float(whisper.get("at") or 0.0)):
        return "hallucination"
    return "no_words"


def _raw_may_be_logged(v):
    """Privacy: the core's log already holds the words of a heard or gate-dropped capture, and the raw text of
    a not_transcribed capture belongs to an older clip. Only an unheard capture's text is new to the log."""
    return not (v == "heard" or v == "not_transcribed" or str(v).startswith("dropped_"))


def _this_capture(s):
    """Whisper's record is process-global: it is this capture's only if it is as new as the capture (the same test the
    verdict uses), and a discarded capture never reached whisper at all."""
    w = s.get("whisper") if isinstance(s.get("whisper"), dict) else {}
    if s.get("discarded"):
        return False
    return float(w.get("at") or 0.0) + 1.0 >= float(s.get("at") or 0.0)


def line(stats, v, gate="", model=""):
    s = stats if isinstance(stats, dict) else {}
    w = s.get("whisper") if isinstance(s.get("whisper"), dict) else {}
    raw = " ".join(str(w.get("raw") or "").split())[:80] if _raw_may_be_logged(v) and _this_capture(s) else ""
    shown = repr(raw) if raw else "-"
    tail = f" error={str(s.get('error'))[:80]!r}" if s.get("error") else ""
    return (f"[hear] verdict={v} audio={float(s.get('audio_s') or 0):.1f}/{float(s.get('wall_s') or 0):.1f}s "
            f"peak={s.get('peak', '-')} mean={s.get('mean', '-')} thr={s.get('threshold', '-')} "
            f"speech={int(float(s.get('speech_frac') or 0) * 100)}% device={str(s.get('device') or '?')!r} "
            f"rate={s.get('rate') or '-'} model={model or '-'} whisper={shown} lang={w.get('language') or '-'} "
            f"gate={gate or '-'}{tail}")


def no_speech_line(v):
    return _LINES.get(v, NO_SPEECH_LINE)
