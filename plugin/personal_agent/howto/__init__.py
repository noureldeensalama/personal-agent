"""Playbooks the model reads on demand (read_file), instead of carrying them in every call's system prompt."""
from __future__ import annotations

import os

HERE = os.path.dirname(os.path.realpath(__file__))


def path(name: str) -> str:
    """The absolute path of one playbook in this folder (e.g. "computer-use.md")."""
    return os.path.join(HERE, name)
