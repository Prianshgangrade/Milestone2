"""G1 - PII masking (04 section 7, G1). Patterns verbatim; applied in order."""
from __future__ import annotations

import re
import unicodedata

PII_PATTERNS = [   # (type, regex, token)
 ("EMAIL",       r"(?i)(?<![\w.%+\-])[a-z0-9._%+\-]+@[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.[a-z]{2,}(?![\w\-])", "[EMAIL_MASKED]"),
 ("CARD",        r"(?<![\w\-])(?:\d[ \-]?){12,18}\d(?![\w\-])",                                        "[CARD_MASKED]"),   # any 13-19 digit run, Luhn NOT required (over-mask on purpose)
 ("NATIONAL_ID", r"(?<![\w\-])\d{4}[ \-]?\d{4}[ \-]?\d{4}(?![\w\-])",                                  "[ID_MASKED]"),     # 12 digits, Aadhaar-style 4-4-4 or contiguous
 ("PHONE",       r"(?<![\w\-])(?:(?:\+|00)91[ \-]?|0)?[6-9]\d{4}[ \-]?\d{5}(?![\w\-])|(?<![\w\-])\+\d{1,3}[ \-]?\d{6,12}(?![\w\-])", "[PHONE_MASKED]"),  # Indian mobile (+91/0 optional) or +CC international
]
_COMPILED = [(t, re.compile(rx), tok) for t, rx, tok in PII_PATTERNS]
# Reported order of pii_types (types only, never values).
_TYPE_ORDER = ["CARD", "NATIONAL_ID", "PHONE", "EMAIL"]


def mask(text: str) -> tuple[str, list[str]]:
    """NFKC-normalise, replace every match with its token; return (masked, distinct types)."""
    out = unicodedata.normalize("NFKC", text)
    found: set[str] = set()
    for ptype, rx, token in _COMPILED:
        out, n = rx.subn(token, out)
        if n:
            found.add(ptype)
    return out, [t for t in _TYPE_ORDER if t in found]
