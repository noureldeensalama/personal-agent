"""Provider key checks with a fake opener: no network, no paid calls."""
import io
import json
import urllib.error

import providers


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _opener(body=None, error=None, seen=None):
    def open_(req, timeout=0):
        if seen is not None:
            seen.append(req)
        if error is not None:
            raise error
        return _Resp(json.dumps(body).encode())
    return open_


def test_openrouter_models_listed():
    seen = []
    out = providers.test_key("openrouter", "sk-or-test", opener=_opener({"data": [{"id": "b/m"}, {"id": "a/m"}]}, seen=seen))
    assert out == {"ok": True, "models": ["a/m", "b/m"]}
    assert seen[0].get_header("Authorization") == "Bearer sk-or-test"


def test_anthropic_uses_its_own_headers():
    seen = []
    providers.test_key("anthropic", "sk-ant-test", opener=_opener({"data": [{"id": "claude-x"}]}, seen=seen))
    assert seen[0].get_header("X-api-key") == "sk-ant-test"
    assert seen[0].get_header("Authorization") is None


def test_bad_key_in_plain_words():
    err = urllib.error.HTTPError("u", 401, "no", {}, io.BytesIO(b"{}"))
    out = providers.test_key("openai", "sk-bad", opener=_opener(error=err))
    assert out == {"ok": False, "error": "OpenAI did not accept that key."}


def test_missing_key():
    assert providers.test_key("openrouter", "")["error"].startswith("Paste your OpenRouter key")


def test_ollama_needs_no_key_and_reports_not_running():
    out = providers.test_key("ollama", "", opener=_opener(error=urllib.error.URLError("refused")))
    assert "Ollama is not running" in out["error"]
    out = providers.test_key("ollama", "", opener=_opener({"models": [{"name": "llama3.1"}]}))
    assert out["models"] == ["llama3.1"]


def test_config_and_env_never_mix():
    block = providers.hermes_model_config("openai", "gpt-x")
    assert block == {"provider": "openai-api", "default": "gpt-x"}
    assert "sk" not in json.dumps(block)
    assert providers.child_env("openai", "sk-1") == {"OPENAI_API_KEY": "sk-1"}
    assert providers.child_env("ollama", "") == {}
    ollama = providers.hermes_model_config("ollama", "")
    assert ollama["base_url"].startswith("http://127.0.0.1:11434")
    assert ollama["context_length"] >= 64000 and ollama["ollama_num_ctx"] <= ollama["context_length"]


def test_nvidia_free_models_go_through_hermes_custom_endpoint_with_the_key_by_name():
    block = providers.hermes_model_config("nvidia", "")
    assert block == {"provider": "custom", "default": "nvidia/nemotron-3.5-lightning-30b-a3b",
                     "base_url": "https://integrate.api.nvidia.com/v1", "key_env": "PA_NVIDIA_API_KEY"}
    assert providers.child_env("nvidia", "k") == {"PA_NVIDIA_API_KEY": "k"}
    assert "key_env" not in providers.hermes_model_config("ollama", "m")
