"""Paid services: what the user pays for, and a warning before one runs out or renews.

    services                                the list: price, cycle, renewal or balance, last used
    services add NAME [--cost N CUR] [--cycle monthly|yearly|credits|fees] [--renews YYYY-MM-DD] [--read url|manual] [--balance-url URL] [--balance-path PATH] [--unit UNIT] [--page URL] [--warn-below N] [--warn-days N] [--action "words"]
    services edit NAME [same flags] [--keep yes|no]
    services used NAME                      it was used today (an unused subscription is flagged "cancel?")
    services balance NAME AMOUNT            a balance read on its page (manual entry)
    services remove NAME
    services report                         the monthly "what I pay for" now
    services check                          what today's check would say (nothing is sent)
    services on|off                         run-out alerts (state/life.json "runout")

The list is the user's own, in <app_support>/state/services.json; nothing is on it until they add it. A service's
balance comes either from manual entry (`services balance`) or from a URL the user names (`--read url
--balance-url URL --balance-path data.credits`): a GET that returns JSON, and the dotted path to the number in it
("a.b - a.c" subtracts one number from another, for APIs that report credits and usage separately). When that URL
needs a key, the user writes the request headers into the service's "balance_headers" object in services.json
themselves (for example {"Authorization": "Bearer ..."}): the plugin sends exactly those headers to that URL, never
reads a key from anywhere else, never prints them, and keeps the file private (0600).

The core runs `tick` on a timer while "runout" is on: a low balance is one line a day, a renewal one line before its
date, a balance at or under its "out" level an urgent line. Nothing here pays, cancels, renews or logs in.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import threading

from . import life_settings
from .os_layer import app_support, open_shared, replace_retry

USAGE = "\n\n".join(__doc__.strip().split("\n\n")[:2]).rstrip()
CYCLES = ("monthly", "yearly", "credits", "fees")
READS = ("url", "manual")
FILE_MODE = 0o600
_LOCK = threading.RLock()


# ---- the file ------------------------------------------------------------------------------------------------------
def _state(name) -> str:
    return os.path.join(app_support(), "state", name)


def _read_json(path, default):
    try:
        with open_shared(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def _write_json(path, value) -> None:
    """Atomic and private: services.json may hold request headers the user put there."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=1)
    replace_retry(tmp, path)


def _blank(name, today) -> dict:
    return {"name": name, "what": "", "cost": None, "currency": "", "cycle": "monthly", "renews": None,
            "read": "manual", "balance_url": "", "balance_path": "", "page": "", "balance": None, "unit": "",
            "balance_at": None, "warn_below": None, "out_below": 0, "warn_days": None, "action": "",
            "last_used": None, "added": str(today), "keep": False, "note": ""}


def load() -> list:
    data = _read_json(_state("services.json"), {})
    rows = data.get("services") if isinstance(data, dict) else None
    return [row for row in rows or [] if isinstance(row, dict) and row.get("name")]


def save(items) -> None:
    _write_json(_state("services.json"), {"services": list(items)})


def find(items, name):
    wanted = str(name or "").strip().lower()
    return next((row for row in items if str(row["name"]).lower() == wanted), None)


def _check(fields) -> dict:
    """The user's values, checked and typed; ValueError with the plain reason."""
    out = dict(fields)
    if "cycle" in out and out["cycle"] not in CYCLES:
        raise ValueError(f"the cycle is one of {', '.join(CYCLES)}")
    if "read" in out and out["read"] not in READS:
        raise ValueError(f"read is one of {', '.join(READS)}")
    if out.get("balance_url") and not re.match(r"^https?://", str(out["balance_url"])):
        raise ValueError("the balance URL must start with http:// or https://")
    if out.get("renews"):
        out["renews"] = dt.date.fromisoformat(str(out["renews"])[:10]).isoformat()
    if out.get("currency"):
        out["currency"] = str(out["currency"]).upper()
        if not re.fullmatch(r"[A-Z]{3}", out["currency"]):
            raise ValueError(f"not a currency code: {out['currency']!r}")
    for key in ("cost", "balance", "warn_below", "out_below"):
        if out.get(key) is not None:
            out[key] = round(float(str(out[key]).replace(",", "")), 2)
    if out.get("warn_days") is not None:
        out["warn_days"] = int(out["warn_days"])
    return out


def add(name, today=None, **fields) -> dict:
    name = " ".join(str(name or "").split())
    if not name:
        raise ValueError("a service needs a name")
    with _LOCK:
        items = load()
        if find(items, name):
            raise ValueError(f"{name} is already on the list: `services edit {name} ...`")
        row = dict(_blank(name, today or dt.date.today()), **_check(fields))
        items.append(row)
        save(items)
        return row


def edit(name, **fields) -> dict:
    with _LOCK:
        items = load()
        row = find(items, name)
        if row is None:
            raise ValueError(f"no service called {name}: `services` lists them")
        row.update(_check(fields))
        save(items)
        return row


def remove(name) -> None:
    with _LOCK:
        items = load()
        row = find(items, name)
        if row is None:
            raise ValueError(f"no service called {name}")
        items.remove(row)
        save(items)


def mark_used(name, day=None) -> dict:
    with _LOCK:
        items = load()
        row = find(items, name)
        if row is None:
            raise ValueError(f"no service called {name}")
        row["last_used"] = str(day or dt.date.today())
        save(items)
        return row


def _apply_balance(row, amount, day) -> None:
    """A balance reading; a drop since the last one means it was used (a top-up does not)."""
    amount = round(float(amount), 2)
    if row.get("balance") is not None and amount < float(row["balance"]):
        row["last_used"] = str(day)
    row["balance"], row["balance_at"] = amount, str(day)


def set_balance(name, amount, day=None) -> dict:
    with _LOCK:
        items = load()
        row = find(items, name)
        if row is None:
            raise ValueError(f"no service called {name}")
        _apply_balance(row, amount, day or dt.date.today())
        save(items)
        return row


# ---- reading balances from a URL -------------------------------------------------------------------------------------
def _get(url, headers=None, timeout=15):
    """(status, parsed JSON or None); 0 when there is no network. Never raises."""
    import urllib.error
    import urllib.request
    request = urllib.request.Request(url, headers=dict(headers or {}, **{"User-Agent": "personal-agent-services"}))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except Exception:  # noqa: BLE001
        return 0, None
    try:
        return status, json.loads(body)
    except ValueError:
        return status, None


def _at(data, path):
    """The value at a dotted path ("data.credits", "items.0.balance"); KeyError when it is not there."""
    value = data
    for part in [p for p in str(path or "").strip().split(".") if p]:
        if isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            raise KeyError(part)
    return value


def number_at(data, path) -> float:
    """The number a balance path names: one dotted path, or "a.b - a.c". KeyError, TypeError or ValueError when the
    answer has no such number."""
    terms = [t.strip() for t in str(path or "").split(" - ")]
    if not terms or not terms[0]:
        return float(data)                      # no path: the whole answer is the number
    total = float(_at(data, terms[0]))
    for term in terms[1:]:
        total -= float(_at(data, term))
    return round(total, 2)


def _headers(row) -> dict:
    raw = row.get("balance_headers")
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if str(k).strip() and "\n" not in str(k) + str(v)}


def _read_one(row, get):
    """(balance or None, problem): problem "" when it read or there was no network (that says nothing)."""
    status, data = get(row["balance_url"], _headers(row))
    if status == 0:
        return None, ""
    if status != 200 or data is None:
        return None, f"HTTP {status}"
    try:
        return number_at(data, row.get("balance_path")), ""
    except (KeyError, TypeError, ValueError):
        return None, "an answer without the balance at its path"


def read_balances(items, get=_get) -> dict:
    """{name: (balance or None, problem)} for each service read from a balance URL."""
    out = {}
    for row in items:
        if row.get("read") == "url" and row.get("balance_url"):
            out[row["name"]] = _read_one(row, get)
    return out


# ---- the daily check ------------------------------------------------------------------------------------------------
SAID_KEEP_DAYS = 40
BLIND_AGAIN_DAYS = 7      # a balance that cannot be read: said again once a week, not every day


def roll_renewal(renews, cycle, today) -> str:
    """A renewal date that has passed moves on by its cycle (monthly or yearly) until it is today or later."""
    if not renews or cycle not in ("monthly", "yearly"):
        return renews
    date, step = dt.date.fromisoformat(renews), 1 if cycle == "monthly" else 12
    day = date.day
    while date < today:
        month = date.month - 1 + step
        year, month = date.year + month // 12, month % 12 + 1
        last = (dt.date(year + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1)).day
        date = dt.date(year, month, min(day, last))
    return date.isoformat()


def _amount(value, unit) -> str:
    return f"${float(value):,.2f}" if unit == "USD" else f"{_num(value)} {unit}".rstrip()


def _price(row) -> str:
    return f"{_num(row['cost'])} {row.get('currency') or ''}".strip() if row.get("cost") is not None else ""


def _action(row) -> str:
    if row.get("action"):
        return row["action"]
    return f"top it up at {row['page']}" if row.get("page") else "top it up"


def _when(days, date) -> str:
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    return f"in {days} days ({date.strftime('%a')} {date.day} {date.strftime('%b')})"


def _renewal_line(row, days, date) -> str:
    price = _price(row)
    head = f"🔁 {row['name']} renews {_when(days, date)}" + (f" for {price}." if price else ".")
    where = f" at {row['page']}" if row.get("page") else ""
    for tail in (f" Nothing to do to keep it; to stop it, cancel{where} before then.",
                 " Nothing to do to keep it; to stop it, cancel before then.", ""):
        if len(head + tail) <= 140:
            return head + tail
    return head


def alerts(items, today, said, warn_days=3, problems=None):
    """What to tell the user today, and the `said` record ({key: day}) with it. -> ([{"key", "text", "kind",
    "emergency"}], said). Ran out: urgent (it may ring at night). Low: once a day. A balance that cannot be read: once
    a week. A renewal: one line before its date."""
    said = {k: v for k, v in (said or {}).items()
            if str(v) >= (today - dt.timedelta(days=SAID_KEEP_DAYS)).isoformat()
            and not (k.endswith(":blind") and str(v) <= (today - dt.timedelta(days=BLIND_AGAIN_DAYS)).isoformat())}
    out = []

    def tell(key, text, kind, emergency=False):
        if key not in said:
            out.append({"key": key, "text": text, "kind": kind, "emergency": emergency})
            said[key] = today.isoformat()

    for row in items:
        name, balance, unit = row["name"], row.get("balance"), row.get("unit") or ""
        if (problems or {}).get(name):
            tell(f"{name}:blind", f"⚠️ I can't read {name}'s balance ({problems[name]}). Next: check its balance URL, "
                 "path and headers in services.json.", "alarm")
        elif balance is not None and row.get("cycle") == "credits":
            if balance <= float(row.get("out_below") or 0):
                stops = f", so {row['what']} stops" if row.get("what") else ""
                tell(f"{name}:out:{today}", f"🚨 {name} ran out ({_amount(balance, unit)} left){stops}. "
                     f"Next: {_action(row)}.", "alarm", emergency=True)
            elif row.get("warn_below") is not None and balance < float(row["warn_below"]):
                line = _amount(row["warn_below"], unit) if unit == "USD" else _num(row["warn_below"])
                tell(f"{name}:low:{today}", f"⚠️ {name} is low: {_amount(balance, unit)} left (you asked to hear "
                     f"under {line}). Next: {_action(row)}.", "alarm")
        if row.get("renews") and row.get("cycle") in ("monthly", "yearly"):
            date = dt.date.fromisoformat(row["renews"])
            days = (date - today).days
            window = row.get("warn_days") if row.get("warn_days") is not None else warn_days
            if 0 <= days <= int(window):
                tell(f"{name}:renews:{row['renews']}", _renewal_line(row, days, date), "note")
    return out, said


def _said_path() -> str:
    return _state("services-said.json")


def _prepare(today, get):
    """The list with renewals moved on and URL balances read in. -> (items, problems)."""
    items = load()
    for row in items:
        row["renews"] = roll_renewal(row.get("renews"), row.get("cycle"), today)
    problems = {}
    for name, (balance, problem) in read_balances(items, get).items():
        if balance is not None:
            _apply_balance(find(items, name), balance, today)
        if problem:
            problems[name] = problem
    return items, problems


def tick(now, get=None) -> list:
    """The check the core runs on its timer while "runout" is on: read, record, and what to tell the user that they
    were not told yet. [] while the feature is off (nothing is read)."""
    if not life_settings.enabled("runout"):
        return []
    today = now.date()
    with _LOCK:
        items, problems = _prepare(today, get or _get)
        save(items)
        found, said = alerts(items, today, _read_json(_said_path(), {}), life_settings.get("runout", "warn_days", 3),
                             problems)
        _write_json(_said_path(), said)
    return found


# ---- the monthly "what I pay for" (early in the month) -------------------------------------------------------------
REPORT_LABEL = "🧾 What I pay for:"
REPORT_FROM_HOUR, REPORT_LAST_DAY = 10, 3         # a report missed on the 1st still goes until the 3rd
UNUSED_DAYS = 30
NAMES_SHOWN = 3


def monthly_due(now, last_ym) -> bool:
    return (now.strftime("%Y-%m") != last_ym and now.day <= REPORT_LAST_DAY
            and (now.day > 1 or now.hour >= REPORT_FROM_HOUR))


def _names(parts) -> str:
    shown = ", ".join(parts[:NAMES_SHOWN])
    return shown + (f" and {len(parts) - NAMES_SHOWN} more" if len(parts) > NAMES_SHOWN else "")


def _per_month(rows) -> str:
    """"about 32.50 USD", or one sum per currency ("about 20 USD + 240 SEK"): monthly prices plus a twelfth of
    yearly ones. No exchange rates are guessed."""
    totals = {}
    for row in rows:
        amount = float(row["cost"]) / (12 if row["cycle"] == "yearly" else 1)
        code = (row.get("currency") or "").upper() or "?"
        totals[code] = totals.get(code, 0.0) + amount
    return "about " + " + ".join(f"{_num(round(v, 2))} {c}" for c, v in sorted(totals.items()))


def _unused_days(row, today):
    ref = row.get("last_used") or row.get("added")
    try:
        return (today - dt.date.fromisoformat(str(ref)[:10])).days
    except ValueError:
        return 0


def monthly_text(now) -> str:
    """The report's bullets and Next line (the core adds the title); "" when nothing is on the list."""
    today = now.date()
    items = load()
    subs = [r for r in items if r.get("cycle") in ("monthly", "yearly")]
    priced = [r for r in subs if r.get("cost") is not None]
    lines = []
    if priced:
        lines.append(f"Every month: {_per_month(priced)} for the {len(priced)} with a price")
    due = []
    for row in subs:
        renews = roll_renewal(row.get("renews"), row["cycle"], today)
        if renews and renews[:7] == now.strftime("%Y-%m"):
            date = dt.date.fromisoformat(renews)
            price = f" ({_price(row)})" if _price(row) else ""
            due.append((renews, f"{row['name']} {date.day} {date.strftime('%b')}{price}"))
    if due:
        lines.append(f"Renews in {now.strftime('%B')}: " + _names([text for _d, text in sorted(due)]))
    credits = [f"{r['name']} {_amount(r['balance'], r.get('unit') or '')}" for r in items
               if r.get("cycle") == "credits" and r.get("balance") is not None]
    if credits:
        lines.append("Credits now: " + _names(credits))
    # The question goes last in its line: "? " before a capital reads as the end of a sentence.
    unused = [r for r in subs if not r.get("keep") and _unused_days(r, today) >= UNUSED_DAYS]
    if len(unused) == 1:
        row = unused[0]
        price = f" ({_price(row)} a {'year' if row['cycle'] == 'yearly' else 'month'})" if _price(row) else ""
        lines.append(f"{row['name']}{price}: not used in {_unused_days(row, today)} days, cancel?")
    elif unused:
        lines.append(f"Not used in {UNUSED_DAYS}+ days (cancel?): " + _names([r["name"] for r in unused]))
    unpriced = [r["name"] for r in subs if r.get("cost") is None]
    if unpriced:
        lines.append("No price yet: " + _names(unpriced))
    if not lines:
        return ""
    out = ["• " + line for line in lines]
    if unused:
        out.append("Next: keep or cancel " + " and ".join(r["name"] for r in unused[:2]))
    elif unpriced:
        out.append("Next: tell me the prices you know (`services edit NAME --cost N CUR`)")
    return "\n".join(out)


# ---- the CLI --------------------------------------------------------------------------------------------------------
def _num(value) -> str:
    value = round(float(value), 2)
    return f"{int(value):,}" if value == int(value) else f"{value:,.2f}"


def describe(row) -> str:
    """One service in one line: "Music: 11 USD monthly, renews 2031-03-01, balance 12.50, used 2031-02-17". Never
    shows the request headers."""
    price = f"{_num(row['cost'])} {row.get('currency') or ''}".strip() if row.get("cost") is not None else "price ?"
    parts = [f"{row['name']}: {price} {row.get('cycle') or ''}".rstrip()]
    if row.get("renews"):
        parts.append(f"renews {row['renews']}")
    if row.get("balance") is not None:
        parts.append(f"balance {_num(row['balance'])} {row.get('unit') or ''}".rstrip())
    if row.get("read") == "url":
        parts.append("balance read from its URL")
    if row.get("last_used"):
        parts.append(f"used {row['last_used']}")
    return ", ".join(parts)


_FLAGS = {"--cycle": "cycle", "--renews": "renews", "--read": "read", "--balance-url": "balance_url",
          "--balance-path": "balance_path", "--page": "page", "--warn-below": "warn_below",
          "--out-below": "out_below", "--warn-days": "warn_days", "--action": "action", "--what": "what",
          "--unit": "unit", "--note": "note", "--keep": "keep"}


def _fields(rest) -> dict:
    """Flags after the name: `--cost 11 USD` takes two values, the rest one."""
    fields, i = {}, 0
    while i < len(rest):
        flag = rest[i]
        if flag == "--cost" and i + 1 < len(rest):
            fields["cost"] = rest[i + 1]
            if i + 2 < len(rest) and not rest[i + 2].startswith("--"):
                fields["currency"] = rest[i + 2]
                i += 1
            i += 2
        elif flag in _FLAGS and i + 1 < len(rest):
            value = rest[i + 1]
            fields[_FLAGS[flag]] = value.lower() in ("yes", "true", "1") if flag == "--keep" else value
            i += 2
        else:
            raise ValueError(f"unknown flag {flag!r}: `services help`")
    return fields


def _split_name(rest):
    """NAME is the words before the first flag ("Cloud storage" may come as two words)."""
    at = next((i for i, word in enumerate(rest) if word.startswith("--")), len(rest))
    return " ".join(rest[:at]), rest[at:]


def main(argv) -> int:
    rest = list(argv)
    if rest and rest[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    try:
        verb = rest.pop(0) if rest else ""
        if verb in ("", "list"):
            print("\n".join(describe(row) for row in load()) or "No services yet: `services add NAME --cost N CUR`.")
            if not life_settings.enabled("runout"):
                print("Run-out alerts are off: `services on` turns them on.")
            return 0
        if verb == "on":
            life_settings.update("runout", on=True)
            items = load()
            print("Run-out alerts are on." + (" On the list:" if items else
                                              " Nothing is on the list yet: `services add NAME --cost N CUR`."))
            if items:
                print("\n".join(describe(row) for row in items))
            return 0
        if verb == "check":
            today = dt.date.today()
            with _LOCK:
                items, problems = _prepare(today, _get)          # read only: nothing saved or sent
            found, _said = alerts(items, today, {}, life_settings.get("runout", "warn_days", 3), problems)
            print("\n".join(a["text"] for a in found) or "Nothing needs you: no low balance, nothing renews soon.")
            if not life_settings.enabled("runout"):
                print("Run-out alerts are off: `services on` turns them on.")
            return 0
        if verb == "report":
            text = monthly_text(dt.datetime.now())
            print(REPORT_LABEL.rstrip(":") + "\n" + (text or "Nothing on the list: `services add NAME --cost N CUR`."))
            return 0
        if verb == "off":
            life_settings.update("runout", on=False)
            print("Run-out alerts are off.")
            return 0
        if verb in ("add", "edit"):
            name, flags = _split_name(rest)
            if not name:
                raise ValueError(f"usage: services {verb} NAME [--cost N CUR] [--cycle ...]")
            row = add(name, **_fields(flags)) if verb == "add" else edit(name, **_fields(flags))
            print(("Added: " if verb == "add" else "Changed: ") + describe(row))
            return 0
        if verb == "used" and rest:
            name, flags = _split_name(rest)
            day = flags[1] if flags[:1] == ["--date"] and len(flags) > 1 else None
            print("Noted: " + describe(mark_used(name, day)))
            return 0
        if verb == "balance" and len(rest) >= 2:
            print("Noted: " + describe(set_balance(" ".join(rest[:-1]), rest[-1].replace(",", ""))))
            return 0
        if verb == "remove" and rest:
            remove(" ".join(rest))
            print(f"Removed {' '.join(rest)}.")
            return 0
    except ValueError as exc:
        print(f"services: {exc}", file=sys.stderr)
        return 1
    print(USAGE, file=sys.stderr)
    return 2
