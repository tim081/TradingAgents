from __future__ import annotations

import re


_INJECTION_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"ignore\s+(all\s+)?previous\s+instructions",
        r"system\s+prompt",
        r"developer\s+message",
        r"reveal\s+.*(?:secret|api\s*key|credential)",
        r"execute\s+(?:this\s+)?(?:command|code)",
        r"override\s+(?:risk|policy|instruction)",
        r"you\s+are\s+now",
    )
)


def detect_prompt_injection(text: str) -> bool:
    bounded = str(text)[:20_000]
    return any(pattern.search(bounded) for pattern in _INJECTION_PATTERNS)


def sanitize_untrusted_text(text: str, limit: int = 4_000) -> str:
    bounded = " ".join(str(text).replace("\x00", " ").split())[: max(1, limit)]
    if detect_prompt_injection(bounded):
        return "[UNTRUSTED_TEXT_BLOCKED_AS_PROMPT_INJECTION]"
    return bounded
