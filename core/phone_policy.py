"""The phone rule: what may ping the user now, what waits for a digest, what is never sent.

A phone that buzzes for everything is a phone that gets muted, so the rule lives in code, not in prompt prose:
- now: an approval, a task that finished, failed or needs the user, an alarm (something broke). A reply to the user's
  own message never comes through here at all;
- digest: job notes, lessons, quotes, task progress. One message at the morning brief, in the afternoon and at the
  night wrap: one line per item, newest first, at most MAX_LINES;
- drop: empty results and chatter about the agent's own housekeeping ("No change", "Night wrap complete");
- quiet hours (default 00:00-08:00, set in the app): what would go now waits for the morning and arrives as one
  message, unless it is an emergency;
- a reminder the user set (kind "reminder") goes now at its time; in the quiet hours it waits for the morning unless
  they named the hour themselves (the core passes that as emergency).

`decide` is the rule (pure). The queue (state/phone-held.json) keeps what waits across a restart. `Gate` is the one
door the core's unprompted messages go through: it decides, then sends, holds or drops, and logs which
(logs/phone-policy.jsonl), so the rate can be read back later.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import threading
import time
import uuid

QUIET_HOURS = (0, 8)            # local: from midnight until 08:00
AFTERNOON = (15, 0)
MAX_LINES = 12
LINE_MAX = 140
MAX_CARDS = 3                   # held cards (a message with buttons) delivered after a digest
MAX_FILES = 3
MAX_HELD = 200
MAX_AGE_S = 3 * 86400
RETRY_S = 600                   # a digest that could not be sent (no network) is tried again after this
# A message that went "now" but never reached the phone (no network) is kept and sent again as itself. An outage
# alarm is stale by then (and often about the outage itself): never resent.
NO_RESEND = frozenset({"alarm"})
# A card with Approve or Deny is never resent either: an id-less one's "approve" would answer whatever a task is
# waiting on at tap time, so a stale card could approve another action. A held id-less one loses those buttons when it
# goes (_held_card). The approval kind itself is not in NO_RESEND: its no-button follow-up is still worth sending again.
NO_RESEND_VERBS = frozenset({"approve", "deny"})
# A try only counts while the network is up (Gate's `net_up`): an outage can last longer than four tries RETRY_S
# apart. Offline, a kept text waits without spending tries, up to RESEND_MAX_AGE_S (24 h, so a text lost late in the
# evening outlives the quiet hours that hold it until morning).
RESEND_TRIES = 4
RESEND_MAX_AGE_S = 24 * 3600
DUP_S = 600                     # the same unasked message again within this goes once

# What needs the user or breaks. `brief`, `wrap` and `weekly` are the reports they scheduled themselves.
NOW_KINDS = frozenset({"approval", "task", "alarm", "reply", "brief", "wrap", "weekly", "reminder", "job_alert"})
DIGEST_KINDS = frozenset({"quote", "learned", "lesson", "task_progress", "note"})
# Never dropped for what they say: a wrong guess here would hide something the user must see.
PROTECTED = frozenset({"approval", "task", "alarm", "reply", "reminder", "job_alert"})
# The same message again with a bigger number replaces the one still waiting ("3 of 7 steps done" ... "5 of 7").
SUPERSEDE = frozenset({"task_progress"})
# Focus hours are for noise, not for what needs the user: holding approvals would leave cards with dead buttons.
# These go through focus; sleep and the quiet hours still hold them.
FOCUS_PASS = PROTECTED


def _kind(kind):
    return str(kind or "").strip().lower()


def is_digest_kind(kind):
    kind = _kind(kind)
    return kind in DIGEST_KINDS or kind.startswith("job:")


# ---- how loud ------------------------------------------------------------------------------------------------------
# urgent: buzzes, never counted. needs_you: buzzes, from the day's budget. quiet: never buzzes.
URGENT, NEEDS_YOU, QUIET = "urgent", "needs_you", "quiet"
LEVELS = {
    "alarm": URGENT,
    "reminder": URGENT,                                                         # the user set it for that time
    "approval": NEEDS_YOU, "blocked": NEEDS_YOU, "reply": NEEDS_YOU, "bedtime": NEEDS_YOU, "break": NEEDS_YOU,
    "job_alert": NEEDS_YOU,                                                     # a failure a scheduled job found
    "task": QUIET, "brief": QUIET, "wrap": QUIET, "weekly": QUIET, "digest": QUIET,
}
BUZZ_BUDGET = 6
BUZZ_BUDGET_MAX = 50
# An answer to the user's own message is a conversation, not a ping.
UNCOUNTED = frozenset({"reply"})
# Over budget: now but silent, the digest would come too late. "job_alert": a failure a job found is still counted
# from the day's budget while there is one; it is never held for the digest the job's own report rides in.
TIMELY = frozenset({"bedtime", "break", "job_alert"})
# Over budget, what asks the user something goes now but silent too, mapped or not.
NEEDS_ANSWER = frozenset({"approval", "blocked"})
# Never dropped as a repeat (DUP_S): what needs the user or waits on their tap.
NEVER_DUP = PROTECTED | NEEDS_ANSWER


def level(kind, emergency=False, buttons=None):
    """One message's level. A kind nobody mapped buzzes (within the day's budget; over it, it goes now without the
    buzz, never to the digest); a digest kind is quiet; a quiet one carrying buttons needs the user (every
    notification with an action is one they must see)."""
    kind = _kind(kind)
    if emergency:
        return URGENT
    found = LEVELS.get(kind) or (QUIET if is_digest_kind(kind) else NEEDS_YOU)
    return NEEDS_YOU if found == QUIET and buttons else found


# ---- what the user changed from the app (state/phone-settings.json); the constants above are the fallback ----------
SETTINGS_FILE = "phone-settings.json"       # {"quiet_hours": [start, end] | "off", "afternoon": "HH:MM", "evening": "HH:MM"}
QUIET_MAX_HOURS = 14                        # a longer night would silence most of a day by one slip of the finger
AFTERNOON_BETWEEN = ((11, 0), (20, 0))      # the afternoon digest stays an afternoon one


def settings_path():
    from pa_paths import state_dir
    return os.path.join(state_dir(), SETTINGS_FILE)


def _settings(path=None) -> dict:
    try:
        with open(path or settings_path(), encoding="utf-8") as handle:
            found = json.load(handle)
        return found if isinstance(found, dict) else {}
    except Exception:  # noqa: BLE001 - missing, torn or unreadable: the constants
        return {}


def check_quiet_hours(value) -> tuple:
    """(start, end) as whole hours 0-23, or ValueError with the plain reason. start > end runs over midnight."""
    if not isinstance(value, (list, tuple)) or len(value) != 2 or not all(type(v) is int for v in value):
        raise ValueError("Quiet hours are two whole hours: when they start and when they end.")
    start, end = value
    if not (0 <= start <= 23 and 0 <= end <= 23):
        raise ValueError("Quiet hours run from 0 to 23.")
    span = (end - start) % 24
    if span == 0:
        raise ValueError("Quiet hours need a start and a later end.")
    if span > QUIET_MAX_HOURS:
        raise ValueError(f"Quiet hours can be at most {QUIET_MAX_HOURS} hours long.")
    return start, end


def check_afternoon(value) -> tuple:
    """(hour, minute) from "HH:MM", inside AFTERNOON_BETWEEN, or ValueError with the plain reason."""
    hit = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", value.strip()) if isinstance(value, str) else None
    if not hit:
        raise ValueError("A digest time is HH:MM.")
    at = (int(hit.group(1)), int(hit.group(2)))
    low, high = AFTERNOON_BETWEEN
    if not low <= at <= high:
        raise ValueError(f"The afternoon digest goes between {low[0]:02d}:{low[1]:02d} and {high[0]:02d}:{high[1]:02d}.")
    return at


EVENING_BETWEEN = ((17, 0), (23, 30))      # an optional evening digest


def quiet_off(path=None) -> bool:
    """The user turned quiet hours off ("quiet_hours": "off"): nothing waits for the morning."""
    return _settings(path).get("quiet_hours") == "off"


def evening(path=None):
    """The evening digest's (hour, minute) when the user set one inside EVENING_BETWEEN, else None."""
    hit = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(_settings(path).get("evening") or "").strip())
    if not hit:
        return None
    at = (int(hit.group(1)), int(hit.group(2)))
    return at if EVENING_BETWEEN[0] <= at <= EVENING_BETWEEN[1] else None


def quiet_hours(path=None) -> tuple:
    """(start, end): what the user set in the app when it is valid, else QUIET_HOURS."""
    try:
        return check_quiet_hours(_settings(path).get("quiet_hours"))
    except ValueError:
        return tuple(QUIET_HOURS)


def afternoon(path=None) -> tuple:
    """The afternoon digest's (hour, minute): what the user set when it is valid, else AFTERNOON."""
    try:
        return check_afternoon(_settings(path).get("afternoon"))
    except ValueError:
        return tuple(AFTERNOON)


def _set(key, value, path=None):
    path = path or settings_path()
    with _LOCK:
        kept = dict(_settings(path), **{key: value})
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(kept, handle)
        os.replace(tmp, path)


def set_quiet_hours(value, path=None) -> tuple:
    start, end = check_quiet_hours(value)
    _set("quiet_hours", [start, end], path)
    return start, end


def set_afternoon(value, path=None) -> tuple:
    hour, minute = check_afternoon(value)
    _set("afternoon", f"{hour:02d}:{minute:02d}", path)
    return hour, minute


def check_buzz_budget(value) -> int:
    if type(value) is not int or not 0 <= value <= BUZZ_BUDGET_MAX:
        raise ValueError(f"The daily buzz budget is a whole number from 0 to {BUZZ_BUDGET_MAX}.")
    return value


def buzz_budget(path=None) -> int:
    """How many non-urgent messages may buzz a day: what the user set when it is valid, else BUZZ_BUDGET."""
    try:
        return check_buzz_budget(_settings(path).get("buzz_budget"))
    except ValueError:
        return BUZZ_BUDGET


def set_buzz_budget(value, path=None) -> int:
    value = check_buzz_budget(value)
    _set("buzz_budget", value, path)
    return value


def take_buzz(now, path, budget=None) -> bool:
    """One buzz from today's budget (`path`, state/phone-budget.json; local day). False when it is spent."""
    budget = buzz_budget() if budget is None else budget
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    with _LOCK:
        try:
            with open(path, encoding="utf-8") as handle:
                kept = json.load(handle)
        except Exception:  # noqa: BLE001 - missing or torn: a fresh day
            kept = {}
        used = int(kept.get("used") or 0) if isinstance(kept, dict) and kept.get("day") == today else 0
        if used >= budget:
            return False
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"day": today, "used": used + 1}, handle)
        os.replace(tmp, path)
        return True


def give_back_buzz(now, path) -> None:
    """Undo one take_buzz: the message it was for did not go (an outage must not spend the budget)."""
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    with _LOCK:
        try:
            with open(path, encoding="utf-8") as handle:
                kept = json.load(handle)
        except Exception:  # noqa: BLE001 - nothing to give back
            return
        if not isinstance(kept, dict) or kept.get("day") != today or not int(kept.get("used") or 0):
            return
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"day": today, "used": int(kept["used"]) - 1}, handle)
        os.replace(tmp, path)


def quiet(now):
    """Inside the quiet hours (local time), or asleep or in focus (`hush`)? Read at decide time, so a change in the
    app holds from the next message."""
    return _night(now) or bool(hush(now))


def _night(now):
    """Inside the quiet hours the user set (local time), ignoring sleep and focus."""
    if quiet_off():
        return False
    start, end = quiet_hours()
    hour = time.localtime(now).tm_hour
    return start <= hour < end if start < end else (hour >= start or hour < end)


def hush(now):
    """"sleep" from the user's bedtime to their wake time, "focus" inside their focus hours, else "" (both opt-in in
    the plugin's life settings). Asleep, what would go now waits until they wake; in focus only what is not urgent
    waits (FOCUS_PASS goes); an emergency always goes. Never raises."""
    try:
        from personal_agent import sleep, today3
        return "sleep" if sleep.asleep(now) else "focus" if today3.in_focus(now) else ""
    except Exception:  # noqa: BLE001 - no plugin or a broken settings file: the plain quiet hours
        return ""


# ---- empty results and meta chatter: the whole reply, never a prefix ------------------------------------------------
_SPLIT = re.compile(r"(\.{3}|…|[.!?]+(?=\s|$)|:(?=\s|$)|\n+)")
_MARKUP = re.compile(r"[*_`#>~\"“”]+")
_BULLET = re.compile(r"^\s*(?:[-•–—]|\d+[.)])\s*")
_BARE = re.compile(r"^(?:done|ok|okay|all done|all good|got it|noted|complete|completed|finished)$")
_VERDICT = re.compile(
    r"^(?:so |and |still |verdict |result )?"
    r"(?:nothing(?: new| changed| has changed| to report| new to report| of note| to add| to save)?"
    r"|no (?:change|changes|news|updates?)|unchanged|all quiet)"
    r"(?: (?:since|from|vs|versus|against|after|compared (?:to|with)) [^,;]*"
    r"| (?:here|today|tonight|overnight|this time|this run|to report|at all|anywhere|across the board))*$")
_META = ("already existed", "already exists", "no duplicate", "wrap complete")
_LEAD_IN = re.compile(r"^(?:looking|comparing|compared|checking|checked|having|reading|going|"
                      r"i(?:'ve| have)? (?:checked|compared|looked|read|went))\b")
_SELF_PATCH = re.compile(r"learned:[^\n]*\bpatched\b[^\n]*skill\.md", re.IGNORECASE)
_HEAD_LINE = re.compile(r"^\s*[^\n]{1,60} · \d{1,2}:\d{2}[ \t]*(?:\n|$)")


def _segments(text):
    """The reply as (cleaned lowercase sentence, what ended it) pairs."""
    parts = _SPLIT.split(str(text or ""))
    out = []
    for i in range(0, len(parts), 2):
        end = parts[i + 1] if i + 1 < len(parts) else ""
        seg = _BULLET.sub("", _MARKUP.sub("", parts[i]))
        seg = " ".join(seg.split()).strip(" .,;:!-–—").lower()
        if seg:
            out.append((seg, end.strip()))
    return out


def _filler(seg, end):
    """'says nothing' (a verdict, housekeeping, a bare Done), 'lead' (a label or a lead-in before it), or ''."""
    if _BARE.match(seg) or _VERDICT.match(seg):
        return "nothing"
    if len(seg) <= 120 and any(phrase in seg for phrase in _META):
        return "nothing"
    plain = not re.search(r"\d", seg)
    if plain and _LEAD_IN.match(seg) and len(seg) <= 120:
        return "lead"
    if plain and end == ":" and len(seg) <= 60:
        return "lead"
    return ""


def is_empty(text):
    """A message that tells the user nothing: every sentence of it is "no change" in some phrasing, housekeeping
    ("already existed", "wrap complete"), a bare "Done." or the lead-in before one.

    For example: "Looking at the data against the last notes… **No change**", "Done. That memory entry already
    existed, so no duplicate. Night wrap complete.", or "Learned: Self-improvement review: Patched SKILL.md ..."."""
    text = _HEAD_LINE.sub("", str(text or ""), count=1)        # a report's title line ("🌙 Today · 23:30") says nothing
    if not text.strip() or _SELF_PATCH.search(text):
        return True
    kinds = [_filler(seg, end) for seg, end in _segments(text)]
    return bool(kinds) and all(kinds) and "nothing" in kinds


# ---- the rule -------------------------------------------------------------------------------------------------------
def decide(kind: str, text: str, now: float, *, emergency: bool = False, asked: bool = False, until=None) -> str:
    """"now", "digest", "hold" (quiet hours: delivered at 08:00) or "drop" for one unprompted phone message.

    `emergency`: it may wake the user (something broke while a task runs, what they asked to be woken for). `asked`:
    the user asked for this one, so it is no digest item; it still does not wake them. `until`: the moment it stops
    being worth sending (a heads-up once its event has started). A kind this does not know is never dropped: now by
    day, held by night."""
    kind = _kind(kind)
    if until is not None and now >= float(until):
        return "drop"
    # "bedtime": the bedtime message (bedtime.py) goes at the user's bedtime, inside the night it opens.
    if emergency or kind in ("reply", "bedtime"):
        return "now"
    digest = is_digest_kind(kind)
    if (digest or kind in NOW_KINDS) and kind not in PROTECTED and not asked and is_empty(text):
        return "drop"
    if digest and not asked:
        return "digest"
    if not quiet(now):
        return "now"
    if kind in FOCUS_PASS and not _night(now) and hush(now) == "focus":
        return "now"
    return "hold"


# ---- when the digests go --------------------------------------------------------------------------------------------
def digest_slots(brief_at=None, wrap_at=None):
    """The day's digest times as (hour, minute): the morning brief (never inside the quiet hours), the afternoon
    digest, the optional evening one and the night wrap."""
    import brief
    import routines
    hour, minute = brief.at(brief_at)
    morning = (hour, minute) if quiet_off() else max((hour, minute), (quiet_hours()[1], 0))
    extra = {evening()} - {None}
    return sorted({morning, afternoon(), tuple(wrap_at or routines.WRAP_AT)} | extra)


def _next_slot(after, slots):
    """The first digest time strictly after `after` (epoch seconds)."""
    start = dt.datetime.fromtimestamp(after)
    for day in (start.date(), start.date() + dt.timedelta(days=1)):
        for hour, minute in slots:
            slot = dt.datetime.combine(day, dt.time(hour, minute))
            if slot > start:
                return slot.timestamp()
    return after


# ---- the queue of what waits (state/phone-held.json) ----------------------------------------------------------------
_LOCK = threading.RLock()


def held_path():
    from pa_paths import state_dir
    return os.path.join(state_dir(), "phone-held.json")


def load(path=None):
    """What is waiting, oldest first. A missing or torn file is an empty queue."""
    try:
        with open(path or held_path(), encoding="utf-8") as handle:
            items = json.load(handle).get("items")
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    except (OSError, ValueError, AttributeError):
        return []


def _save(items, path=None):
    path = path or held_path()
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"items": items}, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _shape(text):
    """A message's first line with its numbers taken out: "3 of 7 steps done" and "5 of 7 steps done" are one."""
    first = next((line for line in str(text or "").split("\n") if line.strip()), "")
    return re.sub(r"\d+", "#", " ".join(first.split()).lower())[:80]


def hold(item, path=None, now=None):
    """Keep one message for later: {"kind", "text", "cls": "digest"|"hold", "at", "buttons"?, "file"?}. Bounded
    (MAX_HELD items, MAX_AGE_S), and a newer copy of a SUPERSEDE kind replaces the older (a progress line that grew
    from "3 of 7" to "5 of 7" is said once). -> the queue."""
    now = time.time() if now is None else now
    item = dict(item)
    item.setdefault("at", now)
    item.setdefault("cls", "digest")
    item.setdefault("id", uuid.uuid4().hex[:12])
    item["kind"] = _kind(item.get("kind"))
    item["text"] = str(item.get("text") or "")
    with _LOCK:
        items = [i for i in load(path) if now - float(i.get("at") or 0) <= MAX_AGE_S]
        if item["kind"] in SUPERSEDE and not item.get("file"):
            shape = _shape(item["text"])
            items = [i for i in items if not (i.get("kind") == item["kind"] and not i.get("file")
                                              and _shape(i.get("text")) == shape)]
        items = (items + [item])[-MAX_HELD:]
        _save(items, path)
    return items


def due(now, path=None, slots=None):
    """What should be delivered at `now`: night items once the quiet hours end, digest items once a digest time has
    passed since they were held (so a core that was closed at digest time delivers at its next start). Nothing is due
    inside the quiet hours, except a kept resend (a message already decided "now" that the network lost): by night
    only an answer to the user's own message or an emergency, as they would have gone at night in the first place."""
    items = [i for i in load(path) if not expired(i, now)]
    resend = [i for i in items if i.get("cls") == "resend"]       # it was already decided "now": no digest slot
    if quiet(now):
        return [i for i in resend if i.get("kind") == "reply" or i.get("emergency") or i.get("asked")]
    slots = slots or digest_slots()
    return resend + [i for i in items if i.get("cls") != "resend"
                     and (i.get("cls") == "hold" or _next_slot(float(i.get("at") or 0), slots) <= now)]


def expired(item, now):
    """A held message whose moment has passed (a heads-up for an event that has started)."""
    return item.get("until") is not None and now >= float(item["until"])


def forget(ids, path=None):
    """Take delivered items off the queue."""
    ids = set(ids)
    if not ids:
        return
    with _LOCK:
        _save([i for i in load(path) if i.get("id") not in ids], path)


def _same_buttons(a, b) -> bool:
    """Two button sets as the phone shows them: tuples or stored lists, the same rows and cells (ids included)."""
    norm = lambda rows: [[[str(x) for x in cell] for cell in row] for row in rows or []]
    try:
        return norm(a) == norm(b)
    except TypeError:
        return False


def forget_resent(kind, text, buttons=None, path=None) -> int:
    """A copy of a kept resend just reached the phone: take the kept one off so flush does not send it a second time.
    Matched on kind, text (spacing aside) and the exact buttons, so a card bound to one id never takes another card's entry. -> how many were taken off."""
    kind, said = _kind(kind), " ".join(str(text or "").split())
    with _LOCK:
        items = load(path)
        keep = [i for i in items if not (i.get("cls") == "resend" and not i.get("file") and i.get("kind") == kind
                                         and " ".join(str(i.get("text") or "").split()) == said
                                         and _same_buttons(i.get("buttons"), buttons))]
        if len(keep) != len(items):
            _save(keep, path)
    return len(items) - len(keep)


def _max_file_bytes() -> int:
    """The largest file the phone sends (phone.py's limit)."""
    try:
        from phone import MAX_FILE_BYTES
        return int(MAX_FILE_BYTES)
    except Exception:  # noqa: BLE001
        return 20 * 1024 * 1024


def _asks_approval(buttons) -> bool:
    """Any button is an Approve or Deny: cells are (label, verb, argument) as the core builds them."""
    try:
        return any(len(cell) > 1 and str(cell[1]).strip().lower() in NO_RESEND_VERBS
                   for row in buttons or [] for cell in row)
    except TypeError:
        return False


def _unbound_ok(cell) -> bool:
    """An Approve or Deny button that names no item: (label, verb, "") or a ready-made (label, "<prefix>:approve:")."""
    try:
        if len(cell) == 2:
            _prefix, verb, arg = (str(cell[1]).split(":", 2) + ["", ""])[:3]
        else:
            verb, arg = cell[1], cell[2] if len(cell) > 2 else ""
        return str(verb).strip().lower() in NO_RESEND_VERBS and not str(arg or "").strip()
    except (TypeError, IndexError):
        return False


HELD_OK_LINE = "(It waited for the morning, so its buttons are off: open the app to see what still needs your OK.)"


def _held_card(text, buttons):
    """A held card as it may go out later: an Approve/Deny that names no item is taken off (the phone's "approve" would
    answer whatever waits at tap time, maybe another action), with a line saying where to answer. -> (text, buttons)."""
    kept = [[cell for cell in row if not _unbound_ok(cell)] for row in buttons or []]
    kept = [row for row in kept if row]
    if kept == [list(row) for row in buttons or []]:
        return text, buttons
    return f"{text}\n{HELD_OK_LINE}", kept or None


def _unsendable(path) -> bool:
    """A file the phone can never send: gone, or over its size limit (sending it again would fail the same way)."""
    try:
        return not os.path.isfile(path) or os.path.getsize(path) > _max_file_bytes()
    except OSError:
        return True


def bump_tries(item_id, path=None):
    """One more failed resend of a kept message."""
    with _LOCK:
        items = load(path)
        for item in items:
            if item.get("id") == item_id:
                item["tries"] = int(item.get("tries") or 0) + 1
        _save(items, path)


# ---- the digest message ---------------------------------------------------------------------------------------------
def one_line(text, limit=LINE_MAX):
    """A message as one line: its label ("📡 Report:", "📡 Report · 09:04") and the first thing it says. A card
    (phone_cards, light HTML) is read without its tags."""
    text = str(text or "")
    if text.startswith("<b>") and "</b>" in text:
        from phone_cards import strip_html
        text = strip_html(text)
    lines = [" ".join(_BULLET.sub("", line).replace("**", "").replace("`", "").split())
             for line in str(text or "").split("\n")]
    lines = [line for line in lines if line]
    if not lines:
        return ""
    line = lines[0]
    if (line.endswith(":") or _HEAD.search(line)) and len(lines) > 1:
        line = f"{_HEAD.sub('', line).rstrip(':')}: {lines[1]}"          # "📡 Report: three files changed"
    return line if len(line) <= limit else cut(line, limit)


_HEAD = re.compile(r" · \d{1,2}:\d{2}$")                   # a report's title line (routines.report_head)
_SENTENCE_END = re.compile(r"[.!?](?=\s)")
_CLAUSE_END = re.compile(r"[,;:](?=\s)|\s[-–—](?=\s)")


def cut(line, limit=LINE_MAX):
    """`line` in at most `limit` characters, ended where a sentence, then a clause, then a word ends; never mid-word
    (never "Only 2 o…"). A cut that is not at a sentence end says so with "…"."""
    line = str(line or "")
    if len(line) <= limit:
        return line
    head = line[:limit - 1]
    for pattern, mark in ((_SENTENCE_END, ""), (_CLAUSE_END, "…")):
        ends = [m.start() + (1 if mark == "" else 0) for m in pattern.finditer(head)]
        ends = [e for e in ends if e >= limit // 2]
        if ends:
            return head[:ends[-1]].rstrip(" ,;:-–—") + mark
    space = head.rfind(" ")
    return (head[:space] if space > 0 else head).rstrip(" ,;:-–—") + "…"


def _newest_first(items):
    return sorted(items, key=lambda i: float(i.get("at") or 0), reverse=True)


def cards(items):
    """(held cards to deliver as their own messages, newest first; how many older ones are left out)."""
    found = _newest_first(i for i in items if i.get("buttons") and not i.get("file"))
    return found[:MAX_CARDS], max(0, len(found) - MAX_CARDS)


# ---- the digest's words ---------------------------------------------------------------------------------------------
DIGEST_TITLE = "🗞 Digest:"
DIGEST_NIGHT_TITLE = "🌅 While you slept:"
DIGEST_FOCUS_TITLE = "🎯 Held during focus:"
DIGEST_ROW = "• "
DIGEST_LABELS_MAX = 3
# What a digest line is about, by its message kind. A job:NAME nobody mapped is NAME; any other kind names nothing.
DIGEST_KIND_LABELS = {"task_progress": "task steps", "quote": "a quote", "learned": "lessons", "lesson": "lessons",
                      "note": "notes"}


def digest_label(kind) -> str:
    """What a digest line of this kind is about, or "" when nothing says."""
    kind = _kind(kind)
    if kind in DIGEST_KIND_LABELS:
        return DIGEST_KIND_LABELS[kind]
    return kind[4:].replace("_", " ").strip() if kind.startswith("job:") else ""


def digest_title(kinds) -> str:
    """The digest's title naming what is inside, first-shown first ("🗞 Digest: task steps, notes"; at most
    DIGEST_LABELS_MAX, then "+N"); plain "🗞 Digest:" when no kind names anything."""
    labels = list(dict.fromkeys(label for label in (digest_label(k) for k in kinds) if label))
    if not labels:
        return DIGEST_TITLE
    more = len(labels) - DIGEST_LABELS_MAX
    return f"{DIGEST_TITLE} {', '.join(labels[:DIGEST_LABELS_MAX])}" + (f" +{more}" if more > 0 else "")


def render_digest(items):
    """The one message for everything due: one line per item, what needed the user in the night first, then newest
    first, at most MAX_LINES with "+N more in the app". Cards (items with buttons) are not lines: they follow as
    their own messages, and the ones beyond MAX_CARDS are a count here. "" when there is nothing to say."""
    plain = [i for i in items if not i.get("buttons") and not i.get("file")]
    night = _newest_first(i for i in plain if i.get("cls") == "hold")
    rest = _newest_first(i for i in plain if i.get("cls") != "hold")
    # the same line twice says it once
    kinds, lines = {}, []
    for item in night + rest:
        line = one_line(item.get("text"))
        if line and line not in kinds:
            kinds[line] = item.get("kind")
            lines.append(line)
    _shown, older = cards(items)
    if not lines and not older:
        return ""
    focus = bool(night) and all(i.get("why") == "focus" for i in night)
    # the title names what the shown lines are about ("Digest" alone says nothing on the lock screen)
    out = [(DIGEST_FOCUS_TITLE if focus else DIGEST_NIGHT_TITLE) if night and not rest
           else digest_title(kinds[line] for line in lines[:MAX_LINES])]
    out += [DIGEST_ROW + line for line in lines[:MAX_LINES]]
    if older:
        out.append(f"{older} older card{'s' if older != 1 else ''} waiting in the app")
    if len(lines) > MAX_LINES:
        out.append(f"+{len(lines) - MAX_LINES} more in the app")
    return "\n".join(out)


# ---- twins: the same fact from two jobs within TWIN_S goes once ----------------------------------------------------
# Two scheduled jobs often notice the same thing (an alarm at 07:19, then a later job's report of the same failure).
# A fact is one line: its numbers and its key words, without the report's title (" · HH:MM"), clock times, case,
# emoji or markup. A later message is a twin only when EVERY line of it says what an earlier one already did; one new
# line and it goes whole. False drops are worse than missed twins: the later twin is dropped only for the kinds below
# (a job's report or note), never an alarm, a card, what the user asked for, an emergency, money, or an event, and the
# earlier one counts only once it reached the phone. Kept in memory: after a restart a twin goes again, which errs
# toward sending.
TWIN_S = 6 * 3600
TWIN_KINDS = frozenset({"job_alert", "learned", "lesson", "note"})
TWIN_MIN_SHARED = 3             # key words two lines with the same numbers must share
TWIN_OVERLAP = 0.6              # ... as a share of the shorter line's key words
TWIN_PLAIN_MIN = 5              # a line with no number is a twin only with the very same key words, at least this many
_TWIN_STOP = frozenset("""
an as at be by do go if in is it me my no of ok on or so to up us we am he
the and for are was were with that this from have has had not but you your its they them their there then than what
when which who whom will would can cannot could should still just now all any one some into onto out off been being
about after before until since here also only more most very our his her she him did does done get got let lets
say says said tell told see seen yet too again ago via per each both either nor how why where while http https www
com please there's it's i'm i've i'll you're they're isn't aren't don't didn't can't won't
""".split())
_TWIN_CLOCK = re.compile(r"\b\d{1,2}:\d{2}\b")
_TWIN_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_TWIN_WORD = re.compile(r"[a-z][a-z0-9_]*")
_TWIN_TAG = re.compile(r"<[^>]{1,60}>")
# money is never dropped as a twin, whatever its kind: an amount or a payment that happened
_MONEY = re.compile(r"[$€£]\s?\d|\d\s?(?:usd|eur|egp|gbp)\b|\b(?:paid|payment (?:received|failed)|refund(?:ed)?|"
                    r"invoice|charged?|chargeback|payout|new order)\b", re.IGNORECASE)


def _twin_word(word):
    word = word.replace("’", "'")
    word = word[:-2] if word.endswith("'s") else word
    return word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith("ss") else word


def fact_signature(line):
    """One line's fact: (its numbers, its key words), clock times, case, emoji and markup left out."""
    line = _TWIN_TAG.sub(" ", str(line or "")).lower().replace("’", "'")
    line = _TWIN_CLOCK.sub(" ", line)
    numbers = frozenset(n.replace(",", "") for n in _TWIN_NUMBER.findall(line))
    words = frozenset(_twin_word(w) for w in re.findall(r"[a-z][a-z0-9_'’]*", line))
    return numbers, frozenset(w for w in words if w not in _TWIN_STOP and _TWIN_WORD.fullmatch(w))


def fact_signatures(text) -> list:
    """The facts a message says, one per line: a report's title line (" · HH:MM") and lines with no key word are
    none. The same fact twice in one message counts once."""
    out = []
    for line in _TWIN_TAG.sub(" ", str(text or "")).split("\n"):
        line = line.strip()
        if not line or _HEAD.search(line):
            continue
        sig = fact_signature(line)
        if sig[1] and sig not in out:
            out.append(sig)
    return out


def same_fact(a, b) -> bool:
    """Two lines say the same fact: the same numbers (at least one) and most of the shorter line's key words; with no
    number at all, the very same key words (TWIN_PLAIN_MIN or more)."""
    (nums_a, words_a), (nums_b, words_b) = a, b
    if nums_a != nums_b:
        return False
    if not nums_a:
        return words_a == words_b and len(words_a) >= TWIN_PLAIN_MIN
    shared = len(words_a & words_b)
    return shared >= TWIN_MIN_SHARED and shared / max(1, min(len(words_a), len(words_b))) >= TWIN_OVERLAP


def is_twin(text, earlier) -> bool:
    """Every fact `text` says is already in one of the `earlier` texts (or signature lists). Pure."""
    facts = fact_signatures(text)
    said = [sig for old in earlier for sig in (old if isinstance(old, list) else fact_signatures(old))]
    return bool(facts) and all(any(same_fact(fact, old) for old in said) for fact in facts)


def twin_kind(kind) -> bool:
    """May a message of this kind be dropped as the later twin? A job's report or note, never what needs the user."""
    kind = _kind(kind)
    return kind in TWIN_KINDS or kind.startswith("job:")


# ---- the door ---------------------------------------------------------------------------------------------------------
class Gate:
    """Every unprompted phone message goes through `push`; `flush` (once a minute) delivers what is due.

    `send(text, buttons=None)` and `send_file(path, caption)` are the real senders (False = it did not go).
    `awake(now)`: the user wrote to the agent in the last minutes, so the night does not hold what would go now.
    `net_up()`: is the network there (probes.net_ok)? Asked only after a kept resend fails; a failed try while it is
    down does not count toward RESEND_TRIES. None counts every failed try. `as_kind(kind)`: a context manager each
    send runs inside, so the sender knows what the message is (apns.KIND, the app's section): its own kind now, after
    a hold and on a resend; "digest" for the digest message. Fails open: a message this cannot decide on or hold goes
    out at once."""

    def __init__(self, send, send_file=None, path=None, awake=None, log_path=None, brief_at=None, budget_path=None,
                 settings_path=None, net_up=None, as_kind=None):
        self._send, self._send_file, self._net_up = send, send_file, net_up
        self._as_kind = as_kind
        self._path, self._awake, self._log_path, self._brief_at = path, awake, log_path, brief_at
        # With a budget file the levels are on: `send` then also takes `silent=True`.
        self._budget_path, self._settings_path = budget_path, settings_path
        self._retry_at = 0.0
        self._recent = {}          # (kind, text, buttons) -> when it last went, for DUP_S
        self._said = []            # what reached the phone in the last TWIN_S: {"at", "kind", "facts"}, for twins

    def said(self, kind, text, now):
        """Note what just reached the phone, for the twins of the next TWIN_S."""
        try:
            facts = fact_signatures(text)
            self._said = [s for s in self._said if now - s["at"] < TWIN_S]
            if facts:
                self._said.append({"at": now, "kind": _kind(kind), "facts": facts})
        except Exception:  # noqa: BLE001 - bookkeeping never fails a send
            pass

    def twin(self, kind, text, now, *, buttons=None, emergency=False, asked=False, also=()):
        """The earlier message `text` is a twin of ({"at", "kind", "facts"}), or None. Only a kind that may be dropped
        (`twin_kind`), never with buttons, asked for, an emergency or money. `also`: more earlier ones (a digest's own
        lines). Fails open: None."""
        try:
            if emergency or asked or buttons or not twin_kind(kind) or _MONEY.search(str(text or "")):
                return None
            facts = fact_signatures(text)
            if not facts:
                return None
            earlier = [s for s in self._said if now - s["at"] < TWIN_S] + list(also)
            hits = []
            for fact in facts:
                hit = next((s for s in earlier if any(same_fact(fact, old) for old in s["facts"])), None)
                if hit is None:
                    return None
                hits.append(hit)
            return min(hits, key=lambda s: s["at"])
        except Exception:  # noqa: BLE001
            return None

    def _log_twin(self, kind, text, earlier, now):
        """One line a dropped twin, with what it repeated: "(twin of alarm 09:00) ..."."""
        at = time.strftime("%H:%M", time.localtime(float(earlier.get("at") or now)))
        self._log(kind, "twin", f"(twin of {earlier.get('kind') or 'a message'} {at}) {text}", now)

    def _loudness(self, kind, now, emergency, asked, buttons):
        """"buzz", "counted" (a buzz taken from the day's budget), "silent" or "digest" (the day's buzzes are spent
        and nothing in it needs a tap now) for one message that goes now. Fails open: a buzz."""
        if not self._budget_path:
            return "buzz"
        try:
            found = level(kind, emergency, buttons)
            if found == QUIET:
                return "silent"
            if found == URGENT or asked or _kind(kind) in UNCOUNTED:
                return "buzz"
            if take_buzz(now, self._budget_path, buzz_budget(self._settings_path)):
                return "counted"
            # over budget: an approval or a card waiting for the digest would time out, so it goes without the buzz;
            # so does what asks the user something, mapped or not (only the known noisy kinds wait for the digest)
            kind = _kind(kind)
            later = kind in LEVELS and kind not in TIMELY | NEEDS_ANSWER
            return "digest" if not buttons and later else "silent"
        except Exception:  # noqa: BLE001
            return "buzz"

    def _out(self, text, buttons=None, silent=False, kind=None):
        """`kind`: what the message is, set around the send (`as_kind`); a broken `as_kind` never stops the send."""
        kw = {}
        if buttons:
            kw["buttons"] = buttons
        if silent:
            kw["silent"] = True
        with contextlib.ExitStack() as scope:
            if kind is not None and self._as_kind is not None:
                try:
                    scope.enter_context(self._as_kind(_kind(kind)))
                except Exception:  # noqa: BLE001 - the message still goes, kindless as before
                    pass
            return self._send(text, **kw)

    def _file_out(self, path, caption=""):
        if self._send_file is None:
            return False
        return self._send_file(path, caption)

    def _decide(self, kind, text, now, emergency, asked, until=None):
        try:
            decision = decide(kind, text, now, emergency=emergency, asked=asked, until=until)
            if decision == "hold" and self._awake is not None and self._awake(now):
                decision = "now"
            return decision
        except Exception:  # noqa: BLE001 - fail open
            return "now"

    def _log(self, kind, decision, text, now):
        if not self._log_path:
            return
        try:
            with open(self._log_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps({"at": round(now, 1), "kind": _kind(kind), "decision": decision,
                                         "text": str(text)[:160]}, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001
            pass

    def _keep(self, item, now):
        """Hold it; False when the queue cannot be written (the caller sends it now instead)."""
        try:
            hold(item, path=self._path, now=now)
            return True
        except Exception:  # noqa: BLE001
            return False

    def _resend_later(self, kind, text, buttons, now, until=None, file=None, silent=False, emergency=False,
                      counted=False, asked=False):
        """It did not reach the phone: kept to go again, whole, once a send works, as loud as it was meant to be. `counted`:
        it was entitled to one buzz from the day's budget (given back when it failed; taken again when it goes).
        False when it is not worth resending."""
        if _kind(kind) in NO_RESEND or _asks_approval(buttons):
            return False
        item = {"kind": kind, "text": str(text), "cls": "resend", "at": now, "tries": 0, "silent": bool(silent),
                "emergency": bool(emergency), "counted": bool(counted), "asked": bool(asked)}
        if until is not None:
            item["until"] = float(until)
        if buttons:
            item["buttons"] = [[list(cell) for cell in row] for row in buttons]
        if file:
            item["file"] = str(file)
        return self._keep(item, now)

    def _online(self) -> bool:
        """Was that failure with the network up? Unknown (no check, or the check broke) counts as up: the tries stay
        bounded."""
        if self._net_up is None:
            return True
        try:
            return bool(self._net_up())
        except Exception:  # noqa: BLE001
            return True

    def _flush_resends(self, items, now):
        """Send kept messages again, oldest first, each as itself. -> (sent, ids gone); stops at the first failure."""
        sent, gone = 0, []
        for item in sorted(items, key=lambda i: float(i.get("at") or 0)):
            tries, age = int(item.get("tries") or 0), now - float(item.get("at") or 0)
            if tries >= RESEND_TRIES or age > RESEND_MAX_AGE_S:
                why = f"{tries} tries failed" if tries >= RESEND_TRIES else f"{round(age / 3600, 1)} h old"
                self._log(item.get("kind"), "resend_dropped", f"({why}) {item.get('text') or item.get('file') or ''}",
                          now)
                gone.append(item["id"])
                continue
            took = False
            if item.get("file") and _unsendable(item["file"]):
                gone.append(item["id"])                # it can never go: not tried again, and it holds nothing up
                continue
            if item.get("file"):
                went = self._file_out(item["file"], item.get("text") or "")
            else:
                text = str(item.get("text") or "")
                if not text.startswith("<b>"):        # a card stays a card: no line in front of its tags
                    late = time.strftime("%H:%M", time.localtime(float(item.get("at") or now)))
                    text = f"(Couldn't reach your phone at {late}; here it is now.)\n{text}"
                buttons = [[tuple(cell) for cell in row] for row in item.get("buttons") or []] or None
                silent = bool(item.get("silent"))
                if item.get("counted") and self._budget_path and not silent:
                    # the buzz was given back when it failed: take it again now, or go silent when the day's are spent
                    try:
                        took = take_buzz(now, self._budget_path, buzz_budget(self._settings_path))
                        silent = not took
                    except Exception:  # noqa: BLE001 - as _loudness: fail open, a buzz
                        took = False
                went = self._out(text, buttons, silent=silent, kind=item.get("kind"))
                if went is False and took:
                    give_back_buzz(now, self._budget_path)
            if went is False:
                if self._online():
                    bump_tries(item["id"], path=self._path)    # offline: it waits for the network, no try spent
                break
            gone.append(item["id"])
            sent += 1
        return sent, gone

    def push(self, kind, text, buttons=None, *, emergency=False, asked=False, now=None, until=None):
        """One message: sent, held or dropped. -> the decision. `until`: when it stops being worth sending."""
        now = time.time() if now is None else now
        # The same unasked message within DUP_S goes once. What needs the user (NEVER_DUP), what they asked for, an
        # emergency and a message with no kind (a task's question) are never dropped: a task could wait on the second
        # copy.
        key = None
        # A card with Approve/Deny is never a repeat either, whatever its kind: its tap is what a task waits on. Kept resends go out through _flush_resends, not here, so this never drops one.
        if (not asked and not emergency and _kind(kind) and _kind(kind) not in NEVER_DUP
                and not _asks_approval(buttons)):
            try:
                key = (_kind(kind), str(text), json.dumps(buttons or [], default=str))
            except Exception:  # noqa: BLE001 - fails open: no dedupe for this one
                key = None
        if key is not None and now - self._recent.get(key, -1e18) < DUP_S:
            self._log(kind, "dup", text, now)
            return "dup"
        earlier = self.twin(kind, text, now, buttons=buttons, emergency=emergency, asked=asked)
        if earlier is not None:
            self._log_twin(kind, text, earlier, now)
            return "twin"
        self.last_went = None
        decision = self._decide(kind, text, now, emergency, asked, until)
        loud = self._loudness(kind, now, emergency, asked, buttons) if decision == "now" else ""
        if loud == "digest":
            decision = "digest"
        if decision in ("digest", "hold"):
            keep_buttons = buttons if decision == "hold" else None
            item = {"kind": kind, "text": str(text), "cls": decision, "at": now}
            why = hush(now) if decision == "hold" else ""
            if why:
                item["why"] = why                  # focus-held items get their own digest title
            if until is not None:
                item["until"] = float(until)
            if keep_buttons:
                item["buttons"] = [[list(cell) for cell in row] for row in keep_buttons]
            if not self._keep(item, now):
                decision = "now"
        self._log(kind, decision, text, now)
        if decision == "now":
            went = self._out(text, buttons, silent=loud in ("silent", "digest"), kind=kind)
            if went is False:
                if loud == "counted":
                    give_back_buzz(now, self._budget_path)      # it never reached the phone: the buzz is not spent
                self._resend_later(kind, text, buttons, now, until, silent=loud in ("silent", "digest"),
                                   emergency=emergency, counted=loud == "counted", asked=asked)
            # Whether this copy reached the phone (False: kept for a resend). The decision stays "now".
            self.last_went = went is not False
            if went is not False:
                self.said(kind, text, now)
            if went is not False and key is not None:           # only a copy that reached the phone counts as sent
                self._recent = {k: at for k, at in list(self._recent.items()) if now - at < DUP_S}
                self._recent[key] = now
            if went is not False:
                try:
                    if forget_resent(kind, text, buttons, path=self._path):
                        self._log(kind, "resend_superseded", text, now)   # this copy went: the kept one is not due
                except Exception:  # noqa: BLE001 - bookkeeping never fails a send
                    pass
        return decision

    def push_file(self, path, caption="", *, kind="task", emergency=False, asked=False, now=None):
        """A file for the user's phone: with its message by day, after the morning message when it was made in the
        night."""
        now = time.time() if now is None else now
        said = str(caption or "") or os.path.basename(str(path))
        decision = self._decide(kind, said, now, emergency, asked)
        held = {"kind": kind, "text": str(caption or ""), "cls": decision, "at": now, "file": str(path)}
        if decision in ("digest", "hold") and not self._keep(held, now):
            decision = "now"
        self._log(kind, decision, f"[file] {os.path.basename(str(path))} {caption}", now)
        if decision == "now" and self._send_file is not None:
            if self._file_out(path, caption) is False and not _unsendable(path):
                self._resend_later(kind, caption, None, now, file=path, emergency=emergency, asked=asked)
        return decision

    def _night_buzz(self, ready, now) -> str:
        """Should the message that brings what the night (or focus) held buzz? "buzz" when any of it is urgent;
        "counted" when any needs the user and the day's budget has one; else "". Digest items were never
        going to buzz."""
        if not self._budget_path:
            return ""
        try:
            found = {level(i.get("kind"), buttons=i.get("buttons")) for i in ready if i.get("cls") == "hold"}
            if URGENT in found:
                return "buzz"
            if NEEDS_YOU in found and take_buzz(now, self._budget_path, buzz_budget(self._settings_path)):
                return "counted"
            return ""
        except Exception:  # noqa: BLE001 - silent, as before
            return ""

    def _drop_twins(self, ready, now):
        """The held lines a digest would say that already reached the phone (or that an older line of this digest says), left
        out and taken off the queue, one log line each. A line is read as the digest shows it (`one_line`). Cards,
        files and resends are never twins here."""
        keep, gone, said = [], [], []
        for item in sorted(ready, key=lambda i: float(i.get("at") or 0)):
            line = "" if item.get("buttons") or item.get("file") else one_line(item.get("text"))
            earlier = self.twin(item.get("kind"), line, now, also=said) if line else None
            if earlier is not None:
                self._log_twin(item.get("kind"), line, earlier, now)
                gone.append(item.get("id"))
                continue
            keep.append(item)
            facts = fact_signatures(line) if line else []
            if facts:
                said.append({"at": float(item.get("at") or now), "kind": _kind(item.get("kind")), "facts": facts})
        if gone:
            forget(gone, path=self._path)
        return [i for i in ready if i in keep]

    def flush(self, now=None):
        """Deliver what is due: one digest message, then up to MAX_CARDS held cards with their buttons, then files.
        -> how many messages went. What could not go stays queued and is tried again after RETRY_S."""
        now = time.time() if now is None else now
        with _LOCK:
            if now < self._retry_at:
                return 0
            if not quiet(now):
                forget([i.get("id") for i in load(self._path) if expired(i, now)], path=self._path)
            ready = due(now, path=self._path, slots=digest_slots(brief_at=self._brief_at))
            if not ready:
                return 0
            resend = [i for i in ready if i.get("cls") == "resend"]
            ready = [i for i in ready if i.get("cls") != "resend"]
            resent, resent_gone = self._flush_resends(resend, now) if resend else (0, [])
            if resent_gone:
                forget(resent_gone, path=self._path)
            if resend and len(resent_gone) < len(resend):
                self._retry_at = now + RETRY_S                   # still no network: digests wait too
                return resent
            if not ready:
                return resent
            ready = self._drop_twins(ready, now)
            if not ready:
                return resent
            shown, _older = cards(ready)
            files = _newest_first(i for i in ready if i.get("file"))
            gone = [i["id"] for i in ready if i not in shown and not i.get("file")]
            gone += [i["id"] for i in files[MAX_FILES:]]
            sent = 0
            text = render_digest(ready)
            ok = True
            # A reminder held at 03:00 must not arrive silent in the morning. What the night held keeps its buzz:
            # the first message out buzzes when any of it is urgent or needs the user; one buzz, never one per card.
            loud = self._night_buzz(ready, now)
            hushed = bool(self._budget_path) and not loud
            if text:
                ok = self._out(text, silent=hushed, kind="digest") is not False
                sent += 1 if ok else 0
                if ok:
                    self.said("digest", text, now)
                hushed = bool(self._budget_path)
            for card in shown if ok else []:
                buttons = [[tuple(cell) for cell in row] for row in card["buttons"]]
                card_text, buttons = _held_card(card["text"], buttons)
                quiet_card, hushed = hushed, bool(self._budget_path)
                if self._out(card_text, buttons, silent=quiet_card, kind=card.get("kind")) is False:
                    ok = False
                    break
                self.said(card.get("kind"), card_text, now)
                gone.append(card["id"])
                sent += 1
            for item in files[:MAX_FILES] if ok else []:
                if self._send_file is not None and self._file_out(item["file"], item.get("text") or "") is not False:
                    sent += 1
                gone.append(item["id"])           # a file that is gone or too big is not tried again
            if not ok:
                if loud == "counted" and not sent:
                    give_back_buzz(now, self._budget_path)
                self._retry_at = now + RETRY_S
                if not text or sent:
                    forget(gone, path=self._path)  # the digest went, a card did not: only the card waits
                return sent + resent
            forget(gone, path=self._path)
            if sent:
                self._log("digest", "delivered", text or f"{sent} held", now)
            return sent + resent
