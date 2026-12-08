"""Every local module a shipped module imports must ship too, and every core module is in the shipped list.

A module the core imports but the published snapshot lacks makes the published core die at import, and the launch
shim then falls back to the old copy without a word. This walks the imports from every shipped module.
"""

import ast
import os

import publish_runtime

HERE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))


def _imports(path):
    names = set()
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    return names


def missing_modules(root=HERE, shipped_files=publish_runtime.CORE_MODULES):
    shipped = {name[:-3] for name in shipped_files if name.endswith(".py")}
    local = {name[:-3] for name in os.listdir(root) if name.endswith(".py")}
    seen, todo = set(), sorted(shipped)
    while todo:
        name = todo.pop()
        if name in seen or name not in local:
            continue
        seen.add(name)
        todo.extend(_imports(os.path.join(root, name + ".py")))
    return sorted(seen - shipped)


def test_every_local_import_of_a_shipped_module_ships_too():
    assert missing_modules() == [], "add these to publish_runtime.CORE_MODULES"


def test_every_core_module_is_shipped():
    local = sorted(name for name in os.listdir(HERE) if name.endswith(".py"))
    assert [name for name in local if name not in publish_runtime.CORE_MODULES] == [], \
        "add these to publish_runtime.CORE_MODULES (or delete them)"


def test_the_guard_catches_a_missing_module(tmp_path):
    (tmp_path / "server.py").write_text("import os\nimport helper\n")
    (tmp_path / "helper.py").write_text("def f():\n    from deep import x\n")
    (tmp_path / "deep.py").write_text("x = 1\n")
    assert missing_modules(str(tmp_path), ("server.py",)) == ["deep", "helper"]
    assert missing_modules(str(tmp_path), ("server.py", "helper.py", "deep.py")) == []
