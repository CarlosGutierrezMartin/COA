"""Small synthetic Docling documents and a whitespace tokenizer for tests
(no models, no network)."""
from __future__ import annotations

from docling_core.transforms.chunker.tokenizer.base import BaseTokenizer
from docling_core.types.doc import (
    BoundingBox,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    Size,
    TableCell,
    TableData,
)


class WhitespaceTokenizer(BaseTokenizer):
    max_tokens: int = 60

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def get_max_tokens(self) -> int:
        return self.max_tokens

    def get_tokenizer(self):
        return None


def _prov(page: int) -> ProvenanceItem:
    return ProvenanceItem(page_no=page, bbox=BoundingBox(l=72, t=720, r=540, b=650), charspan=(0, 1))


def sample_document(pages: int = 3, text_pages: set[int] | None = None, table_rows: int = 40) -> DoclingDocument:
    doc = DoclingDocument(name="sample")
    for p in range(1, pages + 1):
        doc.add_page(page_no=p, size=Size(width=612, height=792))
    text_pages = set(range(1, pages + 1)) if text_pages is None else text_pages
    doc.add_heading("Core patient-reported outcomes", level=1, prov=_prov(1))
    for p in sorted(text_pages):
        doc.add_text(
            label=DocItemLabel.TEXT,
            text=f"Page {p}: FDA recommends collecting symptomatic adverse events and physical function.",
            prov=_prov(p),
        )
    if table_rows:
        doc.add_heading("Instruments table", level=2, prov=_prov(pages))
        cells = []
        for c, h in enumerate(["Instrument", "Domain", "Licence"]):
            cells.append(TableCell(text=h, row_span=1, col_span=1, start_row_offset_idx=0,
                                   end_row_offset_idx=1, start_col_offset_idx=c,
                                   end_col_offset_idx=c + 1, column_header=True))
        for r in range(1, table_rows):
            for c in range(3):
                cells.append(TableCell(text=f"r{r}c{c}", row_span=1, col_span=1,
                                       start_row_offset_idx=r, end_row_offset_idx=r + 1,
                                       start_col_offset_idx=c, end_col_offset_idx=c + 1))
        doc.add_table(data=TableData(num_rows=table_rows, num_cols=3, table_cells=cells), prov=_prov(pages))
    return doc
