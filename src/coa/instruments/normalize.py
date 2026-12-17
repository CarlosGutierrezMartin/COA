"""Text normalisation shared by the registry aliases and entity resolution."""
from __future__ import annotations

import re
import unicodedata

_ROMAN = {"ii": "2", "iii": "3", "iv": "4"}


def normalize(text: str) -> str:
    """Lowercase, strip accents and punctuation, split letter-digit runs, collapse spaces.

    "EORTC QLQ-C30" -> "eortc qlq c 30"; "QLQ C30" -> "qlq c 30"; "EQ-5D-5L" -> "eq 5 d 5 l".
    """
    t = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).lower()
    t = re.sub(r"[^a-z0-9]+", " ", t)
    t = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", t)
    words = [_ROMAN.get(w, w) for w in t.split()]
    return " ".join(words)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", normalize(text)).strip("-")
