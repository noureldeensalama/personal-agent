"""Voice and typed control of the app's big views ("close it", "show it again", "اقفلها").

Answered locally, with no model turn: the core sends {"role": "canvas", "data": {"action": ...}} and says a
couple of words. Only a whole utterance counts, so "close the browser tab" or "show me signups again" still go to
the model.
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

from textutil import normalize

_THING = r"(?: (?:it|that|this|the (?:view|dashboard|screen|canvas|page|chart|board)))?"
_PATTERNS = (
    ("close", re.compile(rf"^(?:please )?(?:close|hide|dismiss|minimi[sz]e){_THING}(?: please| now)?$")),
    ("open", re.compile(rf"^(?:show|open|bring|pull)(?: it| that| the (?:view|dashboard|screen|canvas|page|chart))?"
                        r"(?: up)? (?:again|back)(?: please)?$")),
    ("next", re.compile(r"^(?:show (?:me )?)?(?:the )?next(?: one| view| dashboard| page)?(?: please)?$")),
    ("prev", re.compile(r"^(?:show (?:me )?|go back to )?(?:the )?(?:previous|last|one before)(?: one| view| dashboard| page)$")),
    ("close", re.compile(r"^(?:اقفلها|اقفله|اقفلي|اقفل|قفلها|خبيها|شيلها)(?: (?:الشاشه|الداشبورد|الصفحه|العرض))?(?: خلاص)?$")),
    ("open", re.compile(r"^(?:افتحها|افتحه|وريهالي|وريني|رجعها|رجعه)(?: تاني)?$")),
    ("next", re.compile(r"^(?:اللي بعدها|اللي بعده|التالي|التاليه)$")),
    ("prev", re.compile(r"^(?:اللي قبلها|اللي قبله|السابق|السابقه)$")),
)
_SAY = {
    "close": ("Closed.", "تمام."),
    "open": ("Here it is.", "اهي."),
    "next": ("Next one.", "اللي بعدها."),
    "prev": ("The one before.", "اللي قبلها."),
}


def command(text) -> Optional[Tuple[str, str]]:
    """(action, words to say) when the whole utterance is a view command, else None."""
    said = normalize(re.sub(r"['’]", "", str(text or "")))
    if not said or len(said) > 60:
        return None
    arabic = bool(re.search(r"[؀-ۿ]", said))
    said = said.replace("ة", "ه").replace("ى", "ي")
    for action, pattern in _PATTERNS:
        if pattern.match(said):
            return action, _SAY[action][1 if arabic else 0]
    return None


def frame(action: str) -> dict:
    return {"role": "canvas", "data": {"action": action}}
