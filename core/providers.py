"""Bring-your-own-key model providers: which ones, how to check a key, which models it can use.

The check calls only free, read-only endpoints (key info or model lists), so testing a key never
spends money. Errors come back in plain words the wizard can show as they are.

The chosen provider and model go into Hermes' own config (``model.provider`` / ``model.default``);
the key never does. It stays in the keychain and reaches Hermes only through the child's
environment variable named here.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

TIMEOUT_S = 15
OLLAMA_CONTEXT = 65536      # what Hermes is told (its minimum is 64k)
OLLAMA_NUM_CTX = 65536      # what Ollama allocates: Hermes checks the live window too, so it must be the full 64k


@dataclass(frozen=True)
class Provider:
    id: str                 # our id, also the keychain account
    label: str
    hermes_provider: str    # model.provider in Hermes' config.yaml
    env_var: str            # how the key reaches Hermes ("" = no key)
    models_url: str
    base_url: str = ""      # model.base_url when Hermes needs one
    key_hint: str = ""
    default_model: str = ""


PROVIDERS = {
    "openrouter": Provider("openrouter", "OpenRouter", "openrouter", "OPENROUTER_API_KEY",
                           "https://openrouter.ai/api/v1/models", key_hint="sk-or-…",
                           default_model="anthropic/claude-sonnet-5.5"),
    "anthropic": Provider("anthropic", "Anthropic", "anthropic", "ANTHROPIC_API_KEY",
                          "https://api.anthropic.com/v1/models?limit=100", key_hint="sk-ant-…",
                          default_model="claude-sonnet-5-5"),
    # "openai" alone is an alias for OpenRouter inside Hermes; the direct OpenAI API is "openai-api".
    "openai": Provider("openai", "OpenAI", "openai-api", "OPENAI_API_KEY",
                       "https://api.openai.com/v1/models", key_hint="sk-…", default_model="gpt-4.1"),
    # NVIDIA's API catalog: free hosted models (a free account key, rate-limited), OpenAI-compatible.
    "nvidia": Provider("nvidia", "NVIDIA (free models)", "custom", "PA_NVIDIA_API_KEY",
                       "https://integrate.api.nvidia.com/v1/models", base_url="https://integrate.api.nvidia.com/v1",
                       key_hint="nvapi-…", default_model="nvidia/nemotron-3.5-lightning-30b-a3b"),
    "ollama": Provider("ollama", "Ollama (local)", "custom", "", "http://127.0.0.1:11434/api/tags",
                       base_url="http://127.0.0.1:11434/v1", default_model="llama3.1"),
}


def get(provider_id: str) -> Provider:
    try:
        return PROVIDERS[provider_id]
    except KeyError:
        raise ValueError(f"unknown provider: {provider_id}") from None


def _headers(p: Provider, key: str) -> dict:
    if p.id == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if key:
        return {"Authorization": f"Bearer {key}"}
    return {}


def _plain_error(p: Provider, exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return f"{p.label} did not accept that key."
        if exc.code == 429:
            return f"{p.label} says too many requests. Wait a minute and try again."
        try:
            body = json.loads(exc.read().decode("utf-8", "replace"))
            msg = (body.get("error") or {}).get("message") if isinstance(body.get("error"), dict) else body.get("error")
        except Exception:  # noqa: BLE001
            msg = ""
        return f"{p.label} answered {exc.code}" + (f": {msg}" if msg else ".")
    if isinstance(exc, urllib.error.URLError):
        if p.id == "ollama":
            return "Ollama is not running on this computer (http://127.0.0.1:11434)."
        return f"Could not reach {p.label}. Check the internet connection."
    return f"{type(exc).__name__}: {exc}"


def fetch_models(provider_id: str, key: str, opener=urllib.request.urlopen) -> list[str]:
    """The model ids this key can use. Raises ValueError with a plain sentence on failure."""
    p = get(provider_id)
    if p.env_var and not key:
        raise ValueError(f"Paste your {p.label} key first.")
    req = urllib.request.Request(p.models_url, headers={**_headers(p, key), "User-Agent": "personal-agent"})
    try:
        with opener(req, timeout=TIMEOUT_S) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - every failure becomes one plain sentence
        raise ValueError(_plain_error(p, exc)) from None
    if p.id == "ollama":
        rows = body.get("models") or []
        ids = [str(r.get("name") or r.get("model") or "") for r in rows]
    else:
        rows = body.get("data") or []
        ids = [str(r.get("id") or "") for r in rows]
    ids = sorted({i for i in ids if i})
    if p.id == "openai":
        ids = [i for i in ids if i.startswith(("gpt-", "o1", "o3", "o4", "chatgpt"))] or ids
    return ids


def test_key(provider_id: str, key: str, opener=urllib.request.urlopen) -> dict:
    """{"ok": True, "models": [...]} or {"ok": False, "error": "plain words"}."""
    try:
        models = fetch_models(provider_id, key, opener=opener)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not models:
        return {"ok": False, "error": "The key works, but no models came back."}
    return {"ok": True, "models": models}


def hermes_model_config(provider_id: str, model: str) -> dict:
    """The `model:` block for Hermes' config.yaml. Holds no key."""
    p = get(provider_id)
    block = {"provider": p.hermes_provider, "default": model or p.default_model}
    if p.base_url:
        block["base_url"] = p.base_url
    if p.hermes_provider == "custom" and p.env_var:
        block["key_env"] = p.env_var        # Hermes reads a custom endpoint's key from this variable, never the file
    if p.id == "ollama":
        # Hermes needs at least 64k of context, both declared and in the window Ollama really loads (it checks both),
        # and Ollama's default for most local models is lower. A 64k window costs memory: about 2 GB of cache for a
        # 1.5B model, halved if Ollama runs with OLLAMA_KV_CACHE_TYPE=q8_0 and OLLAMA_FLASH_ATTENTION=1.
        block["context_length"] = OLLAMA_CONTEXT
        block["ollama_num_ctx"] = OLLAMA_NUM_CTX
    return block


def child_env(provider_id: str, key: str) -> dict:
    """The environment the Hermes child needs for this provider."""
    p = get(provider_id)
    return {p.env_var: key} if p.env_var and key else {}
