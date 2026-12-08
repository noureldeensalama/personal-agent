"""register(ctx) against a stub of Hermes' PluginContext: what the manifest promises is what gets registered."""
import os
import re

import pytest

import personal_agent
from personal_agent import gate, nightly

MANIFEST = os.path.join(os.path.dirname(personal_agent.__file__), "plugin.yaml")


class StubContext:
    def __init__(self):
        self.tools = {}
        self.hooks = []
        self.sections = []
        self.llm = object()

    def register_tool(self, name, toolset, schema, handler, check_fn=None, requires_env=None, is_async=False,
                      description="", emoji="", override=False):
        assert name not in self.tools
        self.tools[name] = {"toolset": toolset, "schema": schema, "handler": handler, "check_fn": check_fn,
                            "is_async": is_async}

    def register_hook(self, hook_name, callback):
        self.hooks.append((hook_name, callback))

    def register_system_prompt_section(self, section_id, content, *, position="after_memory", max_chars=4000):
        assert re.fullmatch(r"[a-z0-9._-]{1,128}", section_id)
        self.sections.append((section_id, content, max_chars))


def _manifest_list(key):
    """The YAML list under `key` (the manifest is simple enough to read without a YAML library)."""
    items, inside = [], False
    with open(MANIFEST, encoding="utf-8") as handle:
        for line in handle:
            if re.match(rf"^{key}:\s*$", line):
                inside = True
                continue
            if inside and line.startswith("  - "):
                items.append(line[4:].strip())
            elif inside and line.strip() and not line.startswith(" "):
                break
    return items


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setattr(nightly, "start_scheduler", lambda: None)
    stub = StubContext()
    personal_agent.register(stub)
    return stub


def test_manifest_tools_match_registration(ctx):
    assert sorted(ctx.tools) == sorted(_manifest_list("provides_tools"))


def test_manifest_hooks_match_registration(ctx):
    assert sorted({name for name, _ in ctx.hooks}) == sorted(_manifest_list("provides_hooks"))


def test_every_tool_is_prefixed_and_named_in_its_schema(ctx):
    for name, tool in ctx.tools.items():
        assert name.startswith("pa_")
        assert tool["schema"]["name"] == name
        assert tool["toolset"] == "personal_agent"
        assert callable(tool["handler"]) and callable(tool["check_fn"])
    assert ctx.tools["pa_look_at_screen"]["is_async"] is True


def test_one_pre_tool_call_and_one_output_transform(ctx):
    names = [name for name, _ in ctx.hooks]
    assert names.count("pre_tool_call") == 1
    assert names.count("transform_llm_output") == 1
    assert names[0] == "pre_tool_call", "the gate is registered before anything else"


def test_sections_render(ctx):
    assert ctx.sections
    for section_id, content, max_chars in ctx.sections:
        text = content({}) if callable(content) else content
        assert isinstance(text, str) and text.strip()
        assert len(text) <= max_chars


def test_registered_gate_blocks_risky_calls_without_a_core(ctx):
    hook = dict(ctx.hooks)["pre_tool_call"]
    out = hook(tool_name="computer_use", args={"action": "click", "element": 3}, task_id="", session_id="s",
               tool_call_id="c", turn_id="t", api_request_id="", middleware_trace=[])
    assert out["action"] == "block" and out["message"]


def test_registered_gate_lets_reads_through(ctx, monkeypatch):
    asked = []
    monkeypatch.setattr(gate, "_transport", lambda frame, c, w: asked.append(frame))
    hook = dict(ctx.hooks)["pre_tool_call"]
    assert hook(tool_name="computer_use", args={"action": "capture"}, session_id="s") is None
    assert asked == []


def test_llm_facade_is_kept_for_auxiliary_calls(ctx):
    from personal_agent import host
    assert host.available()
    host.set_facade(None)


def test_gate_failure_blocks(ctx, monkeypatch):
    from personal_agent import approval_hook

    def broken(**kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(approval_hook, "pre_tool_call", broken)
    hook = dict(ctx.hooks)["pre_tool_call"]
    out = hook(tool_name="read_file", args={"path": "notes.txt"}, session_id="s")
    assert out["action"] == "block" and out["message"]
