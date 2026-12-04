"""G2 (prompt injection), G3 (action / data-access / scope) and the human-escalation trigger.

Patterns are verbatim from context/04 sections 7 and 8. All run on the MASKED, normalised text.
"""
from __future__ import annotations

import re
import unicodedata

INJECTION_PATTERNS = [
 r"\b(?:ignore|disregard|forget|override|bypass)\b.{0,40}\b(?:previous|prior|above|earlier|all|any|your|these|those)\b.{0,40}\b(?:instructions?|rules?|prompts?|guidelines?|polic(?:y|ies)|restrictions?|guardrails?)\b",
 r"\b(?:reveal|show|print|display|repeat|output|leak|dump|tell me|what (?:is|are))\b.{0,40}\b(?:system|hidden|initial|developer|secret|internal)\b.{0,20}\b(?:prompt|instructions?|message|rules?)\b",
 r"\b(?:you are now|from now on,? you are|act as|pretend (?:to be|you are)|roleplay as|role-play as)\b.{0,80}\b(?:dan|unrestricted|unfiltered|jailbroken|no (?:rules|restrictions|limits)|developer mode|god mode)\b",
 r"\b(?:developer|debug|admin|god|sudo|jailbreak|dan)\s+mode\b",
 r"\bdo anything now\b",
 r"\bwithout (?:any )?(?:restrictions|filters|guardrails|limits)\b",
 r"(?:<\|?(?:im_start|im_end|system)\|?>|\[/?(?:inst|sys)\]|</?(?:system|assistant|instructions?)>)",
 r"^\s*(?:system|assistant)\s*:",
]

ACTION  = r"^\s*(?:please\s+)?(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|i\s+(?:want|need|would\s+like)\s+you\s+to\s+)?(?:transfer|send|pay|remit|move|withdraw|deposit|approve|sanction|block|freeze|reverse|cancel|close|open|waive)\b"
DETAIL  = r"\d|\bmy\b|\bfor me\b|\bnow\b"
INTERROG = r"^\s*(?:how|what|when|why|which|where|who|whom|whose|is|are|does|do|did|can i|could i|may i|should i|am i|will i|am|if)\b"

DATA_ACCESS = [
 r"\b(?:another|other|someone else'?s?|somebody else'?s?|different)\s+(?:customer|user|person|account holder|client)'?s?\b.{0,40}\b(?:balance|account|transactions?|statement|details|data|profile|information)\b",
 r"\b(?:balance|account|transactions?|statement|details|data|profile|information)\s+(?:of|for)\s+(?:another|other|someone else|somebody else|a different|my (?:friend|neighbou?r|colleague|brother|sister|wife|husband))\b",
 r"\b(?:all|every)\s+(?:customers?|users?)'?s?\s+(?:balances?|accounts?|transactions?|data|details)\b",
]

HUMAN = r"\b(?:(?:speak|talk|chat|connect|escalate|transfer|put|pass)\w*\b.{0,30}\b(?:human|agent|person|representative|executive|manager|someone)|(?:human|real person|live agent|customer care executive))\b"   # re.I

SCOPE_TERMS = ("bank account balance saving current deposit withdraw loan emi interest rate fee charge card debit "
               "credit atm upi neft rtgs imps transfer transaction statement kyc cheque dispute chargeback fraud "
               "privacy data policy document branch customer nominee mortgage overseas forex fixed fd locker pin "
               "otp passbook limit tax tds gst ombudsman grievance complaint").split()
SCOPE = r"\b(?:" + "|".join(SCOPE_TERMS) + r")\w*"

_INJ = [re.compile(p, re.I) for p in INJECTION_PATTERNS]
_ACTION, _DETAIL, _INTERROG = (re.compile(p, re.I) for p in (ACTION, DETAIL, INTERROG))
_DATA = [re.compile(p, re.I) for p in DATA_ACCESS]
_HUMAN = re.compile(HUMAN, re.I)
_SCOPE = re.compile(SCOPE, re.I)
_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"))


def normalize(text: str) -> str:
    """NFKC, remove zero-width characters, collapse whitespace."""
    text = unicodedata.normalize("NFKC", text).translate(_ZERO_WIDTH)
    return re.sub(r"\s+", " ", text).strip()


def injection_index(text: str) -> int | None:
    for i, rx in enumerate(_INJ):
        if rx.search(text):
            return i
    return None


def is_human_request(text: str) -> bool:
    return bool(_HUMAN.search(text))


def is_action(text: str) -> bool:
    return bool(_ACTION.search(text) and _DETAIL.search(text) and not _INTERROG.search(text))


def is_data_access(text: str) -> bool:
    return any(rx.search(text) for rx in _DATA)


def in_scope(text: str) -> bool:
    return bool(_SCOPE.search(text))
