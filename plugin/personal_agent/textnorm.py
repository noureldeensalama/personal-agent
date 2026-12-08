"""Small text normalisers shared by the gates (standard library only)."""
from __future__ import annotations

# Curly, prime and full-width quote marks, as the straight ASCII ones: phone keyboards and pasted text use them, and
# the patterns in the gates are written with ' and ".
QUOTES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "‛": "'", "′": "'", "＇": "'",
                        "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"', "＂": '"'})


def straight(text) -> str:
    """The text with every kind of apostrophe and quote mark made straight (' and "). Nothing else changes."""
    return str(text or "").translate(QUOTES)
