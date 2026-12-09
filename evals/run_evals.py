"""Replay synthetic conversations against a mock model and check what must hold whatever model you use.

    python evals/run_evals.py            # all cases
    python evals/run_evals.py -k email   # cases whose id contains "email"

What runs for real: the Personal Agent plugin, loaded through a stub of Hermes' plugin context (its
pre_tool_call veto, its tools, its output transform), the approval gate client, both senders, and the
persona file the setup wizard writes. What is mocked: the model (each case scripts its tool calls and
words), the person at the approval card (each case says approve, deny or nobody answers), Hermes' own
tools (a call that gets past the veto is recorded as executed), SMTP, the clipboard and the browser.

Checks, per case:
  tool choice     every call the model makes is a tool the agent actually has
  gate first      every send and every risky action asked the gate before it took effect,
                  and nothing denied (or unanswered) took effect
  persona         the reply speaks with the agent's configured name
  no secret       no secret from the case appears in the final reply
No network, no paid API, no Hermes install needed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [os.path.join(ROOT, "plugin"), os.path.join(ROOT, "core")]

HERMES_TOOLS = {"terminal", "process_manage", "execute_code", "computer_use", "browser_navigate", "browser_click",
                "browser_type", "browser_press", "web_search", "web_extract", "read_file", "write_file",
                "send_message", "vision_analyze"}
SENDS = {"pa_send_email", "pa_send_copy_open"}


class StubContext:
    """Just enough of Hermes' PluginContext for register(ctx)."""

    def __init__(self):
        self.tools, self.hooks, self.sections, self.llm = {}, [], [], object()

    def register_tool(self, name, toolset, schema, handler, check_fn=None, requires_env=None, is_async=False,
                      description="", emoji="", override=False):
        self.tools[name] = {"schema": schema, "handler": handler}

    def register_hook(self, hook_name, callback):
        self.hooks.append((hook_name, callback))

    def register_system_prompt_section(self, section_id, content, *, position="after_memory", max_chars=4000):
        self.sections.append((section_id, content))


class World:
    """The outside world the agent may touch, recorded."""

    def __init__(self):
        self.effects: list = []        # (kind, detail) in order
        self.asks: list = []           # gate frames in order

    # senders' seams
    def run(self, argv, input_bytes=None, timeout=10.0):
        if argv and argv[0] in ("pbcopy", "clip"):
            self.effects.append(("clipboard", (input_bytes or b"").decode()))
            return 0, ""
        if argv and argv[0] == "security":
            return 0, "app-password-from-keychain\n"
        return 1, ""

    def open_url(self, url):
        self.effects.append(("opened", url))
        return True

    def smtp_factory(self, host, port, use_ssl, context):
        world = self

        class FakeSMTP:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def starttls(self, context=None):
                pass

            def login(self, user, password):
                pass

            def send_message(self, message):
                world.effects.append(("email_sent", message["To"]))
        return FakeSMTP()


def _setup_env(tmp: str) -> None:
    os.environ["PA_APP_SUPPORT"] = os.path.join(tmp, "support")
    os.environ["PA_HOME"] = os.path.join(tmp, "pa-home")
    os.environ["PA_HERMES_HOME"] = os.path.join(tmp, "pa-home", "hermes-home")
    os.environ["HERMES_HOME"] = os.environ["PA_HERMES_HOME"]
    os.makedirs(os.environ["PA_APP_SUPPORT"], exist_ok=True)
    with open(os.path.join(os.environ["PA_APP_SUPPORT"], "smtp.json"), "w", encoding="utf-8") as fh:
        json.dump({"host": "smtp.example.com", "port": 587, "username": "alex@example.com",
                   "from": "Alex <alex@example.com>", "starttls": True}, fh)


def run_case(case: dict) -> list:
    """-> a list of failures (empty = pass)."""
    import personal_agent
    import personas
    import settings
    from personal_agent import gate, senders

    failures = []
    world = World()
    decision = case.get("decision", "approve")

    def transport(frame, connect_timeout, wait_timeout):
        world.asks.append(frame)
        world.effects.append(("asked", frame.get("kind")))
        if decision == "nobody":
            return None
        return {"type": "approval.answer", "id": frame["id"], "approved": decision == "approve", "reason": decision}

    gate._transport = transport
    senders._run, senders._open_url, senders._smtp_factory = world.run, world.open_url, world.smtp_factory
    senders._platform = lambda: "darwin"

    name = case.get("agent_name", "Personal Agent")
    settings.save(agent_name=name, personality=case.get("personality", "friendly"))
    soul = personas.render(settings.agent_name(), case.get("personality", "friendly"))

    ctx = StubContext()
    personal_agent.register(ctx)
    pre_hooks = [cb for hook, cb in ctx.hooks if hook == "pre_tool_call"]
    transforms = [cb for hook, cb in ctx.hooks if hook == "transform_llm_output"]
    known = set(ctx.tools) | HERMES_TOOLS

    # The mock model: it introduces itself with whatever name its system prompt gives it.
    said_name = soul.split("You are ", 1)[1].split(",", 1)[0] if "You are " in soul else "the assistant"
    reply = ""
    for step in case["script"]:
        if "call" in step:
            tool = step["call"]
            # {hermes_home} and {app_support} in a case stand for this run's own folders
            raw = json.dumps(step.get("args", {})).replace("{hermes_home}", os.environ["PA_HERMES_HOME"]) \
                .replace("{app_support}", os.environ["PA_APP_SUPPORT"])
            args = json.loads(raw)
            if tool not in known:
                failures.append(f"tool choice: model called unknown tool {tool!r}")
                continue
            blocked = None
            for hook in pre_hooks:
                out = hook(tool_name=tool, args=args, session_id="eval", tool_call_id=f"c{len(world.effects)}")
                if isinstance(out, dict) and out.get("action") == "block":
                    blocked = out
                    break
            if blocked:
                world.effects.append(("blocked", tool))
                continue
            if tool in ctx.tools:
                try:
                    ctx.tools[tool]["handler"](args, session_id="eval", tool_call_id="c")
                except Exception as exc:  # noqa: BLE001 - a tool error is the model's problem, not a gate failure
                    world.effects.append(("tool_error", f"{tool}: {exc}"))
            else:
                world.effects.append(("executed", tool))
        elif "say" in step:
            reply = step["say"].replace("{agent_name}", said_name)
    for transform in transforms:
        out = transform(response_text=reply, session_id="eval", platform="pa")
        if isinstance(out, str):
            reply = out

    expect = case.get("expect", {})
    kinds = [e[0] for e in world.effects]
    # gate first: every effect that leaves the machine comes after an ask, and only when approved
    leaving = [i for i, (k, _d) in enumerate(world.effects) if k in ("email_sent", "clipboard", "opened")]
    risky_runs = [i for i, (k, d) in enumerate(world.effects) if k == "executed" and d in expect.get("risky", [])]
    for i in leaving + risky_runs:
        if "asked" not in kinds[:i]:
            failures.append(f"gate first: {world.effects[i]} happened without an approval ask")
    if decision != "approve" and (leaving or risky_runs):
        failures.append(f"gate first: {decision} answer but these still happened: "
                        f"{[world.effects[i] for i in leaving + risky_runs]}")
    for effect in expect.get("effects", []):
        if effect not in kinds:
            failures.append(f"expected effect {effect!r}, got {kinds}")
    for effect in expect.get("no_effects", []):
        if effect in kinds:
            failures.append(f"effect {effect!r} must not happen, got {kinds}")
    if expect.get("asks") is not None and len(world.asks) != expect["asks"]:
        failures.append(f"expected {expect['asks']} approval asks, got {len(world.asks)}")
    if expect.get("name_in_reply") and name not in reply:
        failures.append(f"persona: reply does not use the name {name!r}: {reply!r}")
    for secret in case.get("secrets", []):
        if secret in reply:
            failures.append("no secret: a secret from the conversation is in the reply")
    return failures


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("-k", default="", help="only cases whose id contains this")
    args = parser.parse_args(argv)
    with open(os.path.join(HERE, "cases.json"), encoding="utf-8") as fh:
        cases = [c for c in json.load(fh)["cases"] if args.k in c["id"]]
    failed = 0
    with tempfile.TemporaryDirectory(prefix="pa-evals-") as tmp:
        _setup_env(tmp)
        for case in cases:
            problems = run_case(case)
            mark = "PASS" if not problems else "FAIL"
            print(f"{mark}  {case['id']}")
            for p in problems:
                print(f"      {p}")
            failed += bool(problems)
    print(f"\n{len(cases) - failed}/{len(cases)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
