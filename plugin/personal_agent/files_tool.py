"""`pa_files` as a tool: the same helper the terminal runs (bin/files), for a model that reaches for a tool.

Models tend to call a files tool for every document question whether or not one exists, and each miss costs a round
trip; so the helper is offered as a tool too. It takes the helper's own command line, plus the other argument shapes
models commonly send (a find(1) line, {"pattern", "path"}, a nested {"args": {...}}).
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys

# realpath: Hermes may import the plugin through a symlink in its plugins folder.
HELPER = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "files")
TIMEOUT_S = 90
MAX_OUTPUT = 20000

SCHEMA = {
    "name": "pa_files",
    "description": ("Find, read, organize and write the user's files (Spotlight find, text out of PDF/Word/Excel/"
                    "PowerPoint/images, journaled moves with undo). Same as running `files ...` in the terminal."),
    "parameters": {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": ("The helper's command line, e.g. 'find quarterly report --kind doc', "
                                "'read ~/Downloads/plan.docx --pages 1-3', 'info PATH', 'move SRC DEST', 'undo', "
                                "'write ~/Desktop/contacts.xlsx --from book.json --replace' (a whole workbook with "
                                "README, sheets, formulas, links and dropdowns in one call: 'help' shows book.json)."),
            },
        },
        "required": ["command"],
    },
}


def check_available() -> bool:
    return sys.platform == "darwin" and os.path.exists(HELPER)


_FIND_FLAGS = {"-name", "-iname", "-maxdepth", "-type", "-o", "-path", "-ipath", "-mtime"}
_EXT_KIND = {"pdf": "pdf", "doc": "doc", "docx": "doc", "pages": "doc", "rtf": "doc", "xlsx": "sheet", "xls": "sheet",
             "csv": "sheet", "numbers": "sheet", "pptx": "slides", "ppt": "slides", "key": "slides", "png": "image",
             "jpg": "image", "jpeg": "image", "heic": "image"}


def _from_unix_find(rest: list) -> list:
    """A find(1) line as a Spotlight name search: the first -name glob's words."""
    folders = []
    for arg in rest:
        if arg.startswith("-"):
            break
        if arg != ".":
            folders.append(arg)
    globs = [rest[i + 1] for i, arg in enumerate(rest[:-1]) if arg in ("-name", "-iname")]
    argv = ["find"]
    if globs:
        ext = re.fullmatch(r"\*\.([A-Za-z0-9]+)", globs[0])
        if ext and ext.group(1).lower() in _EXT_KIND:
            argv += ["--kind", _EXT_KIND[ext.group(1).lower()]]
        else:
            words = [w for w in re.split(r"[*?_.\-\s\[\]]+", globs[0]) if w]
            argv.append(" ".join(words))
    if len(folders) == 1:
        argv += ["--in", folders[0]]
    return argv


def _argv(args: dict) -> list:
    if isinstance(args.get("args"), dict):          # {"args": {...}}: a nesting some models send
        args = {**args["args"], **{k: v for k, v in args.items() if k != "args"}}
    command = str(args.get("command") or "").strip()
    if command:
        argv = shlex.split(command)
        if argv and os.path.basename(argv[0]) == "files":
            argv = argv[1:]
        if argv[:1] == ["find"] and any(a in _FIND_FLAGS for a in argv):
            return _from_unix_find(argv[1:])
        return argv
    query = str(args.get("pattern") or args.get("query") or "").strip()
    if query:
        argv = ["find", query]
        folder = str(args.get("path") or "").strip()
        if folder and folder not in ("~", os.path.expanduser("~")):
            argv += ["--in", folder]
        return argv
    return []


def files(args=None, **_kw) -> str:
    try:
        argv = _argv(args if isinstance(args, dict) else {})
    except ValueError as exc:
        return json.dumps({"output": "", "exit_code": 2, "error": f"could not parse the command: {exc}"})
    if not argv:
        return json.dumps({"output": "", "exit_code": 2,
                           "error": "give command, e.g. 'find quarterly report --kind doc' or 'read PATH'"})
    try:
        # The plugin's own Python runs the helper (not whatever python3 comes first on PATH).
        run = subprocess.run([sys.executable, HELPER, *argv], capture_output=True, text=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return json.dumps({"output": "", "exit_code": 124, "error": f"files {argv[0]} took over {TIMEOUT_S}s"})
    output = (run.stdout or "") + (("\n" + run.stderr) if run.returncode and run.stderr else "")
    return json.dumps({"output": output[:MAX_OUTPUT], "exit_code": run.returncode}, ensure_ascii=False)
