"""Instant spoken acknowledgements ("On it.", "One moment.").

The model takes a couple of seconds to answer; two seconds of silence after speaking
to someone feels like being ignored. So the moment a request goes to the model the agent
says a short phrase in the user's own chosen voice. The clips are rendered ahead of time and
only played here, so the sound starts within milliseconds.

Pure pieces (classify / pick / paths / render) are separate from the player so they
can be tested without audio. Every phrase is plain and neutral; all are under four words.
"""
import hashlib
import os
import random
import re
import subprocess

PHRASES = {
    # Every phrase appears in one list only: each is one cached clip.
    "action": ["On it.", "Working on it.", "Will do.", "Starting now.", "Doing that now."],
    "question": ["One moment.", "Looking now.", "Checking now.", "Let me check.", "Just a moment."],
    "chat": ["Okay.", "Sure.", "Got it.", "I see.", "Right."],
    # Said once if a request is still being worked on after a while and nothing else has been said.
    # No "Nearly there.": it is said most often when it is not true.
    "still": ["Still working.", "Still on it.", "Almost there.", "A moment more."],
    # One short line as the answer starts after a long quiet stretch of work.
    "ready": ["Here it is.", "Done.", "All set."],
    # The short reply when the user ends a conversation ("thanks", "that's all").
    "bye": ["You're welcome.", "Anytime.", "Glad to help."],
}

# Arabic, said in the Arabic voice when the request itself was Arabic.
PHRASES_AR = {
    "action": ["حاضر.", "حالًا.", "تمام.", "جارٍ التنفيذ."],
    "question": ["لحظة.", "ثانية واحدة.", "دعني أتحقق.", "أتحقق الآن."],
    "chat": ["أكيد.", "تمام.", "فهمت.", "طبعًا."],
    "still": ["ما زلت أعمل.", "لحظة أخرى."],
    "ready": ["تفضل.", "تم."],
    "bye": ["العفو.", "في أي وقت."],
}

# Said while a long request is being worked on: what the agent is doing right now, the way a person narrates.
PROGRESS = {
    "web": ["Searching the web.", "Pulling that up now."],
    "read": ["Reading through it now.", "Going through the page."],
    "browser": ["Working in the browser."],
    "screen": ["Looking at your screen."],
    "computer": ["Working on your screen."],
    "memory": ["Checking my notes."],
    "files": ["Going through your files."],
    "write": ["Making a note of it."],
    "run": ["Working on it."],
    "task": ["Handing that off."],
    "build": ["Putting it together.", "Putting it on your display."],
}
PROGRESS_AR = {
    "web": ["أبحث على الإنترنت."],
    "read": ["أقرأ الصفحة."],
    "browser": ["أعمل في المتصفح."],
    "screen": ["أنظر إلى الشاشة."],
    "computer": ["أعمل على الشاشة."],
    "memory": ["أراجع ملاحظاتي."],
    "files": ["أبحث في ملفاتك."],
    "write": ["أسجلها."],
    "run": ["أعمل عليها الآن."],
    "task": ["أسلمها."],
    "build": ["أجهزها لك."],
}

_PROGRESS_TOOLS = {
    "web_search": "web", "research": "web", "browser_navigate": "web",
    "web_extract": "read", "browser_snapshot": "read",
    "look_at_screen": "screen", "vision_analyze": "screen",
    "memory": "memory", "pa_memory": "memory", "session_search": "memory",
    "search_files": "files", "read_file": "files", "files": "files",
    "write_file": "write", "patch": "write",
    "execute_code": "run",
    "pa_task": "task", "delegate_task": "task",
}


def progress_kind(name, context=""):
    """What kind of work a tool call is, for narration ("web", "screen" ...), or None for bookkeeping tools."""
    tool = str(name or "").strip()
    hint = str(context or "").strip().lower()
    if tool == "computer_use":
        return "screen" if hint.startswith("capture") else "computer"
    if tool == "terminal":
        first = hint.split(None, 1)[0] if hint else ""
        if first in {"ls", "cat", "find", "grep", "rg", "head", "tail", "tree", "mdfind"}:
            return "files"
        return "run" if hint else None
    return _PROGRESS_TOOLS.get(tool)


def step_phrase(name, context=""):
    """The step a tool call is taking, said the way a person would, or None when its name says nothing."""
    tool = str(name or "").strip()
    if tool == "terminals":
        return "Checking the coding session."
    return None


# Status steps that name nothing: saying them is noise ("Running it now." after every command).
_VAGUE_STEPS = frozenset({"running a command", "running a script", "running some code", "working",
                          "working on the screen", "browsing", "controlling an app", "fetching something",
                          "waiting a moment", "opening a page", "thinking", "working through several steps"})
_NOT_WORDS = re.compile(r"[/\\`$={}<>_|~]|https?:")
# Tool jargon is not a step a person would say: "Calling the API", "Running a shell command".
_JARGON = re.compile(r"\b(?:api|apis|json|cdp|mcp|script|scripts|command|commands|shell|terminal|subprocess|endpoint|"
                     r"function|query|regex|payload|tool|tools)\b", re.I)


def spoken_step(label):
    """A status step ("Reading the release notes") as one spoken line, or None when it names nothing or is not
    speech."""
    text = " ".join(str(label or "").split()).rstrip(".… ")
    words = text.split()
    if not 2 <= len(words) <= 8 or len(text) > 60 or _NOT_WORDS.search(text):
        return None
    if not (words[0][:1].isupper() and words[0].lower().endswith("ing")):
        return None
    if text.lower() in _VAGUE_STEPS or words[0].lower() == "using" or _JARGON.search(text):
        return None
    return text + "."


def step_line(name, context="", label=""):
    """The step to say for a tool call: read from its name, else the status step text, else None."""
    return step_phrase(name, context) or spoken_step(label)


def still_line(step):
    """A step that is still running ("Still reading the page."), or None when it does not read that way."""
    text = str(step or "").strip()
    if not text or not text.split()[0].lower().endswith("ing"):
        return None
    return "Still " + text[0].lower() + text[1:]


_ARABIC = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
_LATIN = re.compile(r"[A-Za-z]")


def is_arabic(text) -> bool:
    """Mostly Arabic script (code-switched text counts when Arabic letters are the majority)."""
    arabic = len(_ARABIC.findall(str(text or "")))
    return bool(arabic) and arabic >= len(_LATIN.findall(str(text or "")))


_ACTION_VERBS = frozenset(
    "open close launch start run send text email call message create make write add set remind schedule book "
    "play pause resume skip stop turn take save delete remove move copy draft summarize summarise read fetch "
    "get push commit deploy install update download upload search find look show list check clear mute unmute "
    "put pull merge build test fix change rename compose reply forward share post tweet order buy pay "
    "redraft prepare try retry continue queue pick bring watch keep finish".split()
)
_QUESTION_WORDS = frozenset(
    "what whats when where who whos whom whose why how which is are was were do does did can could should will "
    "would any anything tell give".split()
)
_POLITE = re.compile(r"^(?:please|could you|can you|would you|will you|i want you to|i need you to|go ahead and)\s+")
# Spoken requests often open with a filler ("alright, open my notes"); read as the request, it would turn most acks
# into a chat filler before work the user asked for. The agent's own name is a filler too (_fillers()).
_FILLERS = frozenset("alright okay ok so hey yo um uh right listen well now then and yeah".split())
_FILLERS_AR = ("طيب", "يلا", "بص")


def _fillers():
    """The fillers, with the words of the agent's own name ("Atlas, open my notes")."""
    try:
        import pa_paths
        return _FILLERS | frozenset(_words(pa_paths.agent_name()).split())
    except Exception:  # noqa: BLE001 - the plain list
        return _FILLERS
# A go or a stop: the action itself is the answer, a word before it only delays it.
_CONFIRM = frozenset("yes yeah yep yup no nope nah send stop go post cancel it them that all both do ahead sure "
                     "and please now".split())
_CONFIRM_AR = frozenset("ايوه أيوه ايوة أيوة اه آه أه لا لأ ابعت ابعته ابعتها ابعتهم وقف تمام ماشي انشر".split())
_CLAUSE = re.compile(r"(?<=[,.;!?])\s+")
_ASKING_ME = frozenset("i we you they it he she there".split())


def _words(text):
    clean = re.sub(r"[^a-z0-9' ?]", " ", str(text or "").lower())
    return re.sub(r"\s+", " ", clean).strip()


def _unfilled(clean):
    """A clause without its opening fillers and politeness ("alright so can you open" -> "open")."""
    fillers = _fillers()
    while True:
        words = clean.split()
        while words and words[0].strip("?") in fillers:
            words.pop(0)
        shorter = _POLITE.sub("", " ".join(words))
        if shorter == clean:
            return clean
        clean = shorter


def _clause_kind(clause):
    """One clause's kind: "action", "question", or "chat" when it is neither."""
    clean = _unfilled(_words(clause))
    words = clean.replace("?", " ").split()
    if not words:
        return "chat"
    first, rest = words[0].replace("'", ""), words[1:]
    if first in ("when", "if", "after", "once", "while", "before") and str(clause).rstrip().endswith(","):
        return "chat"                        # "when the build is done, do that task": the condition is not the request
    if first in ("do", "tell", "give") and rest:
        asking = rest[0] in _ASKING_ME if first == "do" else rest[0] in ("me", "us")
        return "question" if asking else "action"
    if first in ("go", "lets") and rest:
        return "action"
    if (first in _ACTION_VERBS and rest) or first in ("continue", "retry"):
        return "action"
    if (first in ("i", "we") and rest[:1] in (["want"], ["need"])
            and (first == "i" or rest[1:2] == ["to"])):
        return "action"                      # "I want a mix"; "we need volume" is a fact, not a request
    if clean.endswith("?") or (first in _QUESTION_WORDS and rest):
        return "question"
    return "chat"


def is_confirmation(text) -> bool:
    """A short go or stop ("yes", "send it", "right, stop"), or nothing but a filler ("alright")."""
    words = _words(text).replace("?", " ").split()
    if not words:
        return False
    fillers = _fillers()
    while words and words[0] in fillers:
        words.pop(0)
    return len(words) <= 4 and all(w in _CONFIRM for w in words)


def classify(text) -> str:
    """"action" (do something), "question" (look something up), "chat" (just talking) or "none" (a go or a stop:
    no ack). The first clause that asks for something decides (an opening filler is not the request)."""
    if not _words(text):
        return "chat"
    if is_confirmation(text):
        return "none"
    for clause in _CLAUSE.split(str(text)):
        kind = _clause_kind(clause)
        if kind != "chat":
            return kind
    return "chat"


def pick(kind: str, last: str = ""):
    """A phrase for this kind of request, never the one used last. Empty text has no kind."""
    return pick_from(PHRASES, kind, last)


def pick_from(table, kind: str, last: str = ""):
    choices = [p for p in table.get(kind, []) if p != last]
    return random.choice(choices) if choices else None


_AR_QUESTION = re.compile(r"[؟?]|^(?:ايه|إيه|ليه|إزاي|ازاي|امتى|إمتى|فين|مين|كام|هل|هو|هي|انت|إنت)\b")


_SMALL_TALK = re.compile(
    r"^\s*(?:(?:hi|hello|hey|yo|thanks|thank you|thanks a lot|cheers|ok|okay|cool|nice|great|perfect|"
    r"good (?:morning|afternoon|evening|night)|bye|goodbye|see you|that'?s all|you up|are you there)"
    r"[\s,.!?]*)+$|^\s*(?:مرحبا|أهلا|اهلا|شكرا|شكرًا|سلام|مع السلامة|صباح الخير|مساء الخير)[\s،,.!؟?]*$", re.I)


def small_talk(text) -> bool:
    """A hello, "you up?", thanks, an ok, a goodbye: no "On it." before it. Words that may be about the work
    ("how's it going?") go to the model and keep their "One moment."."""
    return bool(_SMALL_TALK.match(str(text or "").replace("’", "'")))


def classify_any(text, arabic=False) -> str:
    """classify(), with a rough Arabic reading: a question if it asks, a go ("ايوه", "ابعت") gets no ack, otherwise a
    request to act. Opening fillers ("طيب", "يلا", "بص") are not the request. Small talk gets no ack."""
    if small_talk(text):
        return "none"
    if not arabic:
        return classify(text)
    words = re.sub(r"[،,.!]", " ", str(text or "")).split()
    while words and words[0] in _FILLERS_AR:
        words.pop(0)
    if len(words) <= 3 and all(w.strip("؟?") in _CONFIRM_AR for w in words):
        return "none"
    return "question" if _AR_QUESTION.search(" ".join(words)) else "action"


def slug(phrase: str) -> str:
    latin = re.sub(r"[^a-z0-9]+", "-", str(phrase).lower()).strip("-")[:40]
    if latin:
        return latin
    # A phrase with no Latin letters (Arabic) would collapse to one name for every clip.
    return "u-" + hashlib.sha1(str(phrase).encode("utf-8")).hexdigest()[:12]


def _folder(root: str, voice: str, scale: float) -> str:
    return os.path.join(root, f"{voice}__{float(scale):.2f}")


def clip_path(root: str, voice: str, scale: float, phrase: str) -> str:
    return os.path.join(_folder(root, voice, scale), slug(phrase) + ".wav")


def _all_phrases(table=None):
    seen, out = set(), []
    for phrases in (table or PHRASES).values():
        for phrase in phrases:
            if phrase not in seen:
                seen.add(phrase)
                out.append(phrase)
    return out


def render_all(root: str, voice: str, scale: float, synth, table=None) -> str:
    """Render every phrase for this voice and speed, skipping finished clips. One bad
    clip never stops the rest."""
    folder = _folder(root, voice, scale)
    os.makedirs(folder, exist_ok=True)
    for phrase in _all_phrases(table):
        path = clip_path(root, voice, scale, phrase)
        if os.path.exists(path):
            continue
        try:
            synth(phrase, path)
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
    return folder


_PLAYING = []


def afplay(path: str) -> None:
    """Play without waiting; the sound is over long before the model answers."""
    proc = subprocess.Popen(["afplay", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    _PLAYING[:] = [p for p in _PLAYING if p.poll() is None] + [proc]


def stop_playing() -> None:
    """Cut any ack that is still sounding."""
    for proc in _PLAYING:
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
    _PLAYING.clear()


class AckPlayer:
    """Plays a pre-rendered ack for the user's current voice.

    `current_voice` returns (voice, length_scale); `synth(text, path)` renders one clip;
    `play(path)` plays one; `enabled()` says whether spoken replies are on. `fallback_voice()` is the (voice, speed)
    whose English clips stand in when the voice in use has none for a phrase, or None (a Kokoro voice with a Piper
    voice as its fallback: a clip Kokoro could not render is said by Piper, never left silent).
    """

    def __init__(self, root, current_voice, synth, play=afplay, enabled=lambda: True, arabic_voice=lambda: None,
                 fallback_voice=lambda: None, may_play=lambda: True):
        self.root = root
        self.current_voice = current_voice
        self.synth = synth
        self.play = play
        self.enabled = enabled
        self.arabic_voice = arabic_voice     # (voice, speed) for Arabic clips, or None when there is no Arabic voice
        self.fallback_voice = fallback_voice
        # Asked again right before a clip sounds: False while the reply itself is speaking. A clip can take seconds
        # to render, and the reply may have started meanwhile (two voices would talk at the same time).
        self.may_play = may_play
        self.last = ""
        self.last_arabic = False
        self.turn_said = []                  # what was said this turn, oldest first (new_turn() clears it)

    def new_turn(self):
        """A new spoken turn: its lines may be any of the pool again."""
        self.turn_said = []

    def _pick(self, table, kind):
        """A phrase of this kind not yet said this turn, else the one said longest ago (so a long turn does not repeat
        "Still working." over and over), never the line just said."""
        choices = [p for p in table.get(kind, []) if p != self.last]
        if not choices:
            return None
        fresh = [p for p in choices if p not in self.turn_said]
        if fresh:
            return random.choice(fresh)
        return min(choices, key=lambda p: max(i for i, said in enumerate(self.turn_said) if said == p))

    def _note(self, phrase):
        self.last = phrase
        self.turn_said = (self.turn_said + [phrase])[-24:]

    def _voice_for(self, arabic):
        return self.arabic_voice() if arabic else self.current_voice()

    def _fallback(self, arabic):
        """(voice, speed) of the stand-in clips, or None (Arabic has its own voice only)."""
        if arabic:
            return None
        try:
            return self.fallback_voice()
        except Exception:
            return None

    def clip_for(self, phrase, arabic=False):
        """The rendered clip for `phrase`: the voice in use's, else the fallback voice's, else None."""
        voice, scale = self._voice_for(arabic)
        path = clip_path(self.root, voice, scale, phrase)
        if os.path.exists(path):
            return path
        fallback = self._fallback(arabic)
        if fallback:
            path = clip_path(self.root, fallback[0], fallback[1], phrase)
            if os.path.exists(path):
                return path
        return None

    def nudge(self):
        """Play a "still working" clip, in the language of the last ack. Returns the phrase, or None when silent."""
        try:
            if not self.enabled():
                return None
            arabic = self.last_arabic and self.arabic_voice() is not None
            phrase = self._pick(PHRASES_AR if arabic else PHRASES, "still")
            if phrase is None:
                return None
            path = self.clip_for(phrase, arabic)
            if path is None or not self._clear():
                return None
            self.play(path)
            self._note(phrase)
            return phrase
        except Exception:
            return None

    def _render(self, phrase, voice, scale, two_args):
        """Render one clip; its path, or None when it could not be made (nothing half-written is left)."""
        path = clip_path(self.root, voice, scale, phrase)
        if os.path.exists(path):
            return path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            if two_args:
                self.synth(phrase, path)
            else:
                self.synth(phrase, path, voice, scale)
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
            return None
        return path if os.path.exists(path) else None

    def _say(self, phrase, arabic):
        """Play one phrase in the right voice, rendering its clip first if this is its first use. When the voice in
        use cannot make it, the fallback voice says it."""
        voice, scale = self._voice_for(arabic)
        path = self._render(phrase, voice, scale, two_args=not arabic)
        if path is None:
            fallback = self._fallback(arabic)
            if fallback and tuple(fallback) != (voice, scale):
                path = self._render(phrase, fallback[0], fallback[1], two_args=False)
        if path is None or not self._clear():
            return None
        self.play(path)
        self._note(phrase)
        return phrase

    def _clear(self) -> bool:
        try:
            return bool(self.may_play())
        except Exception:  # noqa: BLE001 - in doubt, stay quiet: a missed ack costs nothing
            return False

    def progress(self, kind=None):
        """Say what the agent is doing ("Searching the web."), or that it is still on it when kind is None.
        In the language of the request. Returns the phrase, or None when silent."""
        try:
            if not self.enabled():
                return None
            arabic = self.last_arabic and self.arabic_voice() is not None
            if kind is None:
                phrase = self._pick(PHRASES_AR if arabic else PHRASES, "still")
            else:
                phrase = self._pick(PROGRESS_AR if arabic else PROGRESS, kind)
            return self._say(phrase, arabic) if phrase else None
        except Exception:
            return None

    def step(self, phrase, kind=None):
        """Say the step itself ("Reading the page."); in Arabic, the kind of work instead."""
        try:
            if not self.enabled():
                return None
            if self.last_arabic and self.arabic_voice() is not None:
                return self.progress(kind) if kind else None
            return self._say(phrase, False)
        except Exception:
            return None

    def cue(self):
        """One short line as the answer starts after a long quiet stretch ("Here it is."). None when silent."""
        try:
            if not self.enabled():
                return None
            arabic = self.last_arabic and self.arabic_voice() is not None
            phrase = self._pick(PHRASES_AR if arabic else PHRASES, "ready")
            return self._say(phrase, arabic) if phrase else None
        except Exception:
            return None

    def farewell(self, text=""):
        """The short reply to "thanks" / "that's all", in the language it was said in."""
        try:
            if not self.enabled():
                return None
            arabic = is_arabic(text) and self.arabic_voice() is not None
            phrase = pick_from(PHRASES_AR if arabic else PHRASES, "bye", self.last)
            return self._say(phrase, arabic) if phrase else None
        except Exception:
            return None

    def stop(self):
        """Silence an ack that is still sounding. Safe to call at any time."""
        try:
            stop_playing()
        except Exception:
            pass

    def prepare(self):
        """Render the clips for the voice in use now, and the Arabic ones when there is an Arabic voice."""
        voice, scale = self.current_voice()
        render_all(self.root, voice, scale, self.synth)
        render_all(self.root, voice, scale, self.synth, table=PROGRESS)
        fallback = self._fallback(False)
        if fallback and tuple(fallback) != (voice, scale):
            fb_voice, fb_scale = fallback
            fb_synth = lambda text, path: self.synth(text, path, fb_voice, fb_scale)  # noqa: E731
            render_all(self.root, fb_voice, fb_scale, fb_synth)
            render_all(self.root, fb_voice, fb_scale, fb_synth, table=PROGRESS)
        arabic = self.arabic_voice()
        if arabic:
            ar_voice, ar_scale = arabic
            ar_synth = lambda text, path: self.synth(text, path, ar_voice, ar_scale)  # noqa: E731
            render_all(self.root, ar_voice, ar_scale, ar_synth, table=PHRASES_AR)
            render_all(self.root, ar_voice, ar_scale, ar_synth, table=PROGRESS_AR)

    def ack(self, text):
        """Play an ack for this request. Returns the phrase, or None when it stays silent."""
        try:
            if not self.enabled():
                return None
            if not str(text or "").strip():
                return None
            arabic = is_arabic(text)
            if arabic and self.arabic_voice() is None:
                return None  # an English "On it." before an Arabic answer is worse than a beat of silence
            phrase = pick_from(PHRASES_AR if arabic else PHRASES, classify_any(text, arabic), self.last)
            if phrase is None:
                return None
            path = self.clip_for(phrase, arabic)
            if path is None:
                return None  # not rendered for this voice (nor its fallback) yet: silence beats the wrong voice
            self.play(path)
            self.last = phrase
            self.last_arabic = arabic
            return phrase
        except Exception:
            return None
