"""The plugin's one door to a model: Hermes' own host-owned LLM facade (`ctx.llm`).

The plugin never calls a model provider itself and never reads a key. When a module needs a short auxiliary answer
(the nightly memory pass) it asks here, and Hermes runs it on the user's own configured model and credentials
(agent/plugin_llm.py `PluginLlm.complete`). No provider, model or task
override is passed: those are trust-gated in Hermes and the user's choice is the right one.

Outside a Hermes process (a bin tool, a test) there is no facade: `available()` is False and callers skip the model
step.
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

_LLM = {"facade": None}
TEXT_MAX_TOKENS = 800


def install(ctx) -> None:
    """Remember ctx.llm from register(); a Hermes without it leaves the plugin without model calls."""
    try:
        _LLM["facade"] = ctx.llm
    except Exception:  # noqa: BLE001 - an older host: no auxiliary calls, everything else works
        _LLM["facade"] = None


def set_facade(facade) -> None:
    """Tests (and register) put a facade here."""
    _LLM["facade"] = facade


def available() -> bool:
    return _LLM["facade"] is not None


def complete(system: str, user: str, *, purpose: str, max_tokens: int = TEXT_MAX_TOKENS,
             timeout: float = 60.0) -> Optional[str]:
    """A short text answer from the user's model, or None when there is no host or the call fails."""
    facade = _LLM["facade"]
    if facade is None:
        return None
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    try:
        result = facade.complete(messages, max_tokens=max_tokens, timeout=timeout, purpose=purpose)
    except Exception:  # noqa: BLE001 - the caller has a no-model path
        logger.info("auxiliary call for %s failed", purpose, exc_info=True)
        return None
    text = str(getattr(result, "text", "") or "").strip()
    return text or None
