"""The user's routines: optional quotes through the day, a night wrap, a weekly review, and a few background
agent jobs. The morning brief (brief.py) and the memory pass (daily.py) are the others.

Everything here is a pure function over (now, state) so it is tested without clocks; the core's routines loop
runs them while the core is open (nothing runs while the app is closed) and catches up within a window.

    state/scheduled-off.json   stops every clock job (the user's "turn off all scheduled jobs" switch)
    state/routines-off.json    the ones the user stopped, {name: {by, why, at}} (personal_agent/switches.py)
    state/routine-times.json   the user's own times: {"brief": "08:00", "wrap": "22:00", "weekly": "Sun 20:00"}
"""
from __future__ import annotations

import datetime as dt
import json
import os
import random
import re

import phone_policy
from personal_agent import switches
from textutil import jsonl_tail

# ---- when ---------------------------------------------------------------------------------------------------------
# Quotes (off unless the user turns them on): one at a random minute inside each window, fixed per day, so a restart
# keeps the same times.
QUOTE_WINDOWS = ((9, 0, 10, 0), (12, 0, 13, 0), (15, 0, 16, 0), (18, 0, 19, 0))
QUOTE_LATE_S = 90 * 60          # a quote missed by more than this (app closed) is skipped, not sent late
TIMES_FILE = "routine-times.json"       # read once at start, so a change needs a restart


def own_times() -> dict:
    """state/routine-times.json, or {} (missing, torn, or under pytest: tests keep the coded defaults)."""
    if "pytest" in __import__("sys").modules:
        return {}
    try:
        from pa_paths import state_dir
        with open(os.path.join(state_dir(), TIMES_FILE), encoding="utf-8") as handle:
            found = json.load(handle)
        return found if isinstance(found, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _hm_of(value, default):
    hit = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(value or "").strip())
    return (int(hit.group(1)), int(hit.group(2))) if hit else default


_DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_OWN = own_times()
WRAP_AT = _hm_of(_OWN.get("wrap"), (22, 30))
WRAP_UNTIL_HOUR = 4             # opened after midnight: yesterday's wrap still goes until 04:00
_WEEKLY = str(_OWN.get("weekly") or "").strip().lower().split()
WEEKLY_DAY = _DAY_NAMES.index(_WEEKLY[0][:3]) if _WEEKLY and _WEEKLY[0][:3] in _DAY_NAMES else 6   # Sunday (Monday = 0)
WEEKLY_AT = _hm_of(_WEEKLY[-1] if _WEEKLY else "", (9, 0))   # 09:00 by default; catches up until 04:00 the next day
NAMES = ("quotes", "brief", "wrap", "weekly", "runout", "bedtime")
# "runout" and "bedtime": the life loops (run-out alerts, the bedtime message) that ask stopped() too


def stopped(state_dir, name):
    """The user's word stopped this one (state/routines-off.json) or every clock job (state/scheduled-off.json)."""
    return (switches.is_off("all", os.path.join(state_dir, "scheduled-off.json"))
            or switches.is_off(name, os.path.join(state_dir, "routines-off.json")))


def quote_slots(day):
    """The day's quote times (datetimes), one per window, the same every time for that day."""
    rng = random.Random(f"pa-quotes-{day.isoformat()}")
    slots = []
    for h1, m1, h2, m2 in QUOTE_WINDOWS:
        start, end = h1 * 60 + m1, h2 * 60 + m2
        minute = rng.randrange(start, end)
        slots.append(dt.datetime.combine(day, dt.time(minute // 60, minute % 60)))
    return slots


def quote_due(now, sent):
    """The slot (its "HH:MM" key) to send now, or None. `sent`: keys already sent today."""
    for slot in quote_slots(now.date()):
        key = slot.strftime("%H:%M")
        late = (now - slot).total_seconds()
        if key not in sent and 0 <= late < QUOTE_LATE_S:
            return key
    return None


def wrap_day(now):
    """The day a night wrap at `now` is about: after midnight it is still yesterday's."""
    return (now - dt.timedelta(hours=WRAP_UNTIL_HOUR)).date()


def wrap_due(now, last_day):
    at = now.hour * 60 + now.minute
    in_window = at >= WRAP_AT[0] * 60 + WRAP_AT[1] or now.hour < WRAP_UNTIL_HOUR
    return in_window and last_day != wrap_day(now).isoformat()


def week_key(now):
    """Monday 00:00-03:59 still belongs to the week that ended on Sunday."""
    year, week, _ = (now - dt.timedelta(hours=WRAP_UNTIL_HOUR)).isocalendar()
    return f"{year}-W{week:02d}"


def weekly_due(now, last_week):
    shifted = now - dt.timedelta(hours=WRAP_UNTIL_HOUR)
    after = (shifted.weekday() == WEEKLY_DAY
             and now.hour * 60 + now.minute >= WEEKLY_AT[0] * 60 + WEEKLY_AT[1]) or \
            (now.weekday() == 0 and now.hour < WRAP_UNTIL_HOUR)
    return after and last_week != week_key(now)


# ---- quotes -------------------------------------------------------------------------------------------------------
# Used when the model cannot be asked (offline, no key). All real and well attested.
FALLBACK_QUOTES = (
    "\"The best way out is always through.\" (Robert Frost)",
    "\"Whether you think you can, or you think you can't, you're right.\" (Henry Ford)",
    "\"It always seems impossible until it's done.\" (Nelson Mandela)",
    "\"You have power over your mind, not outside events. Realize this, and you will find strength.\" (Marcus Aurelius)",
    "\"The man who moves a mountain begins by carrying away small stones.\" (Confucius)",
    "\"Luck is what happens when preparation meets opportunity.\" (Seneca)",
    "\"We suffer more often in imagination than in reality.\" (Seneca)",
    "\"Well done is better than well said.\" (Benjamin Franklin)",
    "\"Simplicity is the ultimate sophistication.\" (attributed to Leonardo da Vinci)",
    "\"What we fear doing most is usually what we most need to do.\" (Tim Ferriss)",
)
QUOTES_A_DAY = len(QUOTE_WINDOWS)


def quotes_prompt(recent, today_text):
    shown = "\n".join(f"- {q}" for q in recent[-60:]) or "(none yet)"
    return (
        f"Quotes for the user, {today_text}. Write {QUOTES_A_DAY} short, encouraging messages they get on their phone "
        "at different times today. Mostly real quotes with the person's name; one or two may add a single line tying "
        "it to what the user is working on this week (read memory). Only quotes you are certain are real and "
        "correctly attributed: if unsure, write it as your own line, no name on it. Punchy, not cheesy, no hashtags "
        f"or emoji. Never repeat or rephrase these, already sent:\n{shown}\n\n"
        f"Answer with exactly a JSON list of {QUOTES_A_DAY} strings and nothing else."
    )


def parse_quotes(reply):
    """The day's quotes from the model's reply (a JSON list somewhere in it), or []."""
    text = str(reply or "")
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        items = json.loads(text[start:end + 1])
    except ValueError:
        return []
    return [" ".join(str(q).split()) for q in items if isinstance(q, str) and 8 <= len(q.strip()) <= 400]


def fallback_quotes(recent, day):
    unused = [q for q in FALLBACK_QUOTES if q not in recent] or list(FALLBACK_QUOTES)
    random.Random(f"pa-fallback-{day.isoformat()}").shuffle(unused)
    return unused[:QUOTES_A_DAY]


# ---- the night wrap and the weekly review -------------------------------------------------------------------------
WRAP_QUESTION = (
    "\nAsk the user nothing yourself: one question is added under your lines, and their yes or no updates the plan: "
    "\"{question}\""
)


def wrap_prompt(fact_lines, day_text, question=""):
    """The night wrap; `question` is the one question added under it (brief.wrap_lead)."""
    return _wrap_base(fact_lines, day_text) + (WRAP_QUESTION.format(question=question) if question else "")


def _wrap_base(fact_lines, day_text):
    facts = "\n".join(fact_lines) or "(no background tasks today)"
    return (
        f"Night wrap for the user, {day_text}, sent to their phone. Facts the agent logged today:\n{facts}\n\n"
        "Also look at what actually happened today: today's journal in memory and the conversation you had with the "
        "user today if you have it. Cover what got done today, what moved and what didn't, and what still waits on "
        "them; the Next line is the ONE first move for tomorrow morning. "
        + REPORT_SHAPE.format(lines=REPORT_BULLETS) + " No pep talk. If you could not check something, leave it out. "
        "Save anything new worth remembering to memory (one dated line)."
    )


# The weekly review's shape: two short sections, at most 4 bullets each.
WEEKLY_SHAPE = (
    "Answer for a phone screen in two short sections and nothing else: \"This week:\" and \"Next week:\", each a "
    "title line with at most 4 lines under it that start with \"• \", one fact each (names and numbers, under 110 "
    "characters); then a last line \"Next: <the one thing for the user to do>\". No greeting, headings, bold or "
    "paragraphs; the title line is added for you."
)
WEEKLY_BULLETS, WEEKLY_SECTIONS = 4, 2


def weekly_prompt(week_text, life=None):
    """The weekly review; with `life` (life_week) it names the user's wins of the week."""
    return _weekly_base(week_text) + (WEEKLY_WINS.format(lines="\n".join(f"- {line}" for line in life)) if life else "")


def _weekly_base(week_text):
    return (
        f"Weekly review for the user, week {week_text}, sent to their phone. Read this week's journal and what you "
        "know from memory about what the user is working on, and the background tasks that ran this week. Then "
        "answer: under \"This week:\" what got done and what didn't (named), under \"Next week:\" 3 concrete "
        "moves, most important first. " + WEEKLY_SHAPE + " Do not start, send or change anything."
    )


# ---- wins and ideas: only while the user has turned them on ---------------------------------------------------------
# The goal line and the ideas are added under the model's words (the `tail`), exact: the review's 4 bullets a section
# would cut them, and a number restated by a model can come out wrong.
WEEKLY_WINS = (
    "\n\nThe user's wins this week, from the records (exact):\n{lines}\n"
    "Give them one bullet under \"This week:\": how many, and the best one by name. The goal line and the user's "
    "ideas are added under your answer: do not repeat them."
)


def life_week(now):
    """(the week's wins for the prompt, the tail added under the review: the goal line and up to 5 ideas, the
    ideas' texts for life_mark). ([], "", []) while both are off. Never raises; marks nothing (life_mark does, once
    it was told). Sent Monday 00:00-03:59 it is still about the week that ended Sunday (like week_key)."""
    lines, tail, shown = [], [], []
    day = (now - dt.timedelta(hours=WRAP_UNTIL_HOUR)).timestamp()
    try:
        from personal_agent import ideas, wins
        found = wins.weekly_lines(day)
        if found:
            tail.append(found[0])
            lines = found[1:]
        from personal_agent import life_settings
        picked = ideas.review_pick() if life_settings.enabled("ideas") else []
        if picked:
            tail += ["Ideas waiting:"] + [f"• {ideas.review_line(idea)}" for idea in picked]
            shown = [idea["text"] for idea in picked]
    except Exception:  # noqa: BLE001 - the review goes out without them rather than not at all
        return [], "", []
    return lines, "\n".join(tail), shown


def life_mark(now, shown):
    """The ideas the review showed the user (`shown`, from life_week) are marked shown, so next week's leads with
    others. Exactly those: picking again after the model's turn could mark an idea kept meanwhile."""
    try:
        from personal_agent import ideas, life_settings
        if life_settings.enabled("ideas"):
            ideas.mark_shown(shown, now.timestamp())
    except Exception:  # noqa: BLE001
        pass


def sync_wins(tasks):
    """New wins filed from the finished background tasks (`tasks`: a function that lists them, read only while wins
    are on). -> the lines added. Never raises."""
    try:
        from personal_agent import life_settings, wins
        if not life_settings.enabled("wins"):
            return []
        return wins.sync(_listed(tasks))
    except Exception:  # noqa: BLE001 - a routine never fails on bookkeeping
        return []


def _listed(read):
    """A store's list, or [] when it cannot be read."""
    try:
        return list(read() or [])
    except Exception:  # noqa: BLE001
        return []


# ---- agent jobs: a scheduled turn with the agent's tools that reports only news ------------------------------------
# One engine, one prompt each. Days: Monday = 0. `away`: a job that drives the screen waits (up to AWAY_WAIT_S) for the
# user to step away from the computer, then runs anyway. `stale_s`: a slot missed by more than this (app closed) is
# skipped.
AWAY_WAIT_S = 2 * 3600
EVERYDAY = tuple(range(7))
AGENT_JOBS = {
    "learn": {"at": ((6, 30),), "days": EVERYDAY, "away": False, "stale_s": 8 * 3600, "label": "🧠 I learned:"},
    "memory": {"at": ((10, 0),), "days": (6,), "away": False, "stale_s": 12 * 3600, "label": "🧹 Memory:"},
}
NAMES = NAMES + tuple(AGENT_JOBS)
NOTHING_REPLY = "NOTHING"
JOB_LOG = "jobs-run.jsonl"      # one row per job run: {"job", "slot", "at", "found", "failed"}
MISSED_LOG = "jobs-missed.jsonl"   # one row per slot that went by: {"job", "slot", "why", "late"}


def agent_job_due(name, now, done, present=False):
    """The slot key ("YYYY-MM-DD HH:MM") of `name` to run now, or None. `done`: slot keys already run (or skipped).
    `present`: the user is at the computer (an `away` job waits a while for them to step away)."""
    job = AGENT_JOBS[name]
    for back in (0, 1):                                  # yesterday's late slot, run after midnight
        day = (now - dt.timedelta(days=back)).date()
        if day.weekday() not in job["days"]:
            continue
        for hour, minute in job["at"]:
            slot = dt.datetime.combine(day, dt.time(hour, minute))
            key = slot.strftime("%Y-%m-%d %H:%M")
            late = (now - slot).total_seconds()
            if key in done or late < 0 or late > job["stale_s"]:
                continue
            if job["away"] and present and late < AWAY_WAIT_S:
                continue                                  # the user is at the computer: wait a while
            return key
    return None


def missed(name, now, done):
    """Slot keys too old to run: marked done so they are never tried (the app was closed through them)."""
    job, out = AGENT_JOBS[name], []
    for back in (0, 1, 2):
        day = (now - dt.timedelta(days=back)).date()
        if day.weekday() not in job["days"]:
            continue
        for hour, minute in job["at"]:
            slot = dt.datetime.combine(day, dt.time(hour, minute))
            key = slot.strftime("%Y-%m-%d %H:%M")
            if key not in done and (now - slot).total_seconds() > job["stale_s"]:
                out.append(key)
    return out


# A slot missed by more than stale_s (a long task, the computer asleep, the app closed) is not dropped without a word:
# each missed slot is logged with why, and the newest one of each job runs once, late, unless a later slot of the same
# job has started (that run covers it) or it is older than CATCHUP_MAX_S. An `away` job never runs late into the
# user's working hours while they are at the computer.
CATCHUP_ON = True   # run the newest missed slot once, late; False = drop missed slots
CATCHUP_MAX_S = 12 * 3600
CATCHUP_AWAY_UNTIL = (15, 30)
# A stale slot of a job the user had stopped is marked done and logged with one of these (never caught up), so a
# Resume does not turn the pause into "missed" slots: the core writes them, the Routines view skips them.
PAUSED_MISS_WHY = "paused"
ALL_OFF_MISS_WHY = "every clock job was off"
STOPPED_MISS_WHYS = (PAUSED_MISS_WHY, ALL_OFF_MISS_WHY)


def slot_keys(name, now, days=3):
    """Every slot key of `name` on the last `days` days (today first), whether run or not."""
    job, out = AGENT_JOBS[name], []
    for back in range(days):
        day = (now - dt.timedelta(days=back)).date()
        if day.weekday() in job["days"]:
            out += [dt.datetime.combine(day, dt.time(h, m)).strftime("%Y-%m-%d %H:%M") for h, m in job["at"]]
    return out


def catch_up(name, now, done, old, present=False):
    """(the slot key to run once, late, or "", {key: why it is not run}) for job `name`. `old`: the stale keys
    missed() just found; `done`: the job's keys already run or skipped. With CATCHUP_ON off nothing runs late, but
    every slot still says why."""
    job, why = AGENT_JOBS[name], {}
    if not old:
        return "", why
    if not CATCHUP_ON:
        return "", {key: "catch-up is off" for key in old}
    newest = max(old)
    for key in old:
        if key != newest:
            why[key] = "a later slot of the same job covers it"
    started = now.strftime("%Y-%m-%d %H:%M")
    if any(newest < key <= started for key in slot_keys(name, now)) or any(key > newest for key in done):
        why[newest] = "a later slot of the same job ran or is due"
        return "", why
    if (now - dt.datetime.strptime(newest, "%Y-%m-%d %H:%M")).total_seconds() > CATCHUP_MAX_S:
        why[newest] = f"older than {CATCHUP_MAX_S // 3600} h"
        return "", why
    if job["away"] and present and (now.hour, now.minute) >= CATCHUP_AWAY_UNTIL:
        why[newest] = "it needs the screen, and the user is at the computer in working hours"
        return "", why
    return newest, why


RUN_NOW = "jobs-now.json"


def take_run_now(state_dir):
    """The next agent job asked for now (state/jobs-now.json: ["learn", "memory"]), taken off the list; "" when
    none. A job's clock slot can pass with the app closed or the job broken; this runs it on request, one at a time,
    in order."""
    path = os.path.join(state_dir, RUN_NOW)
    try:
        with open(path, encoding="utf-8") as handle:
            wanted = [str(n) for n in (json.load(handle) or [])]
    except (OSError, ValueError, TypeError):
        return ""
    name = next((n for n in wanted if n in AGENT_JOBS), "")
    rest = wanted[wanted.index(name) + 1:] if name else []
    rest = [n for n in rest if n in AGENT_JOBS]
    if rest:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(rest, handle)
        os.replace(tmp, path)
    else:
        try:
            os.remove(path)
        except OSError:
            pass
    return name


def report_text(reply, bullets=None):
    """What to tell the user from a job's answer, in the report shape (shape_report), or "" for NOTHING."""
    text = str(reply or "").strip()
    first = text.split("\n", 1)[0].strip().upper().rstrip(".")
    # the whole answer, in any phrasing ("Done. That memory entry already existed, so no duplicate.")
    if not text or first in (NOTHING_REPLY, "NOTHING NEW") or phone_policy.is_empty(text):
        return ""
    return shape_report(text, bullets or REPORT_BULLETS)


# ---- one shape for every report on the phone ------------------------------------------------------------------------
# Job replies tend to come back as long paragraphs with **bold** labels, numbered lists and a "Shall I ...?" at the end.
# Every report is "<emoji> <Job> · <HH:MM>", then 2-5 "• " bullets (one fact each, at most 110 characters), then at
# most one "Next: ..." line. The prompts ask for it (REPORT_SHAPE); shape_report holds it whatever the model wrote.
REPORT_BULLETS, REPORT_BULLET_CHARS, REPORT_NEXT_CHARS = 5, 110, 160
REPORT_SHAPE = (
    "Answer for a phone screen in this shape and nothing else: up to {lines} lines that start with \"• \", one fact "
    "each (names and numbers, under 110 characters), most important first; then, if there is one, a last line "
    "\"Next: <the one thing for the user to do>\". No greeting, headings, bold or paragraphs; the title line is added "
    "for you."
)
_FENCE = re.compile(r"^\s*```")
_NEXT = re.compile(r"^\s*(?:[-•*]\s*|\d+[.)]\s*)?\**\s*(?:Next|First move|Do first|First thing(?: when you sit down)?)"
                   r"\s*\**\s*:\s*\**\s*(?P<rest>\S.*)$", re.I)
_MARKS = re.compile(r"\*\*|(?<![\w/.])__|__(?![\w.])|`")
_LIST_MARK = re.compile(r"^\s*(?:[-•*]|\d+[.)])\s+")
_HEADING_MARK = re.compile(r"^\s*#{1,6}\s*")
_SECTION = re.compile(r"^[^.!?]{2,40}:$")
_REPORT_GREETING = re.compile(
    r"^(?:(?:good\s+)?(?:morning|afternoon|evening|night)|up late|hey|hi|hello|right)(?:,?\s+(?:again|there))?"
    r"\s*[.!]+\s*", re.I)
_REPORT_OFFER = re.compile(r"^(?:So,?\s+)?(?:Shall I|Should I|Want me to|Do you want me to|Would you like me to)\b[^?]*\?$",
                           re.I)
_REPORT_SENTENCES = re.compile(r"(?<=[.!?])\s+(?=[\"“(]?[A-Z0-9£$#@])")


def report_head(label, now=None):
    """The title line of a report: the job's label without its colon, and the time ("📡 Radar · 09:04")."""
    return f"{str(label or '').strip().rstrip(':').strip()} · {(now or dt.datetime.now()).strftime('%H:%M')}"


def _bullet(sentence):
    """One fact as a bullet's words: at most REPORT_BULLET_CHARS, cut where a clause or word ends, no full stop."""
    text = phone_policy.cut(" ".join(sentence.split()), REPORT_BULLET_CHARS)
    return text[:-1] if text.endswith(".") and not text.endswith("..") else text


def _pick(units, room):
    """Up to `room` sentences from `units` (one list per line): each line's first sentence before any line's second,
    then in reading order."""
    ranked = sorted((r, u, s) for u, unit in enumerate(units) for r, s in enumerate(unit))[:room]
    return [s for _r, _u, s in sorted(ranked, key=lambda p: (p[1], p[0]))]


def shape_report(text, max_bullets=REPORT_BULLETS, sections=1):
    """A scheduled report in its phone shape: "• " bullets, one fact each (at most `max_bullets` per section), then
    any code block (a draft) whole, then one "Next: ..." line. Markdown, greetings and a closing
    "Shall I ...?" go; an overlong line becomes bullets at its sentence ends. With `sections` > 1 (the weekly review),
    up to that many short sections, each under its own "Title:" line."""
    keep, nxt = [], ""
    parts = [["", []]]                 # [title, units]; a unit is one line's sentences
    lead, fenced = "", False
    for raw in str(text or "").split("\n"):
        if _FENCE.match(raw) or fenced:
            keep.append(raw)
            fenced = fenced != bool(_FENCE.match(raw))
            continue
        found = _NEXT.match(raw)
        if found and not nxt:
            nxt = "Next: " + phone_policy.cut(_MARKS.sub("", found.group("rest")).strip(), REPORT_NEXT_CHARS)
            continue
        heading = bool(_HEADING_MARK.match(raw) and raw.strip().startswith("#"))
        line = " ".join(_MARKS.sub("", _LIST_MARK.sub("", _HEADING_MARK.sub("", raw))).split())
        if not line:
            continue
        if heading or (_SECTION.match(line) and not _LIST_MARK.match(raw)):
            title = line.rstrip(":") + ":"
            if sections > 1 and not parts[-1][0] and not parts[-1][1]:
                parts[-1][0] = title
            elif sections > 1 and len(parts) < sections:
                parts.append([title, []])
            else:
                lead = title                   # one section: "Last 7 days:" leads the line under it
            continue
        if lead:
            line, lead = f"{lead} {line}", ""
        if not any(units for _title, units in parts):
            line = _REPORT_GREETING.sub("", line, count=1).strip() or line
        units = parts[-1][1]
        sentences = [s.strip() for s in _REPORT_SENTENCES.split(line) if s.strip()]
        sentences = [s for s in sentences if not _REPORT_OFFER.match(s)]
        if sentences:
            units.append(sentences)
    out = []
    for title, units in parts:
        picked = _pick(units, max_bullets)
        if picked:
            out += ([title] if title else []) + ["• " + _bullet(s) for s in picked]
    out += keep + ([nxt] if nxt else [])
    return "\n".join(out)


# A failure a job found would otherwise go only into the digest, hours late. The job marks such a line itself; that
# line goes to the user at once and the rest waits for the digest.
ALERT_RULE = ("If something broke that hurts the user, their money, or work they are waiting on, and they were not "
              "told yet, start that bullet with ⚠️ (at most two); those lines reach the user at once. Never mark news, "
              "ideas or drafts.")
_ALERT = re.compile(r"^\s*(?:[•\-*]\s*)?(\u26a0\ufe0f?.*\S)\s*$")


def alert_lines(text):
    """(the job's first two ⚠️ bullets, the report without them). A third mark stays in the report, in order; so does a
    ⚠️ line inside a ``` block (a draft's own text, not an alert)."""
    alerts, rest = [], []
    fenced = False
    for line in str(text or "").split("\n"):
        if _FENCE.match(line):
            fenced = not fenced
            rest.append(line)
            continue
        found = None if fenced else _ALERT.match(line)
        if found and len(alerts) < 2:
            alerts.append(found.group(1))
        else:
            rest.append(line)
    return alerts, "\n".join(rest).strip()


_COMMON = (
    "This is a scheduled job; the user is not watching and reads your answer later on their phone. Never post, send, "
    "publish, reply, like, follow or delete anything yourself: anything meant for someone else is a draft in your "
    "answer. Read memory first. Save what you learn as one dated line each (the memory tool). End with your answer, "
    "names and numbers exact. " + REPORT_SHAPE + " A draft goes whole in a ``` block above the Next line. If there "
    "is nothing the user should hear, answer exactly NOTHING. " + ALERT_RULE
)

JOB_PROMPTS = {
    "learn": (
        "Nightly self-review. Read {state_dir}/nightly.json (report.friction: the moments the user corrected you or "
        "repeated themselves, with what you had said), today's and yesterday's conversations if you can see them, and "
        "the lessons in memory. For each friction moment: name the real cause in one line (misheard, ignored the "
        "user's words, didn't check, too slow, asked instead of doing, wrong tool...). If behaviour fixes it, save a "
        "lesson under 'do it this way' (one line, concrete: 'When X, do Y'), unless an equal lesson exists. A lesson "
        "needs its cause shown in the records (the user's words, a printed error, what happened); a guess at why "
        "something failed is not a lesson. If a tool misbehaved, or the cause is only a guess, or only code fixes "
        "it, append a dated entry to {state_dir}/fix-requests.md: what happened (the user's exact words), the cause, "
        "and the fix you would want. Answer with what you learned (at most 3 lines) and how many fix requests you "
        "wrote; NOTHING if there was no friction."
    ),
    "memory": (
        "Memory tidy, weekly. Find memory lines that a newer line contradicts or that only describe a past state ('not "
        "sent yet', a plan for a date gone by). Your own stale status lines: retire them (the memory tool). A decision "
        "the user made: never retire it; list it with the newer line that contradicts it for the user to confirm. "
        "Answer: what you retired, and what waits for the user's yes."
    ),
}
JOB_LINES = {"learn": 3, "memory": 5}


def job_prompt(name, state_dir, now):
    """One job's prompt: its body, the common rules, and the time."""
    body = JOB_PROMPTS[name].format(state_dir=state_dir, day=now.strftime("%Y-%m-%d"))
    parts = [body, _COMMON.format(lines=JOB_LINES[name])]
    return "\n\n".join(parts) + f"\n\nNow: {now.strftime('%A %d %B %Y, %H:%M')}."


# ---- the Routines view and the morning line --------------------------------------------------------------------------
# One place that says, for every routine and agent job, when it last ran, what it found, when it runs next, whether it
# missed or is failing and why, and a pause switch. Built only from the files the loops already write: jobs-run.jsonl
# (every job run, with its slot), jobs-missed.jsonl (why a slot went by), routines.json, brief.json,
# routines-off.json and scheduled-off.json. Nothing here runs a job. Row: {name, kind, label, every, last_run, found,
# news, next_run, state, why, can_pause, paused}; (kind, name) is the key.
TIMED = ("brief", "quotes", "wrap", "weekly")
PAUSABLE = NAMES                  # every name whose loop asks stopped()
QUOTES_LOG = "quotes-sent.jsonl"
VIEW_LABELS = {"brief": "Morning brief", "quotes": "Quotes", "wrap": "Night wrap", "weekly": "Weekly review",
               "runout": "Run-out alerts", "bedtime": "Bedtime", "learn": "Learn from the day",
               "memory": "Memory tidy"}
ALL_OFF_WHY = "every clock job is off"
OLD_PAUSE_WHY = "paused with no reason recorded"
NO_RUN_WHY = "no run was recorded"
PAUSE_WHY = "paused in the app"
UNREAD_WHY = "its record could not be read"
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _hm(hour, minute):
    return f"{hour:02d}:{minute:02d}"


def _epoch(moment):
    return int(moment.timestamp()) if moment else 0


def _view_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            found = json.load(handle)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _iso_day(text):
    try:
        return dt.date.fromisoformat(str(text or "")[:10])
    except ValueError:
        return None


def _words(text, limit=300):
    return " ".join(str(text or "").split())[:limit]


def _view_label(name, fallback=""):
    return VIEW_LABELS.get(name) or str(fallback or name).rstrip(":").strip()


def _new_row(name, kind, label, every, can_pause):
    return {"name": name, "kind": kind, "label": label, "every": every, "last_run": 0, "found": "", "news": False,
            "next_run": 0, "state": "ok", "why": "", "can_pause": can_pause, "paused": False}


def next_slot(name, now):
    """When agent job `name` runs next by its clock (epoch seconds); 0 for a name that is not an agent job."""
    job = AGENT_JOBS.get(name)
    if not job:
        return 0
    for ahead in range(8):
        day = now.date() + dt.timedelta(days=ahead)
        if day.weekday() not in job["days"]:
            continue
        for hour, minute in sorted(job["at"]):
            slot = dt.datetime.combine(day, dt.time(hour, minute))
            if slot > now:
                return _epoch(slot)
    return 0


def _every(job):
    when = " and ".join(_hm(h, m) for h, m in sorted(job["at"]))
    days = "daily" if tuple(job["days"]) == EVERYDAY else ", ".join(_DAYS[d] for d in job["days"])
    return f"{days} {when}"


def _slot_dt(key):
    return dt.datetime.strptime(key[:16], "%Y-%m-%d %H:%M")


def _covers(row, key, slot, job):
    """Did this run row run that slot: its own slot key, or (a row with no slot) a run near it."""
    if "slot" in row:
        return str(row.get("slot") or "")[:16] == key
    ran = float(row.get("at") or 0)
    return slot.timestamp() <= ran <= slot.timestamp() + job["stale_s"]


def _stopped_slot(name, key, misses):
    """That slot went by while the job was stopped: its last missed row says "paused" or every clock job off."""
    found = [m for m in misses if m.get("job") == name and str(m.get("slot") or "")[:16] == key]
    return bool(found) and str(found[-1].get("why") or "") in STOPPED_MISS_WHYS


def _missed_slots(name, job, runs, now, misses=()):
    """The job's slots of the last 24 h that went stale with no run. A slot that went by while the job was paused
    (or every clock job off) is not missed (`misses`: the missed log)."""
    out = []
    for key in slot_keys(name, now, days=2):
        slot = _slot_dt(key)
        late = (now - slot).total_seconds()
        if late <= job["stale_s"] or late >= 86400:
            continue
        if not any(_covers(row, key, slot, job) for row in runs) and not _stopped_slot(name, key, misses):
            out.append(key)
    return out


def _miss_cause(name, key, misses):
    """Why that slot went by, in plain words: the missed log's reason (or "no run was recorded")."""
    found = [m for m in misses if m.get("job") == name and str(m.get("slot") or "")[:16] == key]
    why = (_words(found[-1].get("why"), 160) or NO_RUN_WHY) if found else NO_RUN_WHY
    if found and found[-1].get("late"):
        why += "; runs late once"
    return why


def _missed_why(name, key, misses, now):
    why = _miss_cause(name, key, misses)
    when = key[11:16] if key[:10] == now.date().isoformat() else f"yesterday's {key[11:16]}"
    return f"missed {when}: {why}"


def _is_news(found):
    text = str(found or "").strip().lower()
    return bool(text) and not text.startswith("nothing")


def _job_row(name, job, runs, misses, now):
    row = _new_row(name, "job", _view_label(name, job.get("label")), _every(job), True)
    mine = sorted((r for r in runs if r.get("job") == name), key=lambda r: float(r.get("at") or 0))
    last = mine[-1] if mine else {}
    row["last_run"] = int(float(last.get("at") or 0))
    row["found"] = _words(last.get("found")) if "found" in last else ""
    row["news"] = _is_news(row["found"])
    row["next_run"] = next_slot(name, now)
    missed = _missed_slots(name, job, mine, now, misses)
    if missed:
        newest = max(missed)
        row["why"] = _missed_why(name, newest, misses, now)
        if _epoch(_slot_dt(newest)) > row["last_run"]:
            row["state"] = "missed"
    if row["state"] != "missed" and last.get("failed"):
        row["state"], row["why"] = "failing", _words(last["failed"], 200)
    if row["state"] == "ok" and not row["last_run"]:
        row["state"] = "never"
    return row


def _brief_row(state_dir, now, _state):
    import brief
    hour, minute = brief.at()
    row = _new_row("brief", "timed", _view_label("brief"), f"daily {_hm(hour, minute)}", True)
    last = _iso_day(_view_json(os.path.join(state_dir, "brief.json")).get("last"))
    if last:                                   # brief.json keeps the date only: its due time stands for the hour
        row["last_run"] = _epoch(dt.datetime.combine(last, dt.time(hour, minute)))
    due = dt.datetime.combine(now.date(), dt.time(hour, minute))
    late_h, late_m = max((brief.LATEST_HOUR, 0), (hour + brief.LATE_WINDOW_H, minute))   # brief.due's cut-off
    latest = dt.datetime.combine(now.date(), dt.time(min(late_h, 23), late_m))
    sent = bool(last) and last >= now.date()   # a later day's date (asked of a past day): never a false miss
    row["next_run"] = _epoch(due if not sent and now < latest else due + dt.timedelta(days=1))
    if not brief.enabled():
        row["state"], row["why"] = "off", "the brief is turned off (PA_BRIEF=0)"
    elif not sent and now >= latest:
        row["state"], row["why"] = "missed", f"no brief went out by {_hm(min(late_h, 23), late_m)} today"
    elif not row["last_run"]:
        row["state"] = "never"
    return row


def _quotes_row(state_dir, now, state):
    first, last = QUOTE_WINDOWS[0], QUOTE_WINDOWS[-1]
    every = f"{QUOTES_A_DAY} a day, {_hm(first[0], first[1])} to {_hm(last[2], last[3])}"
    row = _new_row("quotes", "timed", _view_label("quotes"), every, True)
    today = now.date()
    day = str(state.get("quotes_day") or "")
    sent = set(state.get("quotes_sent") or []) if day == today.isoformat() else set()
    later = day > today.isoformat()          # a later day's record (asked of a past day): that day's sends are unknown
    slots = quote_slots(today)
    went = [s for s in slots if s.strftime("%H:%M") in sent]
    logged = [float(r.get("at") or 0) for r in jsonl_tail(os.path.join(state_dir, QUOTES_LOG), 20)]
    row["last_run"] = max([_epoch(max(went)) if went else 0] + [int(at) for at in logged if at <= now.timestamp()])
    row["found"] = f"{len(went)} of {QUOTES_A_DAY} sent today"
    upcoming = [s for s in slots if s > now and s.strftime("%H:%M") not in sent]
    row["next_run"] = _epoch(upcoming[0] if upcoming else quote_slots(today + dt.timedelta(days=1))[0])
    lost = [s for s in slots if not later and s.strftime("%H:%M") not in sent
            and (now - s).total_seconds() >= QUOTE_LATE_S]
    if lost:
        row["why"] = f"the {max(lost).strftime('%H:%M')} quote did not go out"
        if _epoch(max(lost)) > row["last_run"]:
            row["state"] = "missed"
    elif not row["last_run"]:
        row["state"] = "never"
    return row


def _wrap_row(_state_dir, now, state):
    row = _new_row("wrap", "timed", _view_label("wrap"), f"daily {_hm(*WRAP_AT)}", True)
    last = _iso_day(state.get("wrap_day"))
    current = wrap_day(now)                   # its window never ended yet; the day before's has
    if last:
        row["last_run"] = _epoch(dt.datetime.combine(last, dt.time(*WRAP_AT)))
    nxt = current + dt.timedelta(days=1) if last == current else current
    row["next_run"] = _epoch(dt.datetime.combine(nxt, dt.time(*WRAP_AT)))
    closed = current - dt.timedelta(days=1)
    if not last:
        row["state"] = "never"
    elif last < closed:
        row["state"], row["why"] = "missed", f"no night wrap went out for {_DAYS[closed.weekday()]} {closed.day}"
    return row


def _sunday(key):
    try:
        year, week = str(key).split("-W")
        return dt.date.fromisocalendar(int(year), int(week), 7)
    except (ValueError, TypeError):
        return None


def _weekly_row(_state_dir, now, state):
    row = _new_row("weekly", "timed", _view_label("weekly"), f"{_DAYS[WEEKLY_DAY]} {_hm(*WEEKLY_AT)}", True)
    key = str(state.get("weekly") or "")
    last = _sunday(key)
    if last:
        row["last_run"] = _epoch(dt.datetime.combine(last, dt.time(*WEEKLY_AT)))
    current = week_key(now)
    sunday = _sunday(current) + dt.timedelta(days=7 if key == current else 0)
    row["next_run"] = _epoch(dt.datetime.combine(sunday, dt.time(*WEEKLY_AT)))
    before = week_key(now - dt.timedelta(days=7))
    if not last:
        row["state"] = "never"
    elif key < before:
        row["state"], row["why"] = "missed", "last week's review did not go out"
    return row


def _life_on(feature):
    """Whether the user's life feature is on (personal_agent.life_settings); off when it cannot be read."""
    try:
        from personal_agent import life_settings
        return bool(life_settings.enabled(feature))
    except Exception:  # noqa: BLE001 - the view never breaks on a torn settings file
        return False


def _life_rows():
    """The Routines rows of the life loops the user can pause, right after the timed ones, and only while the feature
    behind each is on: run-out alerts (runout), bedtime (sleep)."""
    rows = []
    if _life_on("runout"):
        rows.append(_new_row("runout", "timed", _view_label("runout"), "every 30 min", True))
    if _life_on("sleep"):
        rows.append(_new_row("bedtime", "timed", _view_label("bedtime"), _bedtime_every(), True))
    return rows


def _bedtime_every():
    """ "daily HH:MM" at the user's set bedtime, else "at bedtime"."""
    try:
        from personal_agent import life_settings
        text = str(life_settings.get("sleep", "bedtime") or "")
        hour, minute = (int(part) for part in text.split(":"))
        return f"daily {_hm(hour, minute)}"
    except Exception:  # noqa: BLE001 - none set, or not a clock time
        return "at bedtime"


_TIMED_ROWS = {"brief": _brief_row, "quotes": _quotes_row, "wrap": _wrap_row, "weekly": _weekly_row}


def _guarded(build, name, kind, *args):
    """One row; a record that cannot be read gives the bare row with why, never a broken view."""
    try:
        return build(*args)
    except Exception:  # noqa: BLE001 - one torn file must not hide every other row
        row = _new_row(name, kind, _view_label(name), "", True)
        row["why"] = UNREAD_WHY
        return row


def _switched(row, off_all, paused):
    """The user's switches over the row: a pause names its reason; "every clock job is off" wins over everything."""
    if row["name"] in paused:
        why = str(paused[row["name"]].get("why") or "")
        row["paused"] = True
        row["state"], row["why"] = "paused", OLD_PAUSE_WHY if why == switches.NO_REASON else _words(why, 200)
    if off_all:
        row["state"], row["why"], row["can_pause"] = "off", ALL_OFF_WHY, False
    return row


def status_rows(state_dir, now):
    """Every routine's row for the Routines view: timed (brief, quotes, wrap, weekly), the life loops that are on, then
    the agent jobs in AGENT_JOBS order. `now`: a local datetime."""
    off_all = switches.is_off("all", os.path.join(state_dir, "scheduled-off.json"))
    paused = switches.load(os.path.join(state_dir, "routines-off.json"))
    state = _view_json(os.path.join(state_dir, "routines.json"))
    runs = jsonl_tail(os.path.join(state_dir, JOB_LOG), 3000)
    misses = jsonl_tail(os.path.join(state_dir, MISSED_LOG), 3000)
    rows = [_guarded(_TIMED_ROWS[name], name, "timed", state_dir, now, state) for name in TIMED]
    rows += _life_rows()
    rows += [_guarded(_job_row, name, "job", name, job, runs, misses, now) for name, job in AGENT_JOBS.items()]
    return [_switched(row, off_all, paused) for row in rows]


def pause(state_dir, name, on):
    """Pause (`on`) or resume one routine by the user's word in the app: their switch in routines-off.json, with a
    reason. -> what to tell them. ValueError for no such routine."""
    name = str(name or "").strip()
    if name not in PAUSABLE:
        raise ValueError(f"There's no routine called {name!r}.")
    path = os.path.join(state_dir, "routines-off.json")
    label = _view_label(name)
    if on:
        switches.off(name, "user", PAUSE_WHY, path)
        return f"Paused {label}."
    switches.on(name, path)
    still = switches.is_off("all", os.path.join(state_dir, "scheduled-off.json"))
    return f"{label} runs again." + (" Every clock job is still off, though." if still else "")


# ---- the morning line: yesterday's routines --------------------------------------------------------------------------
YESTERDAY_HEAD = "🔁 Yesterday's routines"
FIND_CLIP = 90
LIST_SHOWN = 4
GROUPS_SHOWN = 2


def _clip(text, limit):
    text = _words(text, 1000)
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _shown_list(items, sep=", "):
    shown = items[:LIST_SHOWN]
    return sep.join(shown) + (f" and {len(items) - LIST_SHOWN} more" if len(items) > LIST_SHOWN else "")


def _at(row):
    """A run row's time; a torn one reads as 0 (that row costs itself, not the line)."""
    try:
        return float(row.get("at") or 0)
    except (TypeError, ValueError):
        return 0.0


def _missed_yesterday(rows, state_dir, now):
    """Yesterday's misses: the timed routines whose occurrence went by (_timed_missed_yesterday), then the agent
    jobs' slots that went by with no run: the same rule as the view (_missed_slots), asked at `now` and at the start
    of today so the whole day is seen (a slot is only judged for 24 h). A job the user paused, or every clock job off,
    is not a miss. Items with one reason share it: `Learn from the day 06:30, Memory tidy 10:00 (no run was
    recorded)`; at most GROUPS_SHOWN reasons are told, the rest as a count."""
    day = (now.date() - dt.timedelta(days=1)).isoformat()
    midnight = dt.datetime.combine(now.date(), dt.time())
    runs = jsonl_tail(os.path.join(state_dir, JOB_LOG), 3000)
    misses = jsonl_tail(os.path.join(state_dir, MISSED_LOG), 3000)
    held = {row["name"] for row in rows if row["kind"] == "job" and row["state"] in ("paused", "off")}
    found = []
    for name, job in AGENT_JOBS.items() if runs else ():     # no run logged at all (a fresh install): nothing to judge
        if name in held:
            continue
        try:
            mine = [r for r in runs if r.get("job") == name]
            keys = sorted({k for at in (now, midnight) for k in _missed_slots(name, job, mine, at, misses)
                           if k[:10] == day})
            found += [(k, name, _miss_cause(name, k, misses)) for k in keys]
        except Exception:  # noqa: BLE001 - one job's torn rows must not hide the others
            continue
    groups = {}
    for label, why in _timed_missed_yesterday(state_dir, now):     # the day's routines first, then the agent jobs
        groups.setdefault(why or NO_RUN_WHY, []).append(label)
    for key, name, why in sorted(found):
        groups.setdefault(why, []).append(f"{_view_label(name)} {key[11:16]}")
    told = [f"{_shown_list(items)} ({why})" for why, items in list(groups.items())[:GROUPS_SHOWN]]
    rest = sum(len(items) for items in list(groups.values())[GROUPS_SHOWN:])
    return told + ([f"and {rest} more"] if rest else [])


# When each timed routine's occurrence of yesterday is judged, by its own row (no second rule): the brief and the
# quotes close the same day, so their rows are asked at the end of yesterday (the brief builds this line before it
# stamps today's brief); the wrap (until 04:00) and the weekly review (catching up until 04:00 the day after) close
# the next morning, so theirs are asked now, the review only on the day after it.
TIMED_JUDGED = (("brief", "end"), ("quotes", "end"), ("wrap", "now"), ("weekly", "monday"))


def _timed_missed_yesterday(state_dir, now):
    """[(label, why)] of the timed routines whose occurrence of the day before `now` went by: each row's own missed
    state, asked when that occurrence closed. A routine with no run on record at all (a fresh install) is not news;
    a paused or off one is not a miss."""
    end = dt.datetime.combine(now.date(), dt.time()) - dt.timedelta(seconds=1)
    off_all = switches.is_off("all", os.path.join(state_dir, "scheduled-off.json"))
    paused = switches.load(os.path.join(state_dir, "routines-off.json"))
    state = _view_json(os.path.join(state_dir, "routines.json"))
    out = []
    for name, when in TIMED_JUDGED:
        if when == "monday" and end.weekday() != WEEKLY_DAY:
            continue
        moment = end if when == "end" else now
        row = _switched(_guarded(_TIMED_ROWS[name], name, "timed", state_dir, moment, state), off_all, paused)
        if row["state"] == "missed" and row["last_run"]:
            why = re.sub(r"\s+today$", "", row["why"])     # asked of yesterday: its "today" is yesterday
            out.append((row["label"], why))
    return out


def _finds_yesterday(state_dir, now):
    """Yesterday's agent-job finds, newest first: (job, what it found). "Nothing ..." is not a find."""
    day = now.date() - dt.timedelta(days=1)
    seen, out = set(), []
    for row in sorted(jsonl_tail(os.path.join(state_dir, JOB_LOG), 3000), key=lambda r: -_at(r)):
        name, at = row.get("job"), _at(row)
        if name in seen or name not in AGENT_JOBS or "found" not in row or not at:
            continue
        try:
            yesterday = dt.datetime.fromtimestamp(at).date() == day
        except (OverflowError, OSError, ValueError):
            continue
        if yesterday and _is_news(row["found"]):
            seen.add(name)
            out.append((name, _words(row["found"], 1000)))
    return out


def yesterday_block(state_dir, now):
    """The morning brief's routines line for the local day before `now`, or "" when nothing failed and nothing was
    found: `Missed` (routines and slots that went by), `Failing` (what fails now, with its reason) and one find, with
    a count of the rest. It goes above the model's own lines, word for word. Built before the brief stamps today's
    brief, so the brief's own row still says whether yesterday's went out."""
    rows = status_rows(state_dir, now)
    start = _epoch(dt.datetime.combine(now.date() - dt.timedelta(days=1), dt.time()))
    lines = []
    missed = _missed_yesterday(rows, state_dir, now)
    if missed:
        lines.append("⚠️ Missed: " + "; ".join(missed))
    failing = []
    for row in rows:
        if row["state"] != "failing" or (row["kind"] == "job" and row["last_run"] < start):
            continue
        failing.append(f"{row['label']} — {_clip(row['why'], 80)}" if row["why"] else row["label"])
    if failing:
        lines.append("⚠️ Failing: " + _shown_list(failing, "; "))
    finds = _finds_yesterday(state_dir, now)
    if finds:
        name, moved = finds[0]
        more = len(finds) - 1
        tail = f" (and {more} more find{'s' if more > 1 else ''})" if more else ""
        lines.append(f"✅ {_view_label(name)}: {_clip(moved, FIND_CLIP)}{tail}")
    return "\n".join([YESTERDAY_HEAD] + lines) if lines else ""
