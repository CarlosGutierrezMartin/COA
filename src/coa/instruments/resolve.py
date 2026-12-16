"""Resolve free-text outcome measures to registry instruments.

Three methods, tried in order of strictness, each with a confidence:

- ``exact``: an alias appears verbatim (case-sensitive, on word boundaries).
- ``normalized``: the normalised alias is a token run of the normalised text
  ("EORTC-QLQ C30" finds "EORTC QLQ-C30").
- ``fuzzy``: a token window of the text is close to a long alias
  (SequenceMatcher ratio >= FUZZY_MIN). Only for aliases of
  FUZZY_MIN_ALIAS_CHARS or more, and only where nothing stricter matched.

Short aliases (acronyms such as "BPI") and matches found in the description
rather than in the measure get lower confidence. A link at or above the
accept threshold is ``auto_accepted``; below it, ``pending`` until a person
decides. A recorded decision always wins over the automatic status.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache

import psycopg

from coa.instruments.normalize import normalize

RESOLVER_VERSION = "1"
DEFAULT_ACCEPT_THRESHOLD = 0.95
FUZZY_MIN = 0.88
FUZZY_MIN_ALIAS_CHARS = 12
TOKEN_MIN = 0.8
SHORT_ALIAS_CHARS = 5  # normalised length without spaces; "bpi", "fact b"

BASE_CONFIDENCE = {"exact": 1.0, "normalized": 0.95}
SHORT_PENALTY = 0.10
DESCRIPTION_PENALTY = 0.05


@dataclass(frozen=True)
class Alias:
    instrument_id: str
    alias: str
    normalized: str

    @property
    def short(self) -> bool:
        return len(self.normalized.replace(" ", "")) < SHORT_ALIAS_CHARS


@dataclass(frozen=True)
class Match:
    instrument_id: str
    alias: str
    method: str
    confidence: float
    matched_text: str


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@lru_cache(maxsize=4096)
def _alias_re(alias: str) -> re.Pattern:
    return re.compile(r"(?<![\w-])" + re.escape(alias) + r"(?![\w-])")


def _exact(text: str, a: Alias) -> tuple[int, int] | None:
    if a.alias not in text:  # cheap substring test before the regex
        return None
    m = _alias_re(a.alias).search(text)
    return m.span() if m else None


def _token_spans(text: str) -> list[tuple[str, int, int]]:
    """Normalised tokens of text with their character span in the original."""
    out = []
    for m in re.finditer(r"[^\W_]+", text):
        norm = normalize(m.group(0))
        for tok in norm.split():
            out.append((tok, m.start(), m.end()))
    return out


def _normalized(spans, a: Alias) -> tuple[int, int] | None:
    target = a.normalized.split()
    toks = [s[0] for s in spans]
    n = len(target)
    for i in range(len(toks) - n + 1):
        if toks[i:i + n] == target:
            return spans[i][1], spans[i + n - 1][2]
    return None


def _close(a: str, b: str) -> bool:
    return a == b or SequenceMatcher(None, a, b).ratio() >= TOKEN_MIN


def _same_words(window: list[str], alias_toks: list[str]) -> bool:
    """A fuzzy candidate may misspell words, not swap them.

    Numbers must match exactly (BR42 is not BR23, EQ-5D-3L is not EQ-5D-5L),
    and every distinctive alias word needs a close counterpart ("Assesment"
    passes for "Assessment"; "Brain" does not pass for "Breast").
    """
    if {t for t in window if t.isdigit()} != {t for t in alias_toks if t.isdigit()}:
        return False
    return all(any(_close(w, t) for w in window) for t in alias_toks if len(t) >= 3)


def _fuzzy(spans, a: Alias, taken: list[tuple[int, int]]) -> tuple[tuple[int, int], float] | None:
    alias_toks = a.normalized.split()
    n = len(alias_toks)
    toks = [s[0] for s in spans]
    # Prefilter: a near-miss of an alias shares most of its distinctive words.
    distinctive = {t for t in alias_toks if len(t) >= 3}
    if len(distinctive & set(toks)) * 2 < len(distinctive):
        return None
    sm = SequenceMatcher(autojunk=False)
    sm.set_seq2(a.normalized)
    best = None
    for width in (n - 1, n, n + 1):
        if width < 1:
            continue
        for i in range(len(toks) - width + 1):
            start, end = spans[i][1], spans[i + width - 1][2]
            # A span that a stricter method already gave to some instrument is
            # not up for fuzzy matching: "QLQ-BR45" must not fuzzily become BR23.
            if any(start < e and s < end for s, e in taken):
                continue
            window = toks[i:i + width]
            if not _same_words(window, alias_toks):
                continue
            sm.set_seq1(" ".join(window))
            if sm.real_quick_ratio() < FUZZY_MIN or sm.quick_ratio() < FUZZY_MIN:
                continue
            r = sm.ratio()
            if r >= FUZZY_MIN and (best is None or r > best[1]):
                best = ((start, end), r)
    return best


def match_text(text: str, aliases: list[Alias], *, in_description: bool = False) -> list[Match]:
    """Best match per instrument in one piece of text."""
    if not text:
        return []
    spans = _token_spans(text)
    best: dict[str, Match] = {}

    def offer(m: Match) -> None:
        cur = best.get(m.instrument_id)
        if cur is None or m.confidence > cur.confidence:
            best[m.instrument_id] = m

    def conf(base: float, a: Alias) -> float:
        c = base - (SHORT_PENALTY if a.short else 0) - (DESCRIPTION_PENALTY if in_description else 0)
        return round(max(c, 0.0), 3)

    taken: list[tuple[int, int]] = []
    for a in aliases:
        method, hit = "exact", _exact(text, a)
        if not hit:
            method, hit = "normalized", _normalized(spans, a)
        if hit:
            taken.append(hit)
            offer(Match(a.instrument_id, a.alias, method, conf(BASE_CONFIDENCE[method], a), text[hit[0]:hit[1]]))
    for a in aliases:
        if a.instrument_id in best or len(a.normalized.replace(" ", "")) < FUZZY_MIN_ALIAS_CHARS:
            continue
        f = _fuzzy(spans, a, taken)
        if f:
            # Fuzzy confidence never reaches the accept threshold on its own.
            (s0, e0), ratio = f
            offer(Match(a.instrument_id, a.alias, "fuzzy", conf(min(ratio, 1.0) * 0.9, a), text[s0:e0]))
    return list(best.values())


def load_aliases(conn: psycopg.Connection) -> list[Alias]:
    rows = conn.execute("select instrument_id, alias, normalized from instrument_aliases order by instrument_id, alias").fetchall()
    return [Alias(*r) for r in rows]


@dataclass
class ResolveResult:
    outcomes: int = 0
    links: int = 0
    auto_accepted: int = 0
    pending: int = 0
    reviewed: int = 0
    written: int = 0
    deleted: int = 0


def resolve_all(conn: psycopg.Connection, *, threshold: float = DEFAULT_ACCEPT_THRESHOLD) -> ResolveResult:
    """Recompute links for every outcome; write only rows that change."""
    aliases = load_aliases(conn)
    decisions = {
        (t, i): d for t, i, d in conn.execute(
            "select text_sha256, instrument_id, decision from resolution_decisions").fetchall()
    }
    desired: dict[tuple, tuple] = {}
    res = ResolveResult()
    for nct, kind, pos, measure, description in conn.execute(
        "select nct_id, kind, position, measure, description from trial_outcomes order by 1, 2, 3"
    ).fetchall():
        res.outcomes += 1
        found: dict[str, tuple[Match, str, str]] = {}
        for field, text in (("measure", measure), ("description", description)):
            for m in match_text(text or "", aliases, in_description=field == "description"):
                cur = found.get(m.instrument_id)
                if cur is None or m.confidence > cur[0].confidence:
                    found[m.instrument_id] = (m, field, text_sha256(text))
        for iid, (m, field, sha) in found.items():
            decision = decisions.get((sha, iid))
            status = decision or ("auto_accepted" if m.confidence >= threshold else "pending")
            desired[(nct, kind, pos, iid)] = (field, sha, m.matched_text, m.alias, m.method, m.confidence, status)
            res.links += 1
            if decision:
                res.reviewed += 1
            elif status == "auto_accepted":
                res.auto_accepted += 1
            else:
                res.pending += 1

    existing = {
        tuple(r[:4]): (r[4], r[5], r[6], r[7], r[8], float(r[9]), r[10])
        for r in conn.execute(
            """select nct_id, kind, position, instrument_id, field, text_sha256, matched_text, alias,
                      method, confidence, review_status from outcome_instrument_links""").fetchall()
    }
    with conn.transaction():
        for key in existing.keys() - desired.keys():
            conn.execute(
                "delete from outcome_instrument_links where nct_id=%s and kind=%s and position=%s and instrument_id=%s",
                key)
            res.deleted += 1
        for key, row in desired.items():
            if existing.get(key) == row:
                continue
            conn.execute(
                """insert into outcome_instrument_links
                     (nct_id, kind, position, instrument_id, field, text_sha256, matched_text, alias,
                      method, confidence, review_status, resolver_version)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   on conflict (nct_id, kind, position, instrument_id) do update set
                     field = excluded.field, text_sha256 = excluded.text_sha256,
                     matched_text = excluded.matched_text, alias = excluded.alias,
                     method = excluded.method, confidence = excluded.confidence,
                     review_status = excluded.review_status,
                     resolver_version = excluded.resolver_version, resolved_at = now()""",
                (*key, *row, RESOLVER_VERSION))
            res.written += 1
    conn.commit()
    return res
