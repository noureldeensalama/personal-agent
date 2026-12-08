"""The reply gate: what the agent says it did is backed by what it ran this turn, and a question runs no actions.

Two checks, both in code (regex only, no model call):

* Advice turns. When the user's message is a pure question for advice ("what should we do?", "do you think X is
  worth it?"), the turn may look things up but not act: `pre_tool_call` turns back any call that reaches people or
  changes the user's things, with a message telling the model to answer and ask first. An instruction beside the
  question ("should I send it? yes, send it") is not advice.
* Claims. `post_tool_call` keeps what each call of the turn did. `transform` (Hermes' `transform_llm_output`) reads
  the final reply for sentences that assert an outcome ("I've sent it", "it's running now", "saved to memory", "a new
  customer just signed up") and marks each one no tool result of this turn stands behind as unverified, instead of
  letting it pass as fact. It also takes out filler ("Let me know if...") and an opening that only repeats the
  user's words.

The gate fails open for the reply: whatever breaks in here, the reply goes out as it was and the break is logged.
Every hit is one JSON line in <app_support>/logs/reply-gate.jsonl. Settings: `reply_gate: {enabled, truth, shape}`
in Hermes' config.yaml, all on when absent.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shlex
import threading
import time
from dataclasses import dataclass
from typing import List, Optional

from . import toolcard
from .context import SURFACE_TASK, tool_session
from .os_layer import app_support
from .readonly_shell import _SPLIT, changes, is_read_only, own_verb, shell_parts
from .textnorm import straight

logger = logging.getLogger(__name__)

UNVERIFIED = "I have not verified this: "

# ---- settings -------------------------------------------------------------------------------------------------------

_LAST_GOOD: dict = {}


def _read() -> dict:
    """The `reply_gate` block of Hermes' config; a failed read keeps the last good one. Outside Hermes: {}."""
    global _LAST_GOOD
    try:
        from hermes_cli.config import load_config_readonly
        cfg = (load_config_readonly() or {}).get("reply_gate")
        _LAST_GOOD = dict(cfg) if isinstance(cfg, dict) else {}
    except ImportError:
        pass
    except Exception:  # noqa: BLE001
        logger.error("reply gate: Hermes config did not load; using the last good settings", exc_info=True)
    return _LAST_GOOD


def settings() -> dict:
    """`enabled` (the whole gate), `truth` (the claim check), `shape` (advice turns and filler); all on when absent."""
    cfg = _read()
    return {key: bool(cfg.get(key, True)) for key in ("enabled", "truth", "shape")}


# ---- the log --------------------------------------------------------------------------------------------------------

def _log_path() -> str:
    return os.path.join(app_support(), "logs", "reply-gate.jsonl")


def log_hit(hit: str, sid: str = "", surface: str = "", **fields) -> None:
    """One line per hit, so the rate of unbacked claims can be read a week later."""
    try:
        path = _log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        entry = {"at": round(time.time(), 2), "hit": hit, "sid": str(sid or ""), "surface": str(surface or "")}
        entry.update({k: (v[:400] if isinstance(v, str) else v) for k, v in fields.items()})
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 - a log that fails never stops a reply
        logger.debug("reply gate log skipped", exc_info=True)


# ---- sentences, with code, cards and quotes blanked -----------------------------------------------------------------

_FENCE = re.compile(r"```.*?(?:```|\Z)", re.S)
_QUOTED = re.compile(r"\"[^\"\n]{2,}\"|“[^”\n]{2,}”|`[^`\n]+`|(?<![A-Za-z0-9])'[^'\n]{2,}'(?![A-Za-z])|"
                     r"^[ \t]*>.*$", re.M)
_SENTENCE = re.compile(r"\S.*?(?:[.!?…]+(?=[\s\"')\]]|$)|$)", re.M)


def _blank(pattern, text: str) -> str:
    return pattern.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def _mask(text: str, quotes: bool = True) -> str:
    """The reply with code blocks, cards and (with `quotes`) quoted drafts blanked, every offset kept."""
    text = _blank(_FENCE, str(text or ""))
    return _blank(_QUOTED, text) if quotes else text


def _sentences(masked: str) -> list:
    """(start, end) of each sentence that has words in it."""
    return [(m.start(), m.end()) for m in _SENTENCE.finditer(masked) if re.search(r"[^\W\d_]", m.group(0))]


# ---- claims ---------------------------------------------------------------------------------------------------------

@dataclass
class Claim:
    kind: str            # memory, send, event, running, done
    sentence: str
    word: str
    start: int = 0
    end: int = 0


_I = r"\b(?:I|we)(?:'ve| have|'d| had)?\s+(?:(?:just|now|already|also)\s+)*"
_IS = r"\b(?:is|are|been|got|it's|that's|they're|all|both|\d+)\s+(?:(?:now|all|already|just|been|still)\s+)*"
_CLAIMS = (
    ("memory", re.compile(
        r"\b(?:saved|noted|stored|logged|written down|added|put)\b[^.!?\n]{0,40}?\b(?:as a (?:rule|lesson|fact)|"
        r"to (?:my |your )?(?:memory|rules|lessons|notes)|in (?:my |your )?(?:memory|rules|lessons|notes))\b|"
        r"\b(?:that's|it's|this is) (?:a rule|in my memory) now\b|\bnoted for next time\b|"
        r"\bI(?:'ll| will) (?:remember|keep that in mind|not forget)\b|\bwon't forget\b", re.I)),
    ("send", re.compile(
        _I + r"(?:sent|posted|published|tweeted|submitted|queued|replied|emailed|messaged|dm'?ed)\b|"
        + _IS + r"(?:sent|posted|published|queued|delivered|submitted)\b|"
        r"^\W*(?:sent|posted|published|queued|submitted|delivered)\b|"
        r"\b(?:went|gone|going) out\b|\bon (?:their|its|the) way\b|\bout the door\b|"
        r"(?:^\W*|\b(?:I'm|I am|we're|we are)\s+)(?:sending|posting)\b[^.!?\n]*\b(?:now|right away|out)\b|"
        r"(?<!\bbe )\b(?:sending|posting)\s+(?:now|out)\b", re.I)),
    ("event", re.compile(
        r"\bjust (?:landed|came in|arrived|subscribed|paid|upgraded|converted|signed up)\b|"
        r"\bsigned up\b(?=.*\b(?:today|tonight|just now|right now|this (?:morning|afternoon|evening)|ago)\b)|"
        r"\b(?:a|an|one|two|three|\d+|first|another|got|have|has)\s+new\s+(?:paying |paid |real )?"
        r"(?:users?|leads?|repl(?:y|ies)|sign-?ups?|customers?|subscribers?|approvals?)\b|"
        r"\b(?:someone|somebody|a stranger|a user|a customer)\s+(?:just\s+)?"
        r"(?:paid|subscribed|upgraded|converted|registered|signed up)\b|\bfirst (?:paying|paid) (?:user|customer)\b",
        re.I)),
    ("running", re.compile(
        r"\brunning now\b|\b(?:is|are|it's|they're|that's)\s+(?:(?:now|already|currently|still)\s+)*"
        r"(?:running|underway|in progress)\b|" + _I + r"(?:started|kicked off|launched|restarted)\b|"
        r"\b(?:I'm|I am) (?:writing|drafting|putting together|working on|building)\b[^.!?\n]{0,40}\b"
        r"(?:now|in the background|as we speak)\b", re.I)),
    ("done", re.compile(
        r"^\W*(?:all )?(?:done|fixed|saved|deleted|removed|updated)\b|"
        + _I + r"(?:fixed|saved|deleted|removed|updated|created|added|changed|finished|completed|cancelled|canceled|"
        r"stopped|installed|deployed)\b|" + _IS + r"(?:done|fixed|saved|deleted|removed)\b", re.I)),
)
_CLAIM_KINDS = dict(_CLAIMS)
# Words before the claim that make it a plan, a condition, a denial or a report of what was said earlier.
_NOT = re.compile(r"\b(?:not|never|nothing|none|nobody|neither|without|cannot|unable|failed|fails|unverified|"
                  r"no (?:one|repl(?:y|ies)|emails?|messages?|posts?|users?|leads?|new))\b|n't\b", re.I)
_LATER = re.compile(r"\b(?:will|shall|would|could|can|should|may|might|must|going to|gonna|about to|ready to|"
                    r"want(?:s|ed)? to|need(?:s|ed)? to|ha(?:ve|s) to|plan(?:s|ned)? to|try(?:ing)? to|let me|let's|"
                    r"if|once|when|whenever|until|unless|as soon as|whether|so that|told you|said|claimed|say|says|"
                    r"waiting|awaiting|to be|to get)\b|\b(?:I|we|you|they|it|that|he|she)'ll\b", re.I)
_MEMORY_PROMISE = re.compile(r"\bI(?:'ll| will) (?:remember|keep that in mind|not forget)\b|\bwon't forget\b", re.I)
_AFTER = re.compile(r"^\s+by\b|^[^.!?]*\bwithout checking\b", re.I)
# "queued" with "unsent" or "waiting on you" in the same sentence is the honest state of a draft, not a send.
_QUEUED_UNSENT = re.compile(r"\bunsent\b|\bnot (?:yet )?(?:sent|posted|out|up)\b|\bwait(?:s|ing)? (?:on|for) (?:you|your)\b",
                            re.I)
# A report about someone else's content read this turn ("was posted 3 hours ago", "her reply is posted since
# yesterday") is not the agent's outcome: only first-person or agentless claims about its own actions count.
_MINE = re.compile(r"(?:I|we)\b", re.I)
_THEIRS = re.compile(r"\b(?:he|she|his|her|hers)\b|@\w+", re.I)
_BACK_THEN = re.compile(r"\b(?:ago|yesterday|since|last (?:night|week|month|year)|"
                        r"on (?:mon|tues|wednes|thurs|fri|satur|sun)day)\b", re.I)


def _reported(part: str, hit) -> bool:
    if _MINE.match(hit.group(0)):
        return False
    return bool(_THEIRS.search(part[:hit.start()]) or _BACK_THEN.search(part[hit.end():]))


def _kept_claim(kind: str, part: str, hit) -> bool:
    """The hit asserts an outcome: no denial, plan or condition before it, not "queued, still unsent", not a report of
    someone else's post."""
    queued_unsent = hit.group(0).lower().endswith("queued") and _QUEUED_UNSENT.search(part[hit.end():])
    promise = kind == "memory" and _MEMORY_PROMISE.search(hit.group(0))   # "I'll remember" is itself the claim
    return not (_NOT.search(part[:hit.start()]) or (not promise and _LATER.search(part[:hit.start()]))
                or queued_unsent or _AFTER.search(part[hit.end():])
                or (kind != "event" and _reported(part, hit)))


def claims(text: str) -> List[Claim]:
    """The sentences that assert an outcome ("I've queued all 20 replies to go out"); a plan ("I'll send"), a denial
    ("not sent"), a question or a quoted draft is not one."""
    text = str(text or "")
    masked = _mask(text)
    found = []
    for start, end in _sentences(masked):
        part = masked[start:end]
        if part.rstrip(" \"')]").endswith("?"):
            continue
        # A save claim is read in a pass of its own, so "I posted both and saved it as a rule" checks the post too.
        saved = _CLAIM_KINDS["memory"].search(part)
        saved = saved if saved and _kept_claim("memory", part, saved) else None
        for kind, pattern in _CLAIMS:
            if kind == "memory":
                continue
            hit = pattern.search(part)
            if not hit:
                continue
            if saved and kind == "done" and hit.start() < saved.end() and saved.start() < hit.end():
                break                    # "I've saved that as a rule": the save itself, read as a save claim
            if _kept_claim(kind, part, hit):
                found.append(Claim(kind, text[start:end].strip(), hit.group(0), start, end))
            break
        if saved:
            found.append(Claim("memory", text[start:end].strip(), saved.group(0), start, end))
    return found


def _per_sentence(bad: List[Claim]) -> List[Claim]:
    """One claim per sentence span: a sentence with a send and a save claim is marked once."""
    seen, out = set(), []
    for claim in bad:
        if (claim.start, claim.end) not in seen:
            seen.add((claim.start, claim.end))
            out.append(claim)
    return out


# ---- evidence: what the turn's calls did ----------------------------------------------------------------------------

@dataclass
class Evidence:
    tool: str
    verb: str            # "pa_memory save", "terminal ls", "computer_use click"
    ok: bool
    kind: str = "read"   # send, change, read
    text: str = ""
    unsent: bool = False


# A refusal comes back as a normal result, so the words decide, not only an exit code.
_FAILED = re.compile(r"REFUSED|\bNot run\b|\bNot done\b|BLOCKED|Blocked:|FAILED|Tool failed|"
                     r"\"(?:ok|success)\":\s*false|\"exit_code\":\s*-?[1-9]")
_UNSENT = re.compile(r"\bnot sent\b|\bLined up\b|\bnothing (?:was |has been |is )?sent\b", re.I)
# A change that changed nothing backs no "done".
_NOOP = re.compile(r"\bskipped 0\b|\b0 (?:changed|skipped|dropped|removed)\b|\bnothing (?:changed|to (?:skip|drop|"
                   r"change))\b", re.I)
_MEMORY_VERBS = ("pa_memory save", "pa_memory update")
_SEND_TOOLS = ("pa_send_email", "pa_send_copy_open")
_OWN_TOOLS = toolcard.own_tools()       # the helpers in bin/ (toolcard.py), so a new one is never missed


def _words(part: str) -> list:
    try:
        words = shlex.split(part)
    except ValueError:
        words = part.split()
    while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):     # VAR=value before the command
        words = words[1:]
    return words


def _verbs(command: str) -> list:
    """Each command of a shell line, as "name" or "helper verb" for the plugin's own helpers."""
    split = shell_parts(command)
    out = []
    for part in split[0] if split else _SPLIT.split(str(command or "")):
        words = _words(part)
        if not words:
            continue
        name = words[0].rsplit("/", 1)[-1]
        verb = own_verb(words) if name in _OWN_TOOLS else ""
        out.append(f"{name} {verb}" if verb else name)
    return out


def _action(tool: str, args: dict) -> str:
    """A tool call's action: its `action` argument, or the first word of its `command` (pa_files)."""
    action = str(args.get("action") or "").strip().lower()
    if action or tool != "pa_files":
        return action
    words = _words(str(args.get("command") or ""))
    if words and words[0].rsplit("/", 1)[-1] == "files":
        words = words[1:]
    return words[0].lower() if words else ""


def _classify(tool: str, args) -> tuple:
    """(verb, kind) of one call: a send, another change, or a read."""
    args = args if isinstance(args, dict) else {}
    if tool in _SEND_TOOLS:
        return tool, "send"
    if tool == "terminal":
        verbs = _verbs(args.get("command"))
        # What the line is about, not its first word: a line starting `cd .../bin;` is about the helper it runs.
        own = [v for v in verbs if v.split()[0] in _OWN_TOOLS]
        verb = own[0] if own else verbs[0] if verbs else ""
    else:
        action = _action(tool, args)
        verb = f"{tool} {action}" if action else tool
    return verb, ("change" if changes(tool, args) else "read")


def _one(tool: str, args, result) -> Evidence:
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
    verb, kind = _classify(tool, args)
    ok = not _FAILED.search(text) and not (kind == "change" and _NOOP.search(text))
    return Evidence(tool, verb, ok, kind, text, bool(_UNSENT.search(text)))


def evidence(messages, turn_start_index: int = 0) -> List[Evidence]:
    """What this turn's tool calls did, from the turn's own messages (an earlier turn's send backs nothing now)."""
    calls, out = {}, []
    for message in list(messages or [])[max(0, int(turn_start_index or 0)):]:
        if not isinstance(message, dict):
            continue
        for call in message.get("tool_calls") or []:
            fn = (call or {}).get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except (TypeError, ValueError):
                args = {}
            calls[call.get("id")] = (str(fn.get("name") or ""), args)
        if message.get("role") == "tool":
            name, args = calls.get(message.get("tool_call_id"), (str(message.get("name") or ""), {}))
            out.append(_one(name, args, message.get("content")))
    return out


# ---- unbacked -------------------------------------------------------------------------------------------------------

_SHOWS = {
    "send": re.compile(r"\b(?:sent|posted|published|delivered|sending)\b", re.I),
    "running": re.compile(r"\b(?:running|started|underway|in progress)\b", re.I),
    "done": re.compile(r"\b(?:done|fixed|saved|deleted|removed|completed?|finished|updated)\b", re.I),
}
# A read that says nothing runs never backs "it is running".
_NOT_RUNNING = re.compile(r"\b(?:nothing(?:'s| is)?|not|isn't|aren't|wasn't|weren't|never|none(?: is)?|no(?:\s+\w+){1,2})"
                          r"\s+(?:(?:is|are|was|currently|still|now|yet)\s+)*(?:running|started|underway|in progress)\b",
                          re.I)
_EVENT_KEYS = (
    (re.compile(r"sign|regist", re.I), r"sign(?:ed)?[- ]?ups?|registered|new users?"),
    (re.compile(r"paid|paying|subscri|upgrad|convert", re.I), r"paid|payment|paying|subscri|upgrad|invoice|charge"),
    (re.compile(r"users?\b|customer", re.I), r"users?|customers?|sign(?:ed)?[- ]?ups?"),
    (re.compile(r"lead", re.I), r"leads?"),
    (re.compile(r"repl", re.I), r"repl(?:y|ies|ied)"),
    (re.compile(r"approv", re.I), r"approv"),
)
_EVENT_ANY = r"sign(?:ed)?[- ]?ups?|registered|new|paid|payment|subscri|landed|arrived|received"


def _shows(kind: str, text: str) -> bool:
    """Does this text show the claim's kind? For "running", negated phrases are taken out first."""
    text = str(text or "")
    if kind == "running":
        text = _NOT_RUNNING.sub(" ", straight(text))
    return bool(_SHOWS[kind].search(text))


def _backed(claim: Claim, evs: List[Evidence]) -> bool:
    good = [e for e in evs if e.ok]
    if claim.kind == "memory":
        return any(e.verb.startswith(_MEMORY_VERBS) for e in good)
    if claim.kind == "event":
        keys = [key for term, key in _EVENT_KEYS if term.search(claim.sentence)] or [_EVENT_ANY]
        shows = re.compile(r"\b(?:" + "|".join(keys) + r")", re.I)
        return any(e.kind == "read" and shows.search(e.text) for e in good)
    if claim.kind == "send":
        # a memory save is a change, but never stands behind a send said in the same breath
        good = [e for e in good if not e.unsent and not e.verb.startswith(_MEMORY_VERBS)]
    return any(e.kind in ("send", "change") or (e.kind == "read" and _shows(claim.kind, e.text)) for e in good)


def unbacked(found: List[Claim], evs: List[Evidence]) -> List[Claim]:
    """The claims nothing this turn stands behind: a send needs a send that worked, a change a change, an event a
    read that shows it, a memory save a pa_memory save."""
    return [claim for claim in found if not _backed(claim, list(evs or []))]


def mark_unverified(text: str, bad: List[Claim]) -> str:
    """Each unbacked sentence stays, marked as unverified: never silently deleted. One inside a table row is named
    under the reply instead (a mark inside a row would break the table)."""
    rows = []
    for claim in sorted(_per_sentence(bad), key=lambda c: c.start, reverse=True):
        start = text.rfind("\n", 0, claim.start) + 1
        end = text.find("\n", claim.start)
        line = text[start:end if end >= 0 else len(text)]
        if line.lstrip().startswith("|"):
            cells = [c.strip().strip("*") for c in line.strip().strip("|").split("|")]
            rows.append(cells[0] if cells and cells[0] else "one")
            continue
        text = text[:claim.start] + UNVERIFIED + text[claim.start:]
    if rows:
        names = ", ".join(reversed(rows))
        text = text.rstrip() + "\n\n" + UNVERIFIED + f"the {names} row{'s' if len(rows) > 1 else ''} above."
    return text


# ---- advice: a question runs no actions -----------------------------------------------------------------------------

_ADVICE = re.compile(r"\bshould (?:i|we)\b|\bwhat (?:do|should|can) (?:i|we) do\b|\bwhat do you think\b|"
                     r"\bis it worth\b|\bwhy (?:no|don't|do|is|are|aren't|isn't|am i|can't)\b|\bdo you think\b|"
                     r"\bwhat(?:'s| is)? next\b|\bwhat now\b|\bwhat would you (?:do|suggest|recommend)\b", re.I)
_DO = re.compile(r"\b(?:do it|go ahead|go on|yes|yeah|yep|please|send (?:it|them|that|the|both|all)|"
                 r"post (?:it|them|that|both|all)|just (?:do|send|post|fix)|fix it|run it|start it|ship it)\b", re.I)
# A question with an order after it ("what do you think? and find me the links") is not a pure question.
_ASK_FOR = re.compile(r"^\W*(?:(?:also|and|then|pls|please|now|ok|so)\W+)*(?:give|send|show|get|find|list|make|"
                      r"write|draft|put|pull|check|open(?! to\b)|fix|run|start|look)\b"
                      r"(?!.*\b(?:think|view|opinion|take|thoughts|advice|should)\b)", re.I)
_SPELLING = ((re.compile(r"\bwhats\b", re.I), "what's"), (re.compile(r"\bu\b", re.I), "you"),
             (re.compile(r"\bnxt\b", re.I), "next"), (re.compile(r"\bsho?u?ld\b|\bshoud\b", re.I), "should"))


def _normal(text) -> str:
    """The user's words as the intent rules read them: straight quotes, a few common short spellings expanded."""
    said = straight(text)
    for pattern, word in _SPELLING:
        said = pattern.sub(word, said)
    return " ".join(said.split())


def intent(text: str) -> str:
    """"advice" for a pure question for advice, else "". An instruction beside the question is not advice."""
    said = _normal(text)
    if not _ADVICE.search(said):
        return ""
    for start, end in _sentences(said):
        part = said[start:end]
        if not part.rstrip().endswith("?") and (_DO.search(part) or _ASK_FOR.search(part)):
            return ""
    return "advice"


# Tool actions that only look; any other action is outward.
_LOOK_ACTIONS = {"pa_files": ("find", "list", "read", "recent", "search", "info", "help"),
                 "process_manage": ("list", "poll", "log", "wait"),
                 "pa_task": ("list", "status", "check"),
                 "pa_terminals": ("list", "read", "watch"),
                 "computer_use": ("capture", "wait", "list_apps", "list_windows")}
# The agent's own notes reach nobody: never held on an advice turn.
_OWN_NOTES = ("pa_memory",)


def advice_outward(tool_name: str, args) -> bool:
    """True for a call that reaches people or changes the user's things; reads and the agent's own notes are not."""
    args = args if isinstance(args, dict) else {}
    if tool_name == "terminal":
        return not is_read_only(args.get("command"))      # fails closed: what cannot be read for certain is outward
    if tool_name in _LOOK_ACTIONS:
        return _action(tool_name, args) not in _LOOK_ACTIONS[tool_name]
    if tool_name in _OWN_NOTES:
        return False
    # Any other tool, a new or unknown one included, is held unless the read-only check knows it only reads.
    return _classify(tool_name, args)[1] != "read"


# ---- the turn: the user's words, the calls made ---------------------------------------------------------------------

_lock = threading.Lock()
_TURNS: dict = {}       # session_id -> {"said", "surface", "intent", "evidence": [Evidence]}

ADVICE_BLOCK = ("Not run: the user asked a question (\"{said}\"), not for anything to be done. Answer it; say in one "
                "line what you would do and ask before doing it. Reads are fine.")


def _gated(surface: str) -> bool:
    """Every surface the user talks on; a task's legs are the agent prompting itself."""
    return bool(surface) and surface != SURFACE_TASK


def note_user_turn(session_id: str, text="", surface: str = "", before: str = "") -> None:
    """A new turn: the user's own words and a clean sheet for the calls it makes. `before` (the agent's last reply) is
    kept for the checks that compare against it."""
    from . import recall
    said = " ".join(recall.user_text(text).split())
    with _lock:
        _TURNS[str(session_id or "")] = {"said": said, "surface": str(surface or ""), "intent": intent(said),
                                         "evidence": [], "before": str(before or "")[-2000:]}
        while len(_TURNS) > 200:
            _TURNS.pop(next(iter(_TURNS)))


def _turn(session_id: str) -> Optional[dict]:
    with _lock:
        return _TURNS.get(str(session_id or ""))


def post_tool_call(tool_name: str = "", args=None, result=None, session_id: str = "", task_id: str = "", **kwargs):
    """Keep what each call of the turn did, for the claim check on the reply."""
    try:
        turn = _turn(tool_session(session_id, task_id))
        if turn is not None:
            made = _one(str(tool_name or ""), args, result)
            with _lock:
                turn["evidence"].append(made)
    except Exception:  # noqa: BLE001
        logger.debug("reply gate: call not noted", exc_info=True)
    return None


def pre_tool_call(tool_name: str = "", args=None, session_id: str = "", task_id: str = "", **kwargs):
    """A question for advice runs no actions that turn; reads still run. Open on error: the approval gate after this
    one still stands."""
    try:
        sid = tool_session(session_id, task_id)
        turn = _turn(sid)
        if turn and turn["intent"] == "advice" and _gated(turn["surface"]):
            cfg = settings()
            if cfg["enabled"] and cfg["shape"] and advice_outward(str(tool_name or ""), args):
                log_hit("advice_block", sid, turn["surface"], tool=str(tool_name or ""), asked=turn["said"])
                return {"action": "block", "message": ADVICE_BLOCK.format(said=turn["said"][:160])}
    except Exception:  # noqa: BLE001
        logger.debug("reply gate: advice check skipped", exc_info=True)
    return None


# ---- filler and echoes ----------------------------------------------------------------------------------------------

_TAIL = r"[^.!?\n]*[.!?]*"
_OPENS = r"(?:(?<=^)|(?<=[.!?]\s)|(?<=\n))"
STYLE = (
    ("let me know if", re.compile(_OPENS + r"(?:Please )?(?:let me know|feel free to (?:ask|reach out|let me know))\b"
                                  + _TAIL, re.I), ""),
    ("anything else", re.compile(_OPENS + r"(?:Is there )?anything else (?:I can|you'd like|you (?:need|want))" + _TAIL,
                                 re.I), ""),
    ("help desk", re.compile(_OPENS + r"(?:So,?\s+|And\s+)?(?:(?:What|How)(?: else)? (?:can|may|could) I (?:do for "
                             r"you|help(?: you)?(?: with)?|assist(?: you)?)(?: (?:today|tonight|now|this \w+))?|"
                             r"What can I help (?:you )?with|(?:Do you )?need anything else)\s*[?.!]+", re.I), ""),
    ("hope this helps", re.compile(_OPENS + r"I? ?hope (?:this|that) helps" + _TAIL, re.I), ""),
    ("here's a summary", re.compile(r"(?:(?<=^)|(?<=\n))Here(?:'s| is) (?:a (?:quick )?(?:summary|breakdown|"
                                    r"rundown)|what I found)\s*:[ \t]*\n?", re.I), ""),
    ("certainly", re.compile(r"^(?:Certainly|Absolutely|Great question|Good question)\s*[!.,]\s*", re.I), ""),
    ("couldn't confirm whether", re.compile(r"\bI (?:couldn't|could not|wasn't able to|was unable to) confirm "
                                            r"whether\b", re.I), "I don't know yet whether"),
)


def style_clean(text: str, keep_empty: bool = False) -> tuple:
    """(the reply without help-desk filler, the names of what came out). Quoted drafts, code and cards are never
    touched; a reply that would be left empty comes back as it was (`keep_empty`: a spoken sentence that was only
    filler is dropped)."""
    text = original = str(text or "")
    hits = []
    for name, pattern, said in STYLE:
        masked = _mask(text)
        found = [m for m in pattern.finditer(masked) if m.group(0).strip()]
        if not found:
            continue
        hits.append(name)
        for match in reversed(found):
            text = text[:match.start()] + said + text[match.end():]
    if not hits:
        return text, []
    out = re.sub(r"[ \t]{2,}", " ", text)
    out = re.sub(r"[ \t]+([,.;:!?)])", r"\1", out)
    out = re.sub(r"(?<=[!?])\.|(?<=[^.]\.)\.(?!\.)", "", out)
    out = re.sub(r"\(\s*\)", "", out).strip()
    out = out[:1].upper() + out[1:] if out[:1].islower() and not original[:1].islower() else out
    return (out, hits) if out or keep_empty else (original, [])


_ECHO_START = re.compile(r"^\s*(?:So,?\s+)?(?:you(?:'re| are)?\s+(?:want(?:ing)?|asked|asking|said|need|wanted)|"
                         r"you'd like)\b", re.I)
_TOKENS = re.compile(r"[a-z0-9']+")
_ECHO_STOP = {"you", "you're", "want", "wanted", "wanting", "asked", "asking", "said", "need", "me", "to", "so", "are",
              "the", "a", "an", "what's", "whats", "what", "is", "your", "my", "of", "on", "for", "i"}


def echo_clean(text: str, asked: str) -> tuple:
    """(the reply without an opening sentence that only says the user's words back, whether one went). Only an opening
    that starts "You want / You asked / So you're asking" and whose content words are the user's; never the whole
    reply."""
    text = str(text or "")
    spans = _sentences(_mask(text))
    if len(spans) < 2 or not _ECHO_START.match(text[spans[0][0]:spans[0][1]]):
        return text, False
    first = text[spans[0][0]:spans[0][1]]
    theirs = set(_TOKENS.findall(straight(asked).lower()))
    words = [w for w in _TOKENS.findall(first.lower()) if w not in _ECHO_STOP]
    if not words or sum(1 for w in words if w in theirs or w.rstrip("s") in theirs) / len(words) < 0.6:
        return text, False
    rest = text[spans[1][0]:].lstrip()
    return (rest, True) if rest.strip() else (text, False)


# ---- the reply ------------------------------------------------------------------------------------------------------

def check(text: str, asked: str, evs: List[Evidence], sid: str = "", surface: str = "") -> str:
    """The reply as it may go out: unbacked claims marked, filler and echoes taken out."""
    cfg = settings()
    if not cfg["enabled"] or not str(text or "").strip():
        return text
    if cfg["truth"]:
        bad = unbacked(claims(text), evs)
        for claim in bad:
            log_hit("unbacked", sid, surface, kind=claim.kind, sentence=claim.sentence)
        if bad:
            text = mark_unverified(text, bad)
    if cfg["shape"]:
        clean, said = style_clean(text)
        if said:
            text = clean
            log_hit("style", sid, surface, phrase=", ".join(said))
        clean, echoed = echo_clean(text, asked)
        if echoed:
            text = clean
            log_hit("style", sid, surface, phrase="echo")
    return text


def transform(response_text: str = "", session_id: str = "", platform: str = "", **kwargs):
    """Hermes' `transform_llm_output`: the final reply checked against the calls `post_tool_call` saw. The changed
    reply, or None to leave it as it is."""
    try:
        turn = _turn(session_id)
        if turn is None or not _gated(turn["surface"]):
            return None              # a turn this process never saw start, or a task's own notes
        out = check(response_text, turn["said"], list(turn["evidence"]), session_id, turn["surface"])
        return out if out != response_text else None
    except Exception as exc:  # noqa: BLE001 - open for the reply
        logger.error("reply gate failed; the reply goes out unchanged", exc_info=True)
        log_hit("error", session_id, "", error=f"{type(exc).__name__}: {exc}")
        return None
