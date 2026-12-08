"""Life settings: which of the life features the user turned on, and their numbers.

    <app_support>/state/life.json
    {"runout": {"on": true, "warn_days": 3}, "sleep": {"on": true, "bedtime": "23:30"}, ...}

Every life feature is opt-in: off until the user turns it on. Features: runout (paid services running out), sleep
(quiet nights and a late-night note), today3 (today's 3 things, focus time), wins (wins log, weekly trend), ideas
(idea inbox), mood (shorter answers when the user is frustrated), breaks (break nudges, run by the core). Each feature
module keeps its own defaults and reads them through `get`.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from typing import Any, Dict

from .os_layer import app_support, replace_retry

FEATURES = ("runout", "sleep", "today3", "wins", "ideas", "mood", "breaks")
_LOCK = threading.Lock()


def _path() -> str:
    return os.path.join(app_support(), "state", "life.json")


def load() -> Dict[str, Dict[str, Any]]:
    try:
        with open(_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def enabled(feature: str) -> bool:
    """True only when the user turned `feature` on."""
    entry = load().get(feature)
    return bool(isinstance(entry, dict) and entry.get("on"))


def get(feature: str, key: str, default: Any = None) -> Any:
    entry = load().get(feature)
    if isinstance(entry, dict) and key in entry:
        return entry[key]
    return default


def update(feature: str, **values: Any) -> Dict[str, Any]:
    """Set values for `feature` ("on" included) and write the file atomically. -> the feature's settings now."""
    if feature not in FEATURES:
        raise ValueError(f"unknown life feature: {feature}")
    with _LOCK:
        data = load()
        entry = dict(data.get(feature) or {})
        entry.update(values)
        data[feature] = entry
        path = _path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
        replace_retry(tmp, path)
        return entry
