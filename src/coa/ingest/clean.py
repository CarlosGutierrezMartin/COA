"""Remove layout noise from a parsed document before chunking.

Two kinds of noise were found in the v0.3 corpus (2026-12-17):

* Running page headers that the parser labelled as section headings, for
  example FDA's "Contains Nonbinding Recommendations" and "Draft - Not for
  Implementation". Chunks under them lost their real section heading, both in
  the stored section path and in the text that is embedded and indexed.
* Line-number columns in draft guidances, parsed as runs of numbers.

A heading or text item is a running header when the same normalised text
appears on at least ``min_pages`` different pages. Line-number items are items
made only of numbers. Both are deleted; the body text is untouched.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from docling_core.types.doc import DocItemLabel, DoclingDocument

_NUMBERS_ONLY = re.compile(r"^\s*(\d{1,4}\s*)+$")
_HEADER_LABELS = {DocItemLabel.SECTION_HEADER, DocItemLabel.TITLE, DocItemLabel.PAGE_HEADER,
                  DocItemLabel.PAGE_FOOTER, DocItemLabel.TEXT}
MAX_HEADER_CHARS = 120


@dataclass
class CleanStats:
    running_headers: dict[str, int] = field(default_factory=dict)
    line_number_items: int = 0

    @property
    def removed(self) -> int:
        return sum(self.running_headers.values()) + self.line_number_items


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def clean_document(doc: DoclingDocument, min_pages: int = 3) -> CleanStats:
    """Delete running headers and line-number items in place; return what was removed."""
    pages_by_text: dict[str, set[int]] = defaultdict(set)
    items_by_text: dict[str, list] = defaultdict(list)
    numbers = []
    for item, _level in doc.iterate_items():
        text = getattr(item, "text", None)
        label = getattr(item, "label", None)
        if not text or label not in _HEADER_LABELS:
            continue
        if _NUMBERS_ONLY.match(text):
            numbers.append(item)
            continue
        key = _norm(text)
        if len(key) > MAX_HEADER_CHARS:
            continue
        for prov in item.prov or []:
            pages_by_text[key].add(prov.page_no)
        items_by_text[key].append(item)

    stats = CleanStats()
    to_delete = list(numbers)
    stats.line_number_items = len(numbers)
    for key, pages in pages_by_text.items():
        if len(pages) >= min_pages:
            to_delete.extend(items_by_text[key])
            stats.running_headers[key] = len(items_by_text[key])
    if to_delete:
        doc.delete_items(node_items=to_delete)
    return stats


# --- Personal data -----------------------------------------------------------
# Journal articles carry author lists, affiliations, a corresponding author's
# email and per-person declarations of interest. None of it is COA evidence and
# some of it is personal data, so those sections are not stored, and any email
# address left in the text is redacted. The QC check `check_personal_data`
# blocks a load that still contains either.
PERSONAL_SECTIONS = re.compile(
    r"^\s*(authors?|author information|affiliations?|contributors?|author contributions?|"
    r"declarations? of (competing )?interests?|competing interests?|conflicts? of interests?|"
    r"disclosures?|acknowledge?ments?|corresponding author)\s*$",
    re.IGNORECASE,
)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
EMAIL_REDACTED = "[email removed]"


def is_personal_section(section_path: list[str]) -> bool:
    return any(PERSONAL_SECTIONS.match(h) for h in section_path)


def redact_emails(text: str) -> str:
    # Markdown links like [x@y.org](mailto:x@y.org) collapse to one marker.
    text = re.sub(r"\[[^\]]*@[^\]]*\]\(mailto:[^)]*\)", EMAIL_REDACTED, text)
    return EMAIL.sub(EMAIL_REDACTED, text)
