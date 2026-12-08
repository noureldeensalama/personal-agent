"""Optional push to the iPhone app through Apple's APNs, with the user's own key.

The phone rule (phone_policy.Gate) decides what goes now, what waits and how loud; the core's phone sender asks
`push` and keeps the message for the app's own line whenever this is not a yes: no apns.json, no phone registered, no
HTTP/2 client, Apple refused it, the network is down. So a push never swallows a message, and an approval that no
phone took is never counted as asked.

    <app support>/apns.json  {"key_path", "key_id", "team_id", "env"?: "development"|"production", "topic"?}
                             written by the user. key_path is the .p8 key they made at developer.apple.com (absolute,
                             or relative to the app support folder; keep it mode 600). Personal Agent never ships a
                             key: without this file push is simply off. topic defaults to TOPIC (the app's bundle id;
                             a user who builds the app under their own id sets it here).
    state/push-devices.json  {client name: {"token": hex, "env": "development"|"production", "updated_at": ts}}
                             written by the app's `app_do push_register` (one phone per paired client)
    state/push-activities.json  {client name: {"start": {"token", "env", "updated_at"},
                             "activities": {ActivityKit id: {"token", "env", "work", "updated_at"}}}}: the Live
                             Activity tokens (push_register kind liveactivity_start / liveactivity), kept apart so
                             the device token is never touched; an activity's token goes when it ends or after 8 h.

HTTP/2 is required by APNs. httpx carries it when `h2` is installed; otherwise the Mac's own /usr/bin/curl (HTTP/2 via
nghttp2) does, its whole request (the URL with the device token, the provider token, the body) on stdin as a curl
config, so neither ever shows in a process list. Neither: push stays off and says so in health. Nothing is installed
from here. Each phone's own build says which APNs it is on (its push_register env: development =
api.sandbox.push.apple.com); apns.json's env is only checked against it.

A Live Activity push (live_activity.py sends them) is push type `liveactivity` on topic <topic>.push-type.liveactivity,
its `aps` the event (start/update/end), a timestamp and a `content-state` of exactly CONTENT_KEYS (the iOS app's
activity content).

A notification whose buttons can answer from the phone names what they act on: an approval still open is
APPROVAL_ACT with `target` (its appr:... id), a reminder REMINDER with `target` (its id). Without those it keeps
APPROVAL or DONE, whose only button opens the app. RESOLVE (the core's) and ACT (a reminder's id) say them.

    python apns.py test [NAME]   one harmless push to the registered phone(s): prints each phone's APNs host, status
                                 and Apple's reason; never the key, the JWT or the token
    python apns.py status        configured or not, and why

The provider token is an ES256 JWT (PyJWT + cryptography), made again every 50 minutes (Apple refuses one older than
an hour). A 410 (Unregistered) forgets that phone. Never raises; device tokens are never logged.
"""
from __future__ import annotations

import contextvars
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
from pa_os import open_shared

CONFIG_FILE = "apns.json"
DEVICES_FILE = "push-devices.json"
TOPIC = "com.personalagent.app"
HOSTS = {"production": "https://api.push.apple.com", "development": "https://api.sandbox.push.apple.com"}
JWT_TTL_S = 50 * 60
TIMEOUT_S = 10.0
MAX_PAYLOAD = 4096
BODY_MAX = 1800                   # the most of a message's text read for its alert
ALERT_BODY_MAX = 178              # the alert's body: the detail line, never the whole text
SHORT_LIFE_S = 600                # an approval or a stop is worth nothing later
LONG_LIFE_S = 24 * 3600
NO_H2 = "push off: no HTTP/2 client (no h2 in the core's Python and no curl with HTTP/2)"
CURL = "/usr/bin/curl"
TEST_TEXT = "Test: push works"

# The phone rule's kind for the message being sent now (the core's phone sender sets it around the Gate's call).
KIND: contextvars.ContextVar = contextvars.ContextVar("pa_push_kind", default="")
# What the message's phone buttons act on, when its sender knows ({"target", "minutes"}: reminders.tick sets it).
ACT: contextvars.ContextVar = contextvars.ContextVar("pa_push_act", default=None)
RESOLVE = None                    # (kind, buttons) -> {"target"} or None: set by the core
TRANSPORT = None                  # post(url, headers, body) -> (status, body bytes); None = the default (httpx + h2)
STATUS = {"last_ok": 0.0, "last_error": "", "last_error_at": 0.0}

_LOCK = threading.RLock()
_JWT: dict = {}                   # (key_id, team_id, key_path) -> (made_at, token)
_DEFAULT: dict = {}
_CURL: dict = {}                  # "exe" -> the curl that speaks HTTP/2, or "" (asked once)
_HEX = re.compile(r"^[0-9a-f]{64,200}$")
_TAGS = re.compile(r"<[a-zA-Z/][^>]*>")

CATEGORIES = ("APPROVAL", "STOP", "DONE")
ACT_CATEGORIES = ("APPROVAL_ACT", "REMINDER")      # the wire's own: buttons that answer from the phone
ACTIVITIES_FILE = "push-activities.json"
ACTIVITY_LIFE_S = 8 * 3600        # an activity token not heard of since is dropped (iOS ends an activity by 8 h)
ACTIVITY_LINGER_S = 4 * 60        # an ended activity stays on the lock screen this long
ACTIVITY_STALE_S = 15 * 60        # an update holds this long before the lock screen marks it stale
ACTIVITY_KINDS = ("liveactivity", "liveactivity_start")
ACTIVITY_ATTRIBUTES = "AgentActivityAttributes"
CONTENT_KEYS = ("state", "line", "step", "steps", "started", "others")
_ACTIVITY_HEX = re.compile(r"^[0-9a-f]{32,512}$")
_ACTIVITY_ID = re.compile(r"^[^\x00-\x1f]{1,200}$")
SECTIONS = ("needsYou", "chat", "activity", "status")
_SECTION_OF_KIND = {"reply": "chat", "reminder": "chat", "alarm": "status", "task": "activity",
                    "brief": "activity", "wrap": "activity", "weekly": "activity", "digest": "activity"}


def reset() -> None:
    """Forget the cached JWT, client and status (tests; a new key is picked up by its path anyway)."""
    with _LOCK:
        _JWT.clear()
        _DEFAULT.clear()
        _CURL.clear()
        STATUS.update(last_ok=0.0, last_error="", last_error_at=0.0)


def _state_dir(folder=None) -> str:
    if folder:
        return str(folder)
    from pa_paths import state_dir
    return state_dir()


def _title() -> str:
    """The alert title when a message has no headline at all: the agent's display name."""
    try:
        from pa_paths import agent_name
        return agent_name()
    except Exception:  # noqa: BLE001 - a broken settings file still pushes
        return "Personal Agent"


def _read(path, default):
    try:
        with open_shared(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _write(path, value) -> None:
    from pa_paths import atomic_write_json
    atomic_write_json(path, value, backup=False)


# ---- the phones ---------------------------------------------------------------------------------------------------
def devices(folder=None) -> dict:
    data = _read(os.path.join(_state_dir(folder), DEVICES_FILE), {})
    return {str(name): row for name, row in data.items()
            if isinstance(row, dict) and _HEX.match(str(row.get("token") or "")) and row.get("env") in HOSTS}


def register(name, token, env, folder=None, now=None) -> dict:
    """The app's `push_register`: this client's phone, replacing its old token. ValueError on a bad token or env."""
    name = str(name or "").strip()
    token = str(token or "").strip().lower()
    env = str(env or "").strip().lower()
    if not name:
        raise ValueError("push needs a paired client")
    if not _HEX.match(token) or len(token) % 2:
        raise ValueError("that is not an APNs device token")
    if env not in HOSTS:
        raise ValueError("env is development or production")
    row = {"token": token, "env": env, "updated_at": int(time.time() if now is None else now)}
    with _LOCK:
        path = os.path.join(_state_dir(folder), DEVICES_FILE)
        # one phone, one name: the same token under another name (paired again as "phone") would buzz twice
        found = {n: r for n, r in devices(folder).items() if r.get("token") != token}
        found[name] = row
        _write(path, found)
    return row


def forget(name, token=None, folder=None) -> bool:
    """Drop `name`'s phone (its client was removed, or Apple said 410 for `token`). -> whether one went. A removed
    client (no `token`) loses its Live Activity tokens too."""
    with _LOCK:
        if token is None:
            forget_activities(name, folder)
        path = os.path.join(_state_dir(folder), DEVICES_FILE)
        found = devices(folder)
        row = found.get(str(name))
        if row is None or (token is not None and row.get("token") != token):
            return False
        found.pop(str(name))
        _write(path, found)
        return True


# ---- the Live Activity tokens (state/push-activities.json, never push-devices.json) -------------------------------
def _token_row(row, now) -> bool:
    return (isinstance(row, dict) and bool(_ACTIVITY_HEX.match(str(row.get("token") or "")))
            and row.get("env") in HOSTS)


def activity_book(folder=None, now=None) -> dict:
    """{client: {"start": row?, "activities": {id: row}}}, rows that are not tokens left out and an activity token
    older than ACTIVITY_LIFE_S dropped (read only: `register_activity` and `end_activity` write)."""
    now = time.time() if now is None else now
    data = _read(os.path.join(_state_dir(folder), ACTIVITIES_FILE), {})
    out = {}
    for name, entry in data.items():
        if not isinstance(entry, dict):
            continue
        row = {}
        if _token_row(entry.get("start"), now):
            row["start"] = entry["start"]
        acts = {str(aid): a for aid, a in (entry.get("activities") or {}).items()
                if _token_row(a, now) and str(a.get("work") or "")
                and now - float(a.get("updated_at") or 0) < ACTIVITY_LIFE_S} \
            if isinstance(entry.get("activities"), dict) else {}
        if acts:
            row["activities"] = acts
        if row:
            out[str(name)] = row
    return out


def activities(folder=None, now=None) -> list:
    """[(client, activity id, row)] of every live activity token."""
    return [(name, aid, row) for name, entry in activity_book(folder, now).items()
            for aid, row in (entry.get("activities") or {}).items()]


def start_tokens(folder=None, now=None) -> dict:
    """{client: row} of the push-to-start tokens."""
    return {name: entry["start"] for name, entry in activity_book(folder, now).items() if entry.get("start")}


def register_activity(name, kind, token, env, activity=None, work=None, folder=None, now=None) -> dict:
    """The app's `push_register` kind liveactivity_start (this client's one push-to-start token) or liveactivity (one
    running activity's token, by its ActivityKit id, with the live work it shows). Never touches the device token.
    ValueError on a bad kind, token, env or a missing activity/work."""
    name = str(name or "").strip()
    kind = str(kind or "").strip().lower()
    token = str(token or "").strip().lower()
    env = str(env or "").strip().lower()
    if not name:
        raise ValueError("push needs a paired client")
    if kind not in ACTIVITY_KINDS:
        raise ValueError("kind is liveactivity or liveactivity_start")
    if not _ACTIVITY_HEX.match(token) or len(token) % 2:
        raise ValueError("that is not a Live Activity push token")
    if env not in HOSTS:
        raise ValueError("env is development or production")
    now = time.time() if now is None else now
    row = {"token": token, "env": env, "updated_at": int(now)}
    if kind == "liveactivity":
        activity, work = str(activity or "").strip(), str(work or "").strip()
        if not _ACTIVITY_ID.match(activity) or not _ACTIVITY_ID.match(work):
            raise ValueError("a Live Activity token needs its activity and work ids")
        row["work"] = work
    with _LOCK:
        book = activity_book(folder, now)
        for other in book.values():          # one token, one place: the same token under another name or id goes
            if other.get("start", {}).get("token") == token:
                other.pop("start")
            for aid in [a for a, r in (other.get("activities") or {}).items() if r.get("token") == token]:
                other["activities"].pop(aid)
        entry = book.setdefault(name, {})
        if kind == "liveactivity_start":
            entry["start"] = row
        else:
            entry.setdefault("activities", {})[activity] = row
        _write(os.path.join(_state_dir(folder), ACTIVITIES_FILE),
               {n: e for n, e in book.items() if e.get("start") or e.get("activities")})
    return row


def _drop_activity(match, folder=None, now=None) -> bool:
    """Drop the activity tokens `match(name, aid, row)` names, and start tokens it names with aid None."""
    with _LOCK:
        book = activity_book(folder, now)
        went = False
        for name, entry in book.items():
            if entry.get("start") and match(name, None, entry["start"]):
                entry.pop("start")
                went = True
            for aid in [a for a, r in (entry.get("activities") or {}).items() if match(name, a, r)]:
                entry["activities"].pop(aid)
                went = True
        if went:
            _write(os.path.join(_state_dir(folder), ACTIVITIES_FILE),
                   {n: e for n, e in book.items() if e.get("start") or e.get("activities")})
        return went


def end_activity(name, activity_id, folder=None, now=None) -> bool:
    """The activity ended (its end was pushed): its token goes."""
    return _drop_activity(lambda n, a, r: n == str(name) and a is not None and a == str(activity_id), folder, now)


def forget_activity_token(token, folder=None) -> bool:
    """Apple said 410 for this activity or start token."""
    return _drop_activity(lambda n, a, r: r.get("token") == token, folder)


def forget_activities(name, folder=None) -> bool:
    """`name`'s client was removed: its activity and start tokens go."""
    return _drop_activity(lambda n, a, r: n == str(name), folder)


# ---- the key and the provider token -------------------------------------------------------------------------------
def config_path(folder=None) -> str:
    """<app support>/apns.json: beside the state folder."""
    return os.path.join(os.path.dirname(os.path.abspath(_state_dir(folder))), CONFIG_FILE)


def config(folder=None):
    """The user's apns.json as {"key_id", "team_id", "key_path", "topic", "env"}, or None when it is missing or lacks
    key_path, key_id or team_id."""
    path = config_path(folder)
    data = _read(path, {})
    if not all(str(data.get(k) or "").strip() for k in ("key_id", "team_id", "key_path")):
        return None
    key = os.path.expanduser(str(data["key_path"]).strip())
    if not os.path.isabs(key):
        key = os.path.join(os.path.dirname(path), key)
    env = str(data.get("env") or "").strip().lower()
    return {"key_id": str(data["key_id"]).strip(), "team_id": str(data["team_id"]).strip(), "key_path": key,
            "topic": str(data.get("topic") or TOPIC).strip(), "env": env if env in HOSTS else ""}


def provider_token(cfg, now=None) -> str:
    """The ES256 JWT APNs wants in `authorization: bearer`, kept for JWT_TTL_S."""
    import jwt
    now = time.time() if now is None else now
    key = (cfg["key_id"], cfg["team_id"], cfg["key_path"])
    with _LOCK:
        made = _JWT.get(key)
        if made and now - made[0] < JWT_TTL_S:
            return made[1]
        with open(cfg["key_path"], "rb") as handle:
            secret = handle.read()
        token = jwt.encode({"iss": cfg["team_id"], "iat": int(now)}, secret, algorithm="ES256",
                           headers={"kid": cfg["key_id"]})
        _JWT[key] = (now, token)
        return token


def _curl_quote(text: str) -> str:
    """A curl config string: backslash and quote escaped. A raw line break would end the line: refused."""
    if "\n" in text or "\r" in text:
        raise ValueError("a line break cannot go in a curl config line")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _curl_config(url, headers, body: bytes) -> str:
    lines = [f"url = {_curl_quote(url)}", "http2", "silent", "show-error", 'request = "POST"',
             f'max-time = "{int(TIMEOUT_S)}"', 'write-out = "\\n%{http_code}"', 'output = "-"']
    lines += [f"header = {_curl_quote(f'{name}: {value}')}" for name, value in headers.items()]
    lines.append(f"data-binary = {_curl_quote(body.decode('utf-8'))}")     # JSON: never starts with @
    return "\n".join(lines) + "\n"


def _curl_post(url, headers, body, exe=None):
    """One APNs call through curl. Its whole request goes on stdin (curl --config -): the device token in the URL and
    the provider token never reach argv (a process list). -> (status, body bytes); OSError when curl fails."""
    exe = exe or _curl_exe() or CURL
    try:
        done = subprocess.run([exe, "--config", "-"], input=_curl_config(url, headers, body).encode("utf-8"),
                              capture_output=True, timeout=TIMEOUT_S + 5)
    except (OSError, subprocess.SubprocessError) as exc:
        raise OSError(f"curl did not run: {type(exc).__name__}") from None
    out = done.stdout or b""
    head, _, code = out.rpartition(b"\n")
    if done.returncode != 0 or not code.strip().isdigit() or int(code) == 0:
        said = (done.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
        raise OSError(f"curl exit {done.returncode}: {said[0].split(' for ', 1)[0][:160]}")
    return int(code), head


def _curl_exe() -> str:
    """The Mac's own curl when it speaks HTTP/2 (asked once), else ""."""
    with _LOCK:
        if "exe" not in _CURL:
            found = ""
            if os.path.isfile(CURL):
                try:
                    said = subprocess.run([CURL, "-V"], capture_output=True, timeout=10).stdout or b""
                    found = CURL if b"HTTP2" in said else ""
                except (OSError, subprocess.SubprocessError):
                    found = ""
            _CURL["exe"] = found
        return _CURL["exe"]


def _default_transport():
    """httpx over HTTP/2 when `h2` is installed, else the Mac's curl with HTTP/2, else None (push stays off)."""
    if importlib.util.find_spec("h2") is None:
        return _curl_post if _curl_exe() else None
    with _LOCK:
        if "post" not in _DEFAULT:
            import logging
            import httpx
            for name in ("httpx", "httpcore", "h2", "hpack"):     # their request lines carry the device token
                logging.getLogger(name).setLevel(logging.WARNING)
            client = httpx.Client(http2=True, timeout=TIMEOUT_S)

            def post(url, headers, body):
                answer = client.post(url, headers=headers, content=body)
                return answer.status_code, answer.content
            _DEFAULT["post"] = post
        return _DEFAULT["post"]


def _transport():
    return TRANSPORT if TRANSPORT is not None else _default_transport()


def why_off(folder=None) -> str:
    """"" when a push can go now, else the plain reason."""
    cfg = config(folder)
    if cfg is None:
        return "not set up (no apns.json)"
    if _transport() is None:
        return NO_H2
    if not os.path.isfile(cfg["key_path"]):
        return f"push off: the key file is missing ({os.path.basename(cfg['key_path'])})"
    if not devices(folder):
        return "no phone registered"
    return ""


def quiet() -> bool:
    """No phone now: PA_PHONE=0."""
    return os.environ.get("PA_PHONE", "1") == "0"


# ---- what a message is to the app ---------------------------------------------------------------------------------
def _cells(buttons):
    return [cell for row in buttons or [] for cell in row or [] if isinstance(cell, (list, tuple)) and len(cell) >= 2]


def category_of(kind, buttons) -> str:
    """The message's own category, which the core's logic reads: APPROVAL (Approve/Deny on it), STOP (a Stop button
    for something running), else DONE (nothing on it the phone can tap: other buttons open the app).
    `wire_category` is what goes in aps.category."""
    cells = _cells(buttons)
    verbs = {str(c[1]) for c in cells}
    if verbs & {"approve", "deny"} or (str(kind or "") == "approval" and cells):
        return "APPROVAL"
    if any(len(c) > 2 and str(c[2]).startswith(("s:", "p:")) for c in cells):
        return "STOP"
    return "DONE"


def wire_category(kind, buttons, act=None):
    """-> (aps.category, the fields its buttons need). An open approval with its appr:... id is APPROVAL_ACT
    {target}; a reminder (no buttons) with its id REMINDER {target, minutes?}. Anything short of that keeps its own
    category and no fields: nothing is approved or dismissed on a guess."""
    base = category_of(kind, buttons)
    act = act if isinstance(act, dict) else {}
    target = str(act.get("target") or "").strip()
    if not target or len(target) > 200:
        return base, {}
    if base == "APPROVAL" and target.startswith("appr:") and len(target) > 5:
        return "APPROVAL_ACT", {"target": target}
    if base == "DONE" and not _cells(buttons) and str(kind or "") == "reminder":
        out = {"target": target}
        minutes = act.get("minutes")
        if isinstance(minutes, int) and not isinstance(minutes, bool) and 0 < minutes <= 24 * 60:
            out["minutes"] = minutes
        return "REMINDER", out
    return base, {}


def act_for(kind, buttons):
    """What this message's buttons act on: its sender's ACT, else the core's RESOLVE; None when neither knows.
    Never raises (a resolver that fails: the old category)."""
    act = ACT.get()
    if isinstance(act, dict) and act:
        return act
    if RESOLVE is None or not _cells(buttons):
        return None
    try:
        found = RESOLVE(kind, buttons)
        return found if isinstance(found, dict) else None
    except Exception:  # noqa: BLE001 - only the buttons are lost: Review still opens it
        return None


def section_of(kind, category) -> str:
    if category == "APPROVAL":
        return "needsYou"
    if category == "STOP":
        return "status"
    return _SECTION_OF_KIND.get(str(kind or "").lower(), "activity" if category == "DONE" and kind else "chat")


def collapse_id(kind, category, text, buttons) -> str:
    """One notification per situation: a newer one replaces the older on the phone ("10 files done" -> "12"). An
    approval is its own (its button token); the live stop is one; anything else is its kind and first line without
    numbers."""
    if category == "APPROVAL":
        token = next((str(c[2]) for c in _cells(buttons) if len(c) > 2 and str(c[1]) in ("approve", "deny")), text)
        situation = "appr:" + token
    elif category == "STOP":
        situation = "stop:live"
    else:
        first = (str(text or "").strip().splitlines() or [""])[0]
        situation = re.sub(r"\d+", "#", first)[:200]
    digest = hashlib.sha1(situation.encode("utf-8")).hexdigest()[:16]
    return f"{category.lower()}-{re.sub(r'[^a-z0-9_]', '', str(kind or 'note').lower())[:24] or 'note'}-{digest}"[:64]


def _plain(text) -> str:
    text = str(text or "")
    if _TAGS.search(text):
        from phone_cards import strip_html
        text = strip_html(text)
    return text.strip()


def _line_after(title, body) -> str:
    """The body's first line after the one the headline came from ("" when it is the last): never the headline again,
    a report's time line or a resend's "Couldn't reach" line."""
    import msg_shape
    lines = [msg_shape._lead(line) for line in body.split("\n") if line.strip()]
    lines = [line for line in lines if line and not msg_shape._RESENT.match(line)]
    at = next((i for i, line in enumerate(lines) if msg_shape._same(title, line) or line.startswith(title)), None)
    if at is None:
        return ""
    return next((line for line in lines[at + 1:] if not msg_shape._same(title, line)), "")


def _alert(text, kind, card):
    """(title, body) for the lock screen: the card's headline and detail (msg_shape), the detail's place taken by the
    body's next line when there is none; both plain and capped."""
    import msg_shape
    try:
        shaped = card if isinstance(card, dict) else msg_shape.shape(kind, str(text or "")[:BODY_MAX])
    except Exception:  # noqa: BLE001 - a text it cannot shape still pushes: its first line, as before
        plain = _plain(text)
        shaped = {"headline": (plain.splitlines() or [""])[0][:60], "detail": "", "body": plain}
    title = str(shaped.get("headline") or "").strip() or _title()
    body = str(shaped.get("detail") or "").strip()
    if not body:
        body = _line_after(title, str(shaped.get("body") or ""))
    body = " ".join(body.split())
    if len(body) > ALERT_BODY_MAX:
        body = body[:ALERT_BODY_MAX - 1].rstrip() + "…"
    return title, body


def payload(text, kind="", buttons=None, silent=False, act=None, card=None) -> bytes:
    """The JSON body, at most MAX_PAYLOAD bytes (the alert's body is cut by characters until the UTF-8 fits). `act`:
    what its buttons act on (wire_category), as top-level fields beside aps (the app's userInfo). `card`: the message
    as the core kept it (msg_cards): its headline and detail are the alert and its id rides as "card", so a tap opens
    it; without one the alert is shaped here from the text."""
    category = category_of(kind, buttons)
    section = section_of(kind, category)
    wire, fields = wire_category(kind, buttons, act)
    title, body = _alert(text, kind, card)
    extra = dict(fields)
    if isinstance(card, dict) and card.get("id"):
        extra["card"] = str(card["id"])
    while True:
        alert = {"title": title, "body": body} if body else {"title": title}
        aps = {"alert": alert, "category": wire, "thread-id": section,
               "interruption-level": "passive" if silent else "active"}
        if not silent:
            aps["sound"] = "default"
        data = json.dumps(dict({"aps": aps, "section": section, "kind": str(kind or "")}, **extra),
                          ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(data) <= MAX_PAYLOAD or not body:
            return data
        body = body[:max(0, int(len(body) * 0.8) - 1)].rstrip() + "…"


# ---- sending ------------------------------------------------------------------------------------------------------
def _reason(raw) -> str:
    try:
        return str(json.loads(raw or b"{}").get("reason") or "")
    except (ValueError, AttributeError):
        return ""


def _fail(why, now) -> None:
    STATUS.update(last_error=str(why)[:200], last_error_at=now)


def _one(post, cfg, row, body, headers, now):
    """-> (status, reason) for one phone; a provider token Apple calls expired or invalid is made again once."""
    url = f"{HOSTS[row['env']]}/3/device/{row['token']}"
    for attempt in range(2):
        head = dict(headers, authorization="bearer " + provider_token(cfg, now))
        status, raw = post(url, head, body)
        reason = _reason(raw)
        if status == 403 and reason in ("ExpiredProviderToken", "InvalidProviderToken") and attempt == 0:
            with _LOCK:
                _JWT.clear()
            continue
        return status, reason
    return status, reason


def _request(cfg, text, kind, buttons, silent, now, act=None, card=None):
    category = category_of(kind, buttons)
    life = SHORT_LIFE_S if category in ("APPROVAL", "STOP") else LONG_LIFE_S
    headers = {"apns-topic": cfg["topic"], "apns-push-type": "alert", "apns-priority": "5" if silent else "10",
               "apns-collapse-id": collapse_id(kind, category, _plain(text), buttons),
               "apns-expiration": str(int(now + life)), "content-type": "application/json"}
    return payload(text, kind, buttons, silent, act, card), headers


def push(text, buttons=None, silent=False, kind=None, folder=None, now=None, card=None) -> bool:
    """Send to every registered phone. -> True when at least one took it (Apple said 200); False otherwise, so the
    caller keeps it for the app's own line. Never raises. `card`: the core's kept card for it (payload)."""
    try:
        if quiet() or why_off(folder):
            return False
        now = time.time() if now is None else now
        kind = KIND.get() if kind is None else kind
        cfg = config(folder)
        post = _transport()
        body, headers = _request(cfg, text, kind, buttons, silent, now, act_for(kind, buttons), card)
        went = False
        for name, row in devices(folder).items():
            try:
                status, reason = _one(post, cfg, row, body, headers, now)
            except Exception as exc:  # noqa: BLE001 - one phone's failure is that phone's
                _fail(f"{type(exc).__name__}: {exc}", now)
                continue
            if status == 200:
                went = True
                continue
            _fail(f"{status} {reason or 'refused'} ({name})", now)
            if status == 410:
                forget(name, token=row["token"], folder=folder)
        if went:
            STATUS["last_ok"] = now
        return went
    except Exception as exc:  # noqa: BLE001 - the caller keeps the message for the app
        _fail(f"{type(exc).__name__}: {exc}", time.time())
        return False


# ---- Live Activity pushes (live_activity.py sends them) ----------------------------------------------------------
def activity_off(folder=None) -> str:
    """"" when a Live Activity push can go now (set up, a key, an HTTP/2 client), else why not. No device token is
    needed: an activity's own token is where it goes."""
    cfg = config(folder)
    if cfg is None:
        return "not set up (no apns.json)"
    if _transport() is None:
        return NO_H2
    if not os.path.isfile(cfg["key_path"]):
        return f"push off: the key file is missing ({os.path.basename(cfg['key_path'])})"
    return ""


def content_state(content) -> dict:
    """Exactly the app's activity content keys (CONTENT_KEYS), each of its type (Swift's decoding has no defaults:
    every key, always)."""
    content = content if isinstance(content, dict) else {}

    def whole(key):
        try:
            return max(0, int(content.get(key) or 0))
        except (TypeError, ValueError):
            return 0
    try:
        started = max(0, int(float(content.get("started") or 0)))
    except (TypeError, ValueError):
        started = 0
    return {"state": str(content.get("state") or "working"), "line": _plain(content.get("line"))[:200],
            "step": whole("step"), "steps": whole("steps"), "started": started, "others": whole("others")}


def activity_payload(event, content, now, attributes=None, dismissal=None, alert=None) -> bytes:
    """The `liveactivity` body: aps {timestamp, event, content-state}; a start carries attributes-type and attributes
    {id, title} (and an alert, which Apple asks of a push-to-start); an end its dismissal-date; an update or a start a
    stale-date (ACTIVITY_STALE_S, as the app's own updates)."""
    if event not in ("start", "update", "end"):
        raise ValueError("event is start, update or end")
    aps = {"timestamp": int(now), "event": event, "content-state": content_state(content)}
    if event == "start":
        attributes = attributes if isinstance(attributes, dict) else {}
        aps["attributes-type"] = ACTIVITY_ATTRIBUTES
        aps["attributes"] = {"id": str(attributes.get("id") or ""), "title": _plain(attributes.get("title"))[:120]}
        aps["alert"] = {"title": _title(), "body": _plain(alert or aps["content-state"]["line"] or "On it")[:200]}
        aps["input-push-token"] = 1       # iOS 18: the started activity gets its own update token (pushTokenUpdates)
    if event == "end":
        aps["dismissal-date"] = int(now + ACTIVITY_LINGER_S if dismissal is None else dismissal)
    else:
        aps["stale-date"] = int(now + ACTIVITY_STALE_S)
    return json.dumps({"aps": aps}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def activity_headers(cfg, event, content=None, now=None) -> dict:
    """apns-push-type liveactivity on <topic>.push-type.liveactivity; priority 10 for a start, an end or needs-you,
    5 for a routine update (Apple budgets the 10s)."""
    loud = event in ("start", "end") or content_state(content).get("state") == "needs_you"
    headers = {"apns-topic": f"{cfg['topic']}.push-type.liveactivity", "apns-push-type": "liveactivity",
               "apns-priority": "10" if loud else "5", "content-type": "application/json"}
    if now is not None:
        headers["apns-expiration"] = str(int(now + (ACTIVITY_LINGER_S if event == "end" else ACTIVITY_STALE_S)))
    return headers


def push_activity(row, event, content, now=None, attributes=None, dismissal=None, folder=None) -> int:
    """One Live Activity push to `row` ({"token", "env"}: an activity's token, or a push-to-start token for a start).
    -> Apple's status (200 took it), 0 when off or it did not go. A 410 drops that token only. Never raises; the token
    is never logged."""
    now = time.time() if now is None else now
    try:
        if quiet() or activity_off(folder) or not _token_row(row, now):
            return 0
        cfg = config(folder)
        body = activity_payload(event, content, now, attributes, dismissal)
        status, reason = _one(_transport(), cfg, row, body, activity_headers(cfg, event, content, now), now)
        if status == 200:
            STATUS["last_ok"] = now
            return status
        _fail(f"{status} {reason or 'refused'} (live activity {event})", now)
        if status == 410:
            forget_activity_token(row["token"], folder)
        return int(status)
    except Exception as exc:  # noqa: BLE001 - a Live Activity is a nicety: never in the way
        _fail(f"{type(exc).__name__}: {exc} (live activity)", now)
        return 0


def health(folder=None) -> dict:
    """The app's Status row: configured or not, why it is off, phones, the last send or failure."""
    why = why_off(folder)
    if why.startswith("not set up"):
        return {"name": "push", "ok": True, "detail": f"off: {why}"}
    if why == "no phone registered":
        return {"name": "push", "ok": True, "detail": "on, no phone registered yet"}
    if why:
        return {"name": "push", "ok": False, "detail": why}
    count = len(devices(folder))
    phones = f"{count} phone{'s' if count != 1 else ''}"
    if STATUS["last_error_at"] > STATUS["last_ok"]:
        return {"name": "push", "ok": False, "detail": f"on: {phones}; last try failed: {STATUS['last_error']}"}
    if STATUS["last_ok"]:
        hm = time.strftime("%H:%M", time.localtime(STATUS["last_ok"]))
        return {"name": "push", "ok": True, "detail": f"on: {phones}; last sent {hm}"}
    return {"name": "push", "ok": True, "detail": f"on: {phones}, nothing sent yet"}


# ---- the test push (python apns.py test) --------------------------------------------------------------------------
def send_test(name=None, folder=None, out=print, now=None) -> int:
    """One harmless push (no buttons: nothing on it can act) to `name`'s phone or every registered one, past the
    quiet switch. Prints host, status and Apple's reason per phone; never the key, the
    provider token or a device token. -> 0 all took it, 1 one refused, 2 not set up."""
    cfg = config(folder)
    if cfg is None:
        out(f"Push is not set up. Write {config_path(folder)} as {{\"key_path\": \"<your AuthKey_KEYID.p8>\", "
            f"\"key_id\": \"...\", \"team_id\": \"...\", \"env\": \"development\"}} (keep the key mode 600).")
        return 2
    if not os.path.isfile(cfg["key_path"]):
        out(f"The key file is missing: {cfg['key_path']}")
        return 2
    if os.name == "posix" and os.stat(cfg["key_path"]).st_mode & 0o077:
        out(f"Warning: the key is readable by others: chmod 600 '{cfg['key_path']}'")
    post = _transport()
    if post is None:
        out(NO_H2)
        return 2
    phones = devices(folder)
    if name:
        phones = {n: r for n, r in phones.items() if n == name}
    if not phones:
        out(f"No phone registered{f' as {name}' if name else ''}: open the paired app and allow notifications "
            "(it sends push_register).")
        return 2
    now = time.time() if now is None else now
    body, headers = _request(cfg, TEST_TEXT, "test", None, False, now)
    worst = 0
    for phone, row in phones.items():
        host = HOSTS[row["env"]].split("//", 1)[1]
        note = f" (apns.json says {cfg['env']}; this phone's build is {row['env']})" if cfg["env"] and \
            cfg["env"] != row["env"] else ""
        try:
            status, reason = _one(post, cfg, row, body, headers, now)
        except Exception as exc:  # noqa: BLE001 - said, never raised
            out(f"{phone}: {host} -> not sent ({type(exc).__name__}: {str(exc)[:160]}){note}")
            worst = 1
            continue
        out(f"{phone}: {host} -> {status} {reason or ('OK' if status == 200 else 'refused')}{note}")
        if status != 200:
            worst = 1
    return worst


def main(argv) -> int:
    if argv[:1] == ["test"] and len(argv) <= 2:
        return send_test(argv[1] if len(argv) == 2 else None)
    if argv == ["status"]:
        print(health()["detail"])
        print(f"config: {config_path()}")
        return 0
    print("usage: python apns.py test [NAME] | status")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
