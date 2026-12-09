"""What a secret looks like: memory and the nightly pass refuse to store one."""
import re

SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{12,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\."),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(?:api[_\- ]?key|secret|password|passwd|token|credential|private[_\- ]?key)\b\s*[:=]"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}"),
)

# Words that say "this is a credential": a slug carrying one is not a page name.
_SECRET_WORDS = frozenset({
    "key", "keys", "token", "tokens", "secret", "secrets", "password", "passwd", "pass", "pwd", "api", "apikey",
    "auth", "bearer", "webhook", "whsec", "credential", "credentials", "live", "prod", "private", "service", "sk",
    "pk", "rk", "access", "session", "signing",
})


def random_token(token: str) -> bool:
    """A long run that reads like a key, not like a name: "marketing-plan-2026-10-17" is words and numbers joined
    by dashes and must not be refused as a password."""
    parts = [part for part in re.split(r"[-_]+", token) if part]
    if all(part.isalpha() or part.isdigit() for part in parts):
        return False
    mixed = [part for part in parts if not (part.isalpha() or part.isdigit())]
    words = [part for part in parts if part.isalpha() and len(part) >= 2]
    # A slug or branch: words with one id at the end ("...-run-7c41aa", "...-paid-9x2k", a post slug ending in its
    # 20-character id) is a page or branch name. A bare token, or one with fewer words, is not.
    if len(parts) >= 4 and len(mixed) == 1 and parts[-1] == mixed[0] and not any(
            part.lower() in _SECRET_WORDS for part in parts) and (
            len(mixed[0]) <= 8 or (len(mixed[0]) <= 24 and len(words) >= 3)):
        return False
    has_digit = any(char.isdigit() for char in token)
    has_upper = any(char.isupper() for char in token)
    has_lower = any(char.islower() for char in token)
    return (has_digit and has_upper and has_lower) or (has_digit and len(set(token)) > 12)


# ---- replies: a secret never leaves in the agent's words ------------------------------------------------------------
_VALUE_PATTERNS = (
    re.compile(r"sk-(?:ant-|or-|proj-)?[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{12,}"),     # Stripe-style keys
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"),                 # Google API keys
    re.compile(r"gh[pousr]_[A-Za-z0-9]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{12,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{6,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"),
    re.compile(r"(?i)(?<=Bearer )[A-Za-z0-9._\-]{16,}"),
)
_LABELLED = re.compile(r"(?i)\b(api[_\- ]?key|secret|password|passwd|token|private[_\- ]?key)\b(\s*[:=]\s*)([^\s,;\"']{6,})")
HIDDEN = "[hidden]"


def redact(text: str) -> str:
    """The text with anything that looks like a key, token or password replaced by [hidden]."""
    if not isinstance(text, str) or not text:
        return text
    out = text
    for pattern in _VALUE_PATTERNS:
        out = pattern.sub(HIDDEN, out)
    return _LABELLED.sub(lambda m: m.group(1) + m.group(2) + HIDDEN, out)
