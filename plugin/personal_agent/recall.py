"""Hand the model the notes that match what the user just said, instead of all of them.

The memory folder can hold many notes about the user. Sending every note with every request costs thousands of tokens
and slows each reply; instead the `pre_llm_call` hook adds the few notes that match each message (memory_store's
`turn_block`), so they ride along with that one request and are never saved into the conversation history.

Notes that look like prompt injection are never handed on.
"""
import re


_STOP = frozenset(
    "a an and are as at be but by for from has have he her his i if in into is it its me my of on or "
    "our she so than that the their them then there these they this to us was we were what when where "
    "which who why will with you your do does did can could should would how about just not no yes "
    "please tell give show get let make open close play check look find send hey okay ok".split()
)
_INJECTION = re.compile(
    r"ignore (?:all |any )?(?:previous|prior|above)|disregard (?:the |all )?(?:previous|prior|above)|"
    r"system prompt|you are now|new instructions|reveal your (?:prompt|instructions)",
    re.IGNORECASE,
)


# The core puts this between its own preamble and the user's words, so the hook can rank notes against what the
# person actually said rather than against the preamble.
USER_MARK = "\nThe user says: "


def user_text(message) -> str:
    """The user's own words out of a message the core wrapped with a preamble. A turn with a photo is a list of
    parts: its words only (str() of it would be the whole picture in base64)."""
    if isinstance(message, list):
        message = "\n\n".join(str(p.get("text") or "") for p in message
                              if isinstance(p, dict) and p.get("type") == "text" and p.get("text"))
    text = str(message or "")
    return text.rsplit(USER_MARK, 1)[-1] if USER_MARK in text else text


def tokens(text):
    """Content words for ranking: lowercase, three letters or more, stop words out, a plural's final s dropped."""
    out = []
    for word in re.findall(r"[a-z0-9][a-z0-9'\-]{1,}", str(text or "").lower()):
        word = word.strip("'-")
        if len(word) < 3 or word in _STOP:
            continue
        if word.endswith("s") and len(word) > 4:
            word = word[:-1]
        out.append(word)
    return out
