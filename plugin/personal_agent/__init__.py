"""Personal Agent's plugin for stock Hermes Agent.

`register(ctx)` adds the agent's own tools (memory, reminders, files, screen, terminals, research, background tasks,
a paired PC's hands, two gated senders) and its hooks (turn context, the gates, bookkeeping) to Hermes. Nothing is imported at package
level: bin tools import single modules, and loading the whole plugin for each of them would only cost time.

Order matters in one place: every pre_tool_call check runs inside one callback, cheapest veto first and the approval
gate last, so the user is never asked about a call that another check would turn back anyway.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

TOOLSET = "personal_agent"


def _tools():
    """(name, module, handler attribute, is_async, emoji) for every tool the plugin registers."""
    return (
        ("pa_memory", "memory_files_tool", "pa_memory", False, "\N{BOOKMARK}"),
        ("pa_remind", "reminders", "remind_tool", False, "\N{ALARM CLOCK}"),
        ("pa_files", "files_tool", "files", False, "\N{FILE FOLDER}"),
        ("pa_look_at_screen", "screen", "look_at_screen", True, "\N{EYE}"),
        ("pa_terminals", "terminals", "pa_terminals", False, "\N{DESKTOP COMPUTER}"),
        ("pa_research", "research", "research_tool", False, "\N{LEFT-POINTING MAGNIFYING GLASS}"),
        ("pa_task", "task_tool", "pa_task", False, "\N{HOURGLASS WITH FLOWING SAND}"),
        ("pa_pc", "pc_tool", "pa_pc", False, "\N{PERSONAL COMPUTER}"),
    )


def pre_tool_call(**kwargs):
    """All of the plugin's pre_tool_call checks, in order; the first block wins. The approval gate is last.

    Fails closed: if anything here raises, the call is blocked (Hermes would otherwise log the error and run it)."""
    try:
        from . import approval_hook, guard, reply_gate
        for check in (guard.pre_tool_call, reply_gate.pre_tool_call):
            try:
                verdict = check(**kwargs)
            except Exception:  # noqa: BLE001 - these checks fail open; the approval gate below fails closed
                logger.debug("pre_tool_call check %s failed", getattr(check, "__module__", "?"), exc_info=True)
                continue
            if isinstance(verdict, dict) and verdict.get("action") == "block" and verdict.get("message"):
                return verdict
        return approval_hook.pre_tool_call(**kwargs)
    except Exception:  # noqa: BLE001
        logger.warning("Personal Agent: pre_tool_call failed; blocking the call", exc_info=True)
        return {"action": "block", "message": "Not done: the safety check for this tool failed, so it did not run."}


def transform_llm_output(response_text: str = "", **kwargs):
    """The final reply: the reply gate's check, then any secret in it replaced by [hidden]. Hermes keeps the first
    non-None answer among transform hooks, so both steps live in this one. None when nothing changed."""
    from . import reply_gate, secrets_check
    checked = reply_gate.transform(response_text=response_text, **kwargs)
    text = checked if isinstance(checked, str) else response_text
    clean = secrets_check.redact(text)
    return clean if clean != response_text else None


def register(ctx) -> None:
    import importlib

    from . import approval_hook, guard, host, reply_gate, senders  # noqa: F401 - the gate's modules load now or never

    # The gate first and without a safety net: a plugin that loads without its approval hook must not load at all.
    ctx.register_hook("pre_tool_call", pre_tool_call)

    ctx.register_tool(name="pa_send_copy_open", toolset=TOOLSET, schema=senders.COPY_OPEN_SCHEMA,
                      handler=senders.copy_open_tool, check_fn=senders.copy_open_available,
                      emoji="\N{CLIPBOARD}")
    ctx.register_tool(name="pa_send_email", toolset=TOOLSET, schema=senders.EMAIL_SCHEMA,
                      handler=senders.email_tool, check_fn=senders.email_available, emoji="\N{ENVELOPE}")

    host.install(ctx)

    for name, module_name, handler_name, is_async, emoji in _tools():
        try:
            module = importlib.import_module(f"{__name__}.{module_name}")
            ctx.register_tool(name=name, toolset=TOOLSET, schema=module.SCHEMA,
                              handler=getattr(module, handler_name), check_fn=module.check_available,
                              is_async=is_async, emoji=emoji)
        except Exception:  # noqa: BLE001 - one broken tool never stops the others
            logger.error("Personal Agent: tool %s was not registered", name, exc_info=True)

    from . import agent_hooks, context, memory_files_tool, shown_work

    for section_id, render in context.SECTIONS:
        ctx.register_system_prompt_section(section_id, render, max_chars=4000)
    ctx.register_hook("pre_llm_call", memory_files_tool.pre_llm_call)   # notes the user's words first
    ctx.register_hook("pre_llm_call", context.pre_llm_call)
    ctx.register_hook("post_tool_call", reply_gate.post_tool_call)
    ctx.register_hook("post_tool_call", shown_work.post_tool_call)
    ctx.register_hook("post_tool_call", agent_hooks.post_tool_call)
    # The only transform_llm_output hook: Hermes takes the first replacement a hook returns.
    ctx.register_hook("transform_llm_output", transform_llm_output)

    try:
        from . import nightly
        nightly.start_scheduler()
    except Exception:  # noqa: BLE001 - the memory pass can wait a day; the plugin still loads
        logger.error("Personal Agent: the nightly memory pass did not start", exc_info=True)
