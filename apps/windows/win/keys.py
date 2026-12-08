"""Key combos as Windows virtual-key codes ("ctrl+l", "cmd+shift+t": cmd means ctrl on Windows)."""
from __future__ import annotations

MODIFIERS = {"ctrl": 0x11, "control": 0x11, "cmd": 0x11, "command": 0x11, "shift": 0x10, "alt": 0x12,
             "option": 0x12, "win": 0x5B}
NAMED = {"enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
         "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21,
         "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "insert": 0x2D}
NAMED.update({f"f{n}": 0x6F + n for n in range(1, 13)})
PUNCT = {"-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
         "\\": 0xDC, "`": 0xC0}


def vk(name: str) -> int:
    key = name.strip().lower()
    if key in MODIFIERS:
        return MODIFIERS[key]
    if key in NAMED:
        return NAMED[key]
    if key in PUNCT:
        return PUNCT[key]
    if len(key) == 1 and (key.isalpha() or key.isdigit()):
        return ord(key.upper())
    raise ValueError(f"unknown key {name!r}")


def parse_combo(combo: str) -> list[int]:
    parts = [p for p in str(combo).replace(" ", "").split("+") if p] if combo != "+" else ["+"]
    if not parts:
        raise ValueError("empty key combo")
    return [vk(p) for p in parts]
