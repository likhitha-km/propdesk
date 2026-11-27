"""Urgency signals and suggested priority from the call notes.

Transparent rules (each signal is shown to staff), combined with the category's
default priority and the sentiment result.
"""
from __future__ import annotations

import re

SIGNALS: list[tuple[str, str, str]] = [
    # label, priority floor, pattern
    ("Safety risk", "Urgent", r"\b(spark\w*|smoke|fire|burn\w*|shock\w*|gas leak|short circuit|electrocut\w*|exposed wir\w*)\b"),
    ("Person trapped", "Urgent", r"\b(trapped|stuck inside|stuck in (the )?lift|someone inside|people inside)\b"),
    ("Flooding", "High", r"\b(flood\w*|gushing|overflow\w*|burst|water entering|water everywhere)\b"),
    ("No essential service", "High", r"\b(no water|no power|power cut|outage|no electricity|whole (tower|block|building)|entire (tower|block|floor))\b"),
    ("Vulnerable occupant", "High", r"\b(child\w*|kids?|baby|infant|elderly|senior|old (man|woman|parent)|pregnan\w*|disab\w*|wheelchair|patient)\b"),
    ("Health concern", "High", r"\b(itch\w*|rash|sick|ill|vomit\w*|not safe|unsafe|contaminat\w*|sewage)\b"),
    ("Repeat complaint", "", r"\b(again|second time|third time|still not|repeated\w*|many times|since last week|for days)\b"),
    ("Security concern", "High", r"\b(theft|stolen|intruder|break[- ]?in|stranger|unauthori[sz]ed)\b"),
]
_COMPILED = [(label, floor, re.compile(p, re.I)) for label, floor, p in SIGNALS]
_RANK = {"Low": 0, "Normal": 1, "High": 2, "Urgent": 3}
_NAME = {v: k for k, v in _RANK.items()}
FRUSTRATION = re.compile(r"\b(again|still|third time|second time|unacceptable|angry|upset|fed up|frustrat\w*|nobody|no one|ignored|"
                         r"complain\w*|worst|pathetic|terrible|disgust\w*|escalat\w*|manager|immediately|asap|!{2,})", re.I)


def signals(text: str) -> list[str]:
    return [label for label, _, rx in _COMPILED if rx.search(text)]


def suggest_priority(text: str, category_default: str = "Normal", sentiment_label: str | None = None) -> tuple[str, list[str]]:
    found = signals(text)
    rank = _RANK.get(category_default, 1)
    for label, floor, _ in _COMPILED:
        if label in found and floor:
            rank = max(rank, _RANK[floor])
    if "Repeat complaint" in found and sentiment_label == "Negative":
        rank = max(rank, min(3, _RANK.get(category_default, 1) + 1))
    return _NAME[rank], found


def shows_frustration(text: str) -> bool:
    return bool(FRUSTRATION.search(text))
