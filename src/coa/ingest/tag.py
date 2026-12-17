"""Rule-based COA type tagging using the v0.0 vocabulary (registry/vocabulary/coa_types.yaml).

Rules only: a term is tagged when its label or abbreviation appears in the text.
Anything subtler is left untagged (a model may only propose tags in later versions).
"""
from __future__ import annotations

import re

PATTERNS: dict[str, re.Pattern[str]] = {
    "PRO": re.compile(r"\bPROs?\b|patient[- ]reported", re.IGNORECASE),
    "ClinRO": re.compile(r"\bClinROs?\b|clinician[- ]reported", re.IGNORECASE),
    "ObsRO": re.compile(r"\bObsROs?\b|observer[- ]reported", re.IGNORECASE),
    "PerfO": re.compile(r"\bPerfOs?\b|performance outcome", re.IGNORECASE),
}


def coa_types(text: str) -> list[str]:
    return [term for term, pat in PATTERNS.items() if pat.search(text)]
