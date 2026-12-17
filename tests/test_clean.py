"""Running headers and line numbers are removed before chunking."""
from docling_core.types.doc import BoundingBox, DocItemLabel, DoclingDocument, ProvenanceItem

from coa.ingest.chunk import chunk_document
from coa.ingest.clean import clean_document
from tests.docs import WhitespaceTokenizer


def _prov(page: int) -> ProvenanceItem:
    return ProvenanceItem(page_no=page, bbox=BoundingBox(l=72, t=700, r=540, b=680), charspan=(0, 10))


def _doc() -> DoclingDocument:
    doc = DoclingDocument(name="t")
    for p in (1, 2, 3, 4):
        doc.add_page(page_no=p, size={"width": 612, "height": 792})
    doc.add_heading("III. CORE PATIENT-REPORTED OUTCOMES", prov=_prov(1))
    doc.add_text(DocItemLabel.TEXT, "We recommend collecting the following core PROs.", prov=_prov(1))
    for p in (2, 3, 4):
        doc.add_heading("Contains Nonbinding Recommendations", prov=_prov(p))
        doc.add_text(DocItemLabel.TEXT, "1020\n1021\n1022", prov=_prov(p))
        doc.add_text(DocItemLabel.TEXT, f"Physical function and role function, page {p}.", prov=_prov(p))
    return doc


def test_clean_removes_running_headers_and_line_numbers():
    doc = _doc()
    stats = clean_document(doc)
    assert stats.running_headers == {"contains nonbinding recommendations": 3}
    assert stats.line_number_items == 3
    texts = [getattr(i, "text", "") for i, _ in doc.iterate_items()]
    assert "Contains Nonbinding Recommendations" not in texts
    assert any("Physical function" in t for t in texts)
    assert any("CORE PATIENT-REPORTED" in t for t in texts)


def test_heading_on_fewer_pages_is_kept():
    doc = DoclingDocument(name="t")
    for p in (1, 2):
        doc.add_page(page_no=p, size={"width": 612, "height": 792})
        doc.add_heading("Real heading", prov=_prov(p))
        doc.add_text(DocItemLabel.TEXT, "Body text here.", prov=_prov(p))
    assert clean_document(doc).removed == 0


def test_chunks_keep_the_real_section_heading():
    records = chunk_document(_doc(), WhitespaceTokenizer(max_tokens=200))
    assert records
    for r in records:
        assert "Contains Nonbinding Recommendations" not in r.section_title
        assert "1020" not in r.text
    assert any(r.section_title == "III. CORE PATIENT-REPORTED OUTCOMES" and "Physical function" in r.text
               for r in records)


def test_personal_sections_dropped_and_emails_redacted():
    from coa.ingest.clean import is_personal_section, redact_emails

    doc = DoclingDocument(name="t")
    doc.add_page(page_no=1, size={"width": 612, "height": 792})
    doc.add_heading("Authors", prov=_prov(1))
    doc.add_text(DocItemLabel.TEXT, "Jane Doe 1, John Roe 2", prov=_prov(1))
    doc.add_heading("Declaration of interests", prov=_prov(1))
    doc.add_text(DocItemLabel.TEXT, "JD reports consulting fees from a company.", prov=_prov(1))
    doc.add_heading("Summary", prov=_prov(1))
    doc.add_text(DocItemLabel.TEXT, "PRO recommendations. Contact jane.doe@example.org for details.", prov=_prov(1))
    records = chunk_document(doc, WhitespaceTokenizer(max_tokens=200))
    joined = " ".join(r.text + r.embed_text for r in records)
    assert "Jane Doe 1" not in joined and "consulting fees" not in joined
    assert "jane.doe@example.org" not in joined and "[email removed]" in joined
    assert "PRO recommendations" in joined
    assert is_personal_section(["Front matter", "Declaration of interests"])
    assert not is_personal_section(["5.2. Instruments"])
    assert redact_emails("[a@b.org](mailto:a@b.org) and c@d.eu") == "[email removed] and [email removed]"
